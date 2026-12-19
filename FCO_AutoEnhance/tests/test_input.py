"""Test input nền: PostMessage đúng thông điệp/tọa độ, lỗi UIPI, DPI, và xác nhận phản hồi của game."""

import unittest

import numpy as np

from tests.helpers import FakeWin32, ROOT  # noqa: F401

from src import win32api as real
from src.config import InputConfig
from src.input_controller import InputController, region_change
from src.window_manager import WindowManager


def make(post_result=(True, 0), client=(1000, 500), minimized=False, **cfg):
    api = FakeWin32()
    api.add_window(1, 10, client=client, origin=(50, 60), minimized=minimized)
    api.post_result = post_result
    c = InputConfig(confirm_timeout_s=0.25, **cfg)
    ctl = InputController(WindowManager(api=api), c, api=api, sleep=lambda s: None)
    return api, ctl


class PostClickTests(unittest.TestCase):
    def test_sends_move_down_up_with_client_coordinates(self):
        api, ctl = make()
        res = ctl.post_click(1, 120, 80, "x")
        self.assertTrue(res.delivered)
        msgs = [m for (_h, m, _w, _l) in api.posted]
        self.assertEqual(msgs, [real.WM_MOUSEMOVE, real.WM_LBUTTONDOWN, real.WM_LBUTTONUP])
        lp = api.posted[1][3]
        self.assertEqual((lp & 0xFFFF, lp >> 16), (120, 80))
        self.assertEqual(api.posted[1][2], real.MK_LBUTTON)

    def test_uipi_access_denied_reported_with_cause(self):
        _api, ctl = make(post_result=(False, 5))
        res = ctl.post_click(1, 10, 10)
        self.assertFalse(res.delivered)
        self.assertIn("UIPI", res.reason)
        self.assertIn("5", res.reason)

    def test_minimized_window_refused(self):
        api, ctl = make(minimized=True)
        res = ctl.post_click(1, 10, 10)
        self.assertFalse(res.delivered)
        self.assertEqual(api.posted, [])
        self.assertIn("thu nhỏ", res.reason)

    def test_emergency_stop_blocks_input(self):
        api, ctl = make()
        ctl.emergency_stop()
        self.assertFalse(ctl.post_click(1, 10, 10).delivered)
        self.assertEqual(api.posted, [])
        ctl.clear_emergency()
        self.assertTrue(ctl.post_click(1, 10, 10).delivered)

    def test_dpi_unaware_window_gets_scaled_coordinates(self):
        api, ctl = make()
        api.dpi = (96, real.DPI_AWARENESS_UNAWARE)  # GetDpiForWindow luôn trả 96 cho cửa sổ unaware
        api.sys_dpi = 144
        cx, cy = ctl.frame_to_client(1, 300, 150, (1000, 500))
        self.assertEqual((cx, cy), (200, 100))  # 300 * 96/144

    def test_dpi_aware_window_is_not_scaled(self):
        api, ctl = make()
        api.sys_dpi = 144  # hệ thống 150% nhưng cửa sổ per-monitor aware: tọa độ vật lý, không chia
        self.assertEqual(ctl.frame_to_client(1, 300, 150, (1000, 500)), (300, 150))

    def test_frame_to_client_scales_when_frame_differs(self):
        _api, ctl = make(client=(1000, 500))
        self.assertEqual(ctl.frame_to_client(1, 1000, 500, (2000, 1000)), (500, 250))

    def test_real_cursor_is_never_touched(self):
        """Bản cũ dùng SendInput/SetCursorPos; bản mới không được tham chiếu các API đó."""
        import inspect
        from src import input_controller
        src = inspect.getsource(input_controller)
        for banned in ("SendInput", "SetCursorPos", "mouse_event", "SetForegroundWindow"):
            self.assertNotIn(banned, src)


def frames(change_after_click: bool, noise: float = 0.0):
    """Nguồn khung hình giả: đổi nội dung sau khi có message click (mô phỏng game phản hồi)."""
    state = {"clicked": False, "n": 0}
    base = np.full((200, 300, 3), 60, np.uint8)
    rng = np.random.default_rng(0)

    def src():
        state["n"] += 1
        f = base.copy()
        if noise:
            f = np.clip(f.astype(int) + rng.integers(-int(noise), int(noise) + 1, f.shape), 0, 255).astype(np.uint8)
        if state["clicked"] and change_after_click:
            f[40:140, 60:240] = 200
        return f

    return state, src


class ConfirmTests(unittest.TestCase):
    def setUp(self):
        self.api, self.ctl = make(client=(300, 200))

    def hook(self, state):
        orig = self.api.post_message

        def post(h, m, w, l):
            if m == real.WM_LBUTTONDOWN:
                state["clicked"] = True
            return orig(h, m, w, l)
        self.api.post_message = post

    def test_confirmed_when_game_reacts(self):
        state, src = frames(True)
        self.hook(state)
        res = self.ctl.click_and_confirm(1, (100, 80, 60, 30), src, "nút")
        self.assertTrue(res.delivered)
        self.assertTrue(res.confirmed)
        self.assertTrue(res.ok)

    def test_delivered_but_not_confirmed_is_not_success(self):
        state, src = frames(False)
        self.hook(state)
        res = self.ctl.click_and_confirm(1, (100, 80, 60, 30), src, "nút")
        self.assertTrue(res.delivered)
        self.assertFalse(res.confirmed)
        self.assertFalse(res.ok)
        self.assertIn("không đổi", res.reason)

    def test_background_noise_does_not_fake_confirmation(self):
        state, src = frames(False, noise=6)
        self.hook(state)
        res = self.ctl.click_and_confirm(1, (100, 80, 60, 30), src, "nút")
        self.assertFalse(res.confirmed)

    def test_not_delivered_short_circuits(self):
        self.api.post_result = (False, 5)
        _state, src = frames(True)
        res = self.ctl.click_and_confirm(1, (100, 80, 60, 30), src, "nút")
        self.assertFalse(res.delivered)
        self.assertIsNone(res.confirmed)

    def test_no_frame_before_click(self):
        res = self.ctl.click_and_confirm(1, (1, 1, 5, 5), lambda: None, "nút")
        self.assertFalse(res.delivered)

    def test_hover_probe_reports_reaction(self):
        state, src = frames(True)
        orig = self.api.post_message

        def post(h, m, w, l):
            if m == real.WM_MOUSEMOVE:
                state["clicked"] = True
            return orig(h, m, w, l)
        self.api.post_message = post
        reacted, msg = self.ctl.probe_hover(1, (60, 40, 180, 100), src)
        self.assertTrue(reacted)
        self.assertIn("PHẢN HỒI", msg)

    def test_hover_probe_no_reaction(self):
        _state, src = frames(False)
        reacted, msg = self.ctl.probe_hover(1, (60, 40, 180, 100), src)
        self.assertFalse(reacted)
        self.assertIn("chưa kết luận", msg)


class RegionChangeTests(unittest.TestCase):
    def test_region_change(self):
        a = np.zeros((10, 10, 3), np.uint8)
        b = a.copy(); b[:5] = 255
        self.assertAlmostEqual(region_change(a, b), 0.5, places=2)
        self.assertEqual(region_change(a, b, (0, 5, 10, 5)), 0.0)
        self.assertEqual(region_change(a, np.zeros((5, 5, 3), np.uint8)), 1.0)


if __name__ == "__main__":
    unittest.main()
