"""Test workflow với capture/nhận diện/input giả lập: điều kiện dừng, an toàn click, thống kê kết quả."""

import logging
import time
import unittest

import numpy as np

from tests.helpers import ROOT  # noqa: F401

from src.card_recognition import EnhanceScreenState, RecognitionSnapshot, ScreenMode
from src.config import AppConfig
from src.input_controller import InputResult
from src.screen_capture import CaptureResult, CaptureState
from src.workflow import EnhancementWorkflow

LOG = logging.getLogger("test_workflow")
LOG.addHandler(logging.NullHandler())


class World:
    def __init__(self):
        self.screen = ScreenMode.ENHANCE_SCREEN
        self.state = EnhanceScreenState.READY_TO_ENHANCE
        self.confident = True
        self.grade = 3
        self.grade_visible = True
        self.capture_ok = True
        self.clicks = 0
        self.outcomes = []  # True = lên cấp
        self.confirm = True
        self.deliver = True


class FakeCapture:
    def __init__(self, w): self.w = w
    def capture(self, hwnd):
        if not self.w.capture_ok:
            return CaptureResult(False, error="WGC không có frame", state=CaptureState.MINIMIZED)
        return CaptureResult(True, np.full((50, 80, 3), 90, np.uint8), "WGC", CaptureState.NORMAL, width=80, height=50)
    def capture_client(self, hwnd):
        r = self.capture(hwnd); return r.frame if r.ok else None


class FakeRec:
    def __init__(self, w): self.w = w
    def reset(self): pass
    def analyze(self, frame, read_ocr=True):
        w = self.w
        return RecognitionSnapshot(
            screen_mode=w.screen, state=w.state, is_confident=w.confident, overall_confidence=0.9 if w.confident else 0.2,
            anchored=True, target_grade=w.grade if w.grade_visible else None, enhance_button_box=(5, 5, 20, 10), note="giả lập",
        )


class FakeInput:
    def __init__(self, w): self.w = w; self.emergency = False
    def clear_emergency(self): self.emergency = False
    def emergency_stop(self): self.emergency = True
    def click_and_confirm(self, hwnd, box, frame_source, label="", confirm_box=None):
        w = self.w
        if not w.deliver:
            return InputResult(False, reason="PostMessage thất bại (mã lỗi 5). UIPI")
        if not w.confirm:
            return InputResult(True, False, reason="Đã gửi nhưng giao diện không đổi")
        w.clicks += 1
        if w.outcomes and w.outcomes[min(w.clicks, len(w.outcomes)) - 1]:
            w.grade += 1
        return InputResult(True, True, change=0.2, noise=0.0)


def make(world, **stop):
    cfg = AppConfig()
    cfg.stop.animation_wait_ms = 5
    cfg.stop.delay_between_clicks_ms = 5
    cfg.stop.max_capture_failures = 3
    cfg.stop.max_idle_seconds = 1
    cfg.target.target_grade = 10
    for k, v in stop.items():
        setattr(cfg.stop, k, v)
    cfg.input.max_unconfirmed = 2
    wf = EnhancementWorkflow(cfg, FakeCapture(world), FakeRec(world), FakeInput(world), LOG)
    return wf


def run(wf, timeout=15.0):
    wf.start(1)
    wf.join(timeout)
    assert not wf.is_running, "workflow không dừng"
    return wf.stats


class WorkflowTests(unittest.TestCase):
    def test_counts_success_and_failure_from_grade_change(self):
        w = World(); w.outcomes = [True, False, True]
        st = run(make(w, max_attempts=3))
        self.assertEqual(st.attempts, 3)
        self.assertEqual((st.successes, st.failures), (2, 1))
        self.assertIn("tối đa", st.stop_reason)

    def test_consecutive_failures_stop(self):
        w = World(); w.outcomes = [False] * 10
        st = run(make(w, max_attempts=10, max_consecutive_failures=2))
        self.assertEqual(st.failures, 2)
        self.assertIn("liên tiếp", st.stop_reason)

    def test_unreadable_result_is_unknown_not_success(self):
        w = World(); w.grade_visible = False
        # trước click đọc được, sau click không đọc được: giả lập bằng cách tắt grade sau click đầu
        import src.workflow as wfm
        old_settle = wfm.SETTLE_TIMEOUT_S
        wfm.SETTLE_TIMEOUT_S = 0.3
        orig = FakeInput.click_and_confirm

        def click(self_inner, *a, **k):
            r = orig(self_inner, *a, **k); w.grade_visible = False; return r
        FakeInput.click_and_confirm = click
        try:
            w.grade_visible = True
            st = run(make(w, max_attempts=10, max_unknown_outcomes=2))
        finally:
            FakeInput.click_and_confirm = orig
            wfm.SETTLE_TIMEOUT_S = old_settle
        self.assertEqual(st.successes, 0)
        self.assertGreaterEqual(st.unknown_outcomes, 1)

    def test_unconfirmed_clicks_stop_and_are_not_counted(self):
        w = World(); w.confirm = False
        st = run(make(w))
        self.assertEqual(st.attempts, 0)
        self.assertEqual(st.unconfirmed_clicks, 2)
        self.assertIn("không phản hồi", st.stop_reason)

    def test_input_failure_stops_with_reason(self):
        w = World(); w.deliver = False
        st = run(make(w))
        self.assertEqual(st.attempts, 0)
        self.assertIn("Không gửi được input", st.stop_reason)
        self.assertIn("UIPI", st.stop_reason)

    def test_capture_failure_stops_with_reason(self):
        w = World(); w.capture_ok = False
        st = run(make(w))
        self.assertIn("Capture thất bại", st.stop_reason)
        self.assertIn("WGC không có frame", st.stop_reason)

    def test_never_clicks_on_bulk_buy_screen(self):
        w = World(); w.screen = ScreenMode.BULK_BUY_SCREEN; w.state = EnhanceScreenState.READY_TO_ENHANCE
        st = run(make(w, max_idle_seconds=1))
        self.assertEqual(w.clicks, 0)
        self.assertEqual(st.attempts, 0)

    def test_never_clicks_when_not_confident(self):
        w = World(); w.confident = False
        st = run(make(w, max_idle_seconds=1))
        self.assertEqual(w.clicks, 0)
        self.assertIn("tiến triển", st.stop_reason)

    def test_target_reached_stops_without_click(self):
        w = World(); w.grade = 10
        st = run(make(w))
        self.assertEqual(w.clicks, 0)
        self.assertIn("cấp mục tiêu", st.stop_reason)

    def test_material_missing_stops(self):
        import src.workflow as wfm
        old = wfm.NEED_MATERIAL_STOP_S
        wfm.NEED_MATERIAL_STOP_S = 0.2
        try:
            w = World(); w.state = EnhanceScreenState.NEED_MATERIAL
            st = run(make(w, max_idle_seconds=30))
        finally:
            wfm.NEED_MATERIAL_STOP_S = old
        self.assertEqual(w.clicks, 0)
        self.assertIn("phôi", st.stop_reason)

    def test_stop_and_emergency_stop(self):
        w = World(); w.state = EnhanceScreenState.NEED_MATERIAL
        wf = make(w, max_idle_seconds=60, stop_on_material_empty=False)
        wf.start(1); time.sleep(0.3)
        self.assertTrue(wf.is_running)
        wf.stop(); wf.join(5)
        self.assertFalse(wf.is_running)
        self.assertIn("Stop", wf.stats.stop_reason)

        wf2 = make(w, max_idle_seconds=60, stop_on_material_empty=False)
        wf2.start(1); time.sleep(0.2)
        wf2.emergency_stop(); wf2.join(5)
        self.assertFalse(wf2.is_running)
        self.assertEqual(wf2.stats.stop_reason, "EMERGENCY STOP")
        self.assertTrue(wf2.input.emergency)

    def test_finished_callback_fires_once(self):
        w = World(); w.outcomes = [True]
        calls = []
        wf = make(w, max_attempts=1)
        wf._on_finished = lambda st: calls.append(st.stop_reason)
        run(wf)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
