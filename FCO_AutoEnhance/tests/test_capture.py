"""Test logic capture: hình học cắt khung, ảnh đen, WGC giả lập, chiến lược dự phòng theo 3 trạng thái."""

import time
import unittest

import numpy as np

from tests.helpers import FakeWin32

from src.config import CaptureConfig
from src.screen_capture import (
    BackendFrame, CaptureBackend, CaptureError, CaptureState, PrintWindowBackend, ScreenCapture,
    ScreenCopyBackend, WgcBackend, crop_to_client, is_frame_blank,
)
from src.window_manager import WindowManager


def noisy(h=300, w=400, seed=0):
    return np.random.default_rng(seed).integers(20, 235, (h, w, 3), dtype=np.uint8)


class FrameUtilTests(unittest.TestCase):
    def test_blank_detection(self):
        self.assertTrue(is_frame_blank(np.zeros((100, 100, 3), np.uint8)))
        self.assertTrue(is_frame_blank(np.full((100, 100, 3), 120, np.uint8)))
        self.assertTrue(is_frame_blank(None))
        self.assertFalse(is_frame_blank(noisy()))

    def test_crop_exact_client(self):
        f = noisy(300, 400)
        out, note = crop_to_client(f, (400, 300), (0, 0), None)
        self.assertEqual(out.shape, f.shape)

    def test_crop_from_window_bounds(self):
        f = noisy(340, 416)  # cửa sổ 416x340: viền 8px, thanh tiêu đề 32px
        out, note = crop_to_client(f, (400, 300), (108, 132), (100, 100, 516, 440))
        self.assertEqual(out.shape[:2], (300, 400))
        self.assertTrue(np.array_equal(out, f[32:332, 8:408]))
        self.assertIn("cắt từ khung cửa sổ", note)

    def test_crop_estimate_is_flagged(self):
        out, note = crop_to_client(noisy(340, 416), (400, 300), (0, 0), None)
        self.assertEqual(out.shape[:2], (300, 400))
        self.assertIn("ƯỚC LƯỢNG", note)

    def test_size_mismatch_warns(self):
        out, note = crop_to_client(noisy(200, 300), (400, 300), (0, 0), None)
        self.assertIn("CẢNH BÁO", note)


class FakeFrameObj:
    def __init__(self, bgr):
        a = np.dstack([bgr, np.full(bgr.shape[:2], 255, np.uint8)])
        self.frame_buffer = a


class FakeWcModule:
    class WindowsCapture:
        instances = []

        def __init__(self, **kw):
            self.kw = kw
            self.handlers = {}
            self.stopped = False
            FakeWcModule.WindowsCapture.instances.append(self)

        def event(self, fn):
            self.handlers[fn.__name__] = fn
            return fn

        def start_free_threaded(self):
            outer = self

            class Ctl:
                def stop(self_inner): outer.stopped = True
                def is_finished(self_inner): return outer.stopped
            return Ctl()

        def push(self, bgr):
            self.handlers["on_frame_arrived"](FakeFrameObj(bgr), None)


def make_world():
    api = FakeWin32()
    api.add_window(1, 10, client=(400, 300), origin=(0, 0))
    wm = WindowManager(api=api)
    return api, wm


class WgcBackendTests(unittest.TestCase):
    def setUp(self):
        FakeWcModule.WindowsCapture.instances = []
        self.api, self.wm = make_world()
        self.cfg = CaptureConfig(wgc_first_frame_timeout_s=0.1, wgc_stale_seconds=0.3)
        self.be = WgcBackend(self.cfg, module=FakeWcModule)
        self.info = self.wm.get_window_info(1)

    def test_uses_hwnd_option_and_copies_frames(self):
        src = noisy(300, 400)
        with self.assertRaises(CaptureError):
            self.be.grab(self.info, CaptureState.NORMAL, self.wm)  # chưa có frame -> lỗi rõ ràng
        inst = FakeWcModule.WindowsCapture.instances[-1]
        self.assertEqual(inst.kw["window_hwnd"], 1)
        self.assertFalse(inst.kw["cursor_capture"])
        inst.push(src)
        bf = self.be.grab(self.info, CaptureState.NORMAL, self.wm)
        self.assertTrue(np.array_equal(bf.frame, src))
        src[:] = 0  # sửa buffer gốc không được ảnh hưởng frame đã lưu
        self.assertGreater(self.be.grab(self.info, CaptureState.NORMAL, self.wm).frame.mean(), 10)

    def test_frame_age_grows_when_no_new_frames(self):
        try:
            self.be.grab(self.info, CaptureState.NORMAL, self.wm)
        except CaptureError:
            pass
        FakeWcModule.WindowsCapture.instances[-1].push(noisy())
        time.sleep(0.15)
        self.assertGreaterEqual(self.be.grab(self.info, CaptureState.NORMAL, self.wm).age_s, 0.14)

    def test_session_restarts_for_new_hwnd(self):
        try:
            self.be.grab(self.info, CaptureState.NORMAL, self.wm)
        except CaptureError:
            pass
        self.api.add_window(2, 10, client=(400, 300))
        try:
            self.be.grab(self.wm.get_window_info(2), CaptureState.NORMAL, self.wm)
        except CaptureError:
            pass
        insts = FakeWcModule.WindowsCapture.instances
        self.assertEqual(len(insts), 2)
        self.assertTrue(insts[0].stopped)

    def test_unavailable_when_module_missing(self):
        be = WgcBackend(self.cfg)
        be._avail = (False, "thiếu gói")
        self.assertEqual(be.available(), (False, "thiếu gói"))


class FakeBackend(CaptureBackend):
    def __init__(self, name, frame=None, error=None, age=0.0, ok=True):
        self.name, self._frame, self._error, self._age, self._ok = name, frame, error, age, ok
        self.calls = 0

    def available(self):
        return self._ok, "" if self._ok else "không khả dụng"

    def grab(self, info, state, wm):
        self.calls += 1
        if self._error:
            raise CaptureError(self._error)
        return BackendFrame(self._frame.copy(), self._age)


class OrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.api, self.wm = make_world()
        self.cfg = CaptureConfig(wgc_stale_seconds=2.0)

    def make(self, **backends):
        return ScreenCapture(self.wm, self.cfg, backends=backends)

    def cover(self):
        self.api.add_window(2, 11, client=(400, 300), origin=(0, 0))
        self.api.order.remove(2); self.api.order.insert(0, 2)

    def test_normal_uses_wgc_first(self):
        wgc = FakeBackend("WGC", noisy())
        pw = FakeBackend("PrintWindow", noisy(seed=1))
        res = self.make(wgc=wgc, printwindow=pw, screen=FakeBackend("Screen", noisy())).capture(1)
        self.assertTrue(res.ok)
        self.assertEqual((res.method, res.state), ("WGC", CaptureState.NORMAL))
        self.assertEqual(pw.calls, 0)

    def test_fallback_to_printwindow_and_records_reason(self):
        res = self.make(wgc=FakeBackend("WGC", error="không có frame"), printwindow=FakeBackend("PrintWindow", noisy()),
                        screen=FakeBackend("Screen", noisy())).capture(1)
        self.assertTrue(res.ok)
        self.assertEqual(res.method, "PrintWindow")
        self.assertEqual([a.ok for a in res.attempts], [False, True])
        self.assertIn("không có frame", res.attempts[0].detail)

    def test_blank_frame_is_rejected_then_next_backend(self):
        res = self.make(wgc=FakeBackend("WGC", np.zeros((300, 400, 3), np.uint8)),
                        printwindow=FakeBackend("PrintWindow", noisy()), screen=FakeBackend("Screen", noisy())).capture(1)
        self.assertEqual(res.method, "PrintWindow")
        self.assertIn("đen", res.attempts[0].detail)

    def test_stale_wgc_frame_is_not_success(self):
        res = self.make(wgc=FakeBackend("WGC", noisy(), age=9.0), printwindow=FakeBackend("PrintWindow", error="x"),
                        screen=FakeBackend("Screen", error="y")).capture(1)
        self.assertFalse(res.ok)
        self.assertIsNotNone(res.frame)  # chỉ để xem trước
        self.assertIn("Frame cũ", res.error)

    def test_occluded_real_screen_backend_refuses(self):
        """Lỗi cũ: chụp màn hình khi bị che sẽ lấy ảnh cửa sổ khác và báo thành công."""
        self.cover()
        screen = ScreenCopyBackend()
        res = self.make(wgc=FakeBackend("WGC", error="WGC không có frame"), printwindow=FakeBackend("PrintWindow", error="đen"),
                        screen=screen).capture(1)
        self.assertEqual(res.state, CaptureState.OCCLUDED)
        self.assertFalse(res.ok)
        self.assertIn("bị che", res.error)

    def test_occluded_wgc_can_still_succeed(self):
        self.cover()
        res = self.make(wgc=FakeBackend("WGC", noisy()), printwindow=FakeBackend("PrintWindow", error="x"),
                        screen=ScreenCopyBackend()).capture(1)
        self.assertTrue(res.ok)
        self.assertEqual((res.method, res.state), ("WGC", CaptureState.OCCLUDED))

    def test_minimized_reports_limit(self):
        self.api.windows[1]["minimized"] = True
        res = self.make(wgc=FakeBackend("WGC", error="WGC chưa nhận frame nào"),
                        printwindow=PrintWindowBackend(), screen=ScreenCopyBackend()).capture(1)
        self.assertEqual(res.state, CaptureState.MINIMIZED)
        self.assertFalse(res.ok)
        self.assertIn("thu nhỏ", res.error)

    def test_restore_policy_recovers_minimized(self):
        self.api.windows[1]["minimized"] = True
        self.cfg.minimized_policy = "restore_no_activate"
        res = self.make(wgc=FakeBackend("WGC", noisy()), printwindow=FakeBackend("PrintWindow", noisy()),
                        screen=FakeBackend("Screen", noisy())).capture(1)
        self.assertTrue(res.ok)
        self.assertEqual(self.api.restored, [1])
        self.assertIn("SW_SHOWNOACTIVATE", res.note)

    def test_mode_selects_single_backend(self):
        self.cfg.mode = "printwindow"
        wgc = FakeBackend("WGC", noisy())
        res = self.make(wgc=wgc, printwindow=FakeBackend("PrintWindow", noisy()), screen=FakeBackend("Screen", noisy())).capture(1)
        self.assertEqual(res.method, "PrintWindow")
        self.assertEqual(wgc.calls, 0)

    def test_window_gone(self):
        res = self.make(wgc=FakeBackend("WGC", noisy())).capture(999)
        self.assertFalse(res.ok)
        self.assertIn("không còn tồn tại", res.error)


if __name__ == "__main__":
    unittest.main()
