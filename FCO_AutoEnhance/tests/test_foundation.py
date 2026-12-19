"""Test nền tảng: cấu hình, đường dẫn, quyền, dò game, không còn Dry Run."""

import json
import re
import tempfile
import unittest
from pathlib import Path

from tests.helpers import ROOT, FakeWin32

from src import privilege
from src.config import AppConfig, default_rois
from src.window_manager import WindowManager


class ConfigTests(unittest.TestCase):
    def test_defaults_have_correct_button_roi(self):
        cfg = AppConfig()
        self.assertGreater(cfg.get_roi("enhance_button").y, 0.85)

    def test_old_config_rois_do_not_override_defaults(self):
        """Lỗi cũ: ROI cũ trong JSON ghi đè ROI mặc định -> click sai vị trí."""
        old = {"dry_run": False, "rois": {"enhance_button": [0.7, 0.78, 0.18, 0.08]}, "target": {"x": 1, "target_grade": 7}}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.json"
            p.write_text(json.dumps(old), encoding="utf-8")
            cfg = AppConfig.load(p, ROOT / "config" / "default_config.json")
        self.assertEqual(cfg.get_roi("enhance_button").y, default_rois()["enhance_button"][1])
        self.assertEqual(cfg.target.target_grade, 7)  # giá trị người dùng hợp lệ vẫn được giữ

    def test_unknown_keys_ignored_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "u.json"
            cfg = AppConfig()
            cfg.stop.max_attempts = 33
            cfg.save(p)
            self.assertEqual(AppConfig.load(p).stop.max_attempts, 33)

    def test_default_json_matches_schema_and_has_no_rois(self):
        raw = json.loads((ROOT / "config" / "default_config.json").read_text(encoding="utf-8"))
        self.assertEqual(raw["schema_version"], 2)
        self.assertNotIn("rois", raw)


class DryRunRemovedTests(unittest.TestCase):
    def test_no_dry_run_anywhere_in_project(self):
        pattern = re.compile(r"dry[_ -]?run", re.IGNORECASE)
        offenders = []
        for p in list(ROOT.glob("src/**/*.py")) + [ROOT / "main.py", ROOT / "config" / "default_config.json", ROOT / "README.md"]:
            if pattern.search(p.read_text(encoding="utf-8")):
                offenders.append(str(p.relative_to(ROOT)))
        self.assertEqual(offenders, [])


def priv(pid, queried=True, elevated=False, integrity=0x2000, err=0, error=""):
    return privilege.PrivilegeInfo(pid=pid, queried=queried, elevated=elevated, integrity=integrity, error_code=err, error=error)


class PrivilegeLogicTests(unittest.TestCase):
    def test_tool_admin_game_admin_is_compatible_and_verified(self):
        r = privilege.evaluate(priv(1, elevated=True, integrity=0x3000), priv(2, elevated=True, integrity=0x3000))
        self.assertTrue(r.verified)
        self.assertFalse(r.blocked)

    def test_blocked_only_when_verified_lower(self):
        r = privilege.evaluate(priv(1, elevated=False, integrity=0x2000), priv(2, elevated=True, integrity=0x3000))
        self.assertTrue(r.blocked)
        self.assertTrue(r.verified)

    def test_game_query_denied_is_not_reported_as_missing_admin(self):
        game = priv(2, queried=False, elevated=None, integrity=None, err=5, error="Access Denied, mã 5")
        r = privilege.evaluate(priv(1, elevated=True, integrity=0x3000), game)
        self.assertFalse(r.blocked)
        self.assertFalse(r.verified)
        self.assertIn("mã 5", r.message)

    def test_tool_query_failure_does_not_block(self):
        r = privilege.evaluate(priv(1, queried=False, elevated=None, integrity=None, error="x"), priv(2))
        self.assertFalse(r.blocked)

    def test_pids_are_distinct_in_message(self):
        r = privilege.evaluate(priv(111, elevated=True, integrity=0x3000), priv(222, elevated=True, integrity=0x3000))
        self.assertIn("111", r.message)
        self.assertIn("222", r.message)

    def test_integrity_names(self):
        self.assertEqual(privilege.integrity_name(0x3000), "High")
        self.assertEqual(privilege.integrity_name(0x2000), "Medium")


class WindowManagerTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeWin32()
        self.wm = WindowManager(api=self.api)

    def test_no_process_no_title_fallback(self):
        """Không còn nhận nhầm cửa sổ của tiến trình khác chỉ vì trùng tiêu đề."""
        self.api.procs = [(10, 1, "chrome.exe")]
        self.api.add_window(1, 10, title="FC ONLINE - Google Chrome")
        res = self.wm.detect_game("fczf.exe", "FC ONLINE")
        self.assertIsNone(res.selected_window)
        self.assertIn("Không tìm thấy tiến trình", res.message)

    def test_selects_main_process_window_and_reports_auxiliary(self):
        self.api.procs = [(100, 1, "fczf.exe"), (101, 100, "fczf.exe"), (9, 1, "explorer.exe")]
        self.api.paths = {100: (r"C:\Games\fczf.exe", 0), 101: (r"C:\Games\fczf.exe", 0)}
        self.api.add_window(11, 101, title="", client=(100, 50))  # cửa sổ phụ nhỏ
        self.api.add_window(12, 100, title="FC ONLINE", client=(1920, 1080))
        res = self.wm.detect_game("fczf.exe", "FC ONLINE")
        self.assertEqual(res.selected_window.hwnd, 12)
        self.assertEqual(res.main_pid, 100)
        self.assertIn(101, res.auxiliary_pids)
        self.assertIn(r"C:\Games\fczf.exe", res.message)

    def test_minimized_window_is_kept(self):
        self.api.procs = [(100, 1, "fczf.exe")]
        self.api.add_window(12, 100, title="FC ONLINE", client=(1280, 720), minimized=True)
        res = self.wm.detect_game("fczf.exe", "FC ONLINE")
        self.assertIsNotNone(res.selected_window)
        self.assertTrue(res.selected_window.is_minimized)

    def test_process_found_but_no_window(self):
        self.api.procs = [(100, 1, "fczf.exe")]
        res = self.wm.detect_game("fczf.exe", "FC ONLINE")
        self.assertEqual(res.pids, [100])
        self.assertIsNone(res.selected_window)
        self.assertIn("chưa có cửa sổ", res.message)

    def test_access_denied_path_is_reported_not_silenced(self):
        self.api.procs = [(100, 1, "fczf.exe")]
        self.api.paths = {100: ("", 5)}
        self.api.add_window(12, 100)
        res = self.wm.detect_game("fczf.exe", "FC ONLINE")
        self.assertIn("không đọc được đường dẫn", res.message)

    def test_exact_process_name_match_only(self):
        self.api.procs = [(100, 1, "fczf.exe.bak"), (101, 1, "xfczf.exe")]
        self.assertEqual(self.wm.find_processes_by_name("fczf.exe"), [])

    def test_occlusion_detection(self):
        self.api.add_window(1, 10, client=(800, 600), origin=(0, 0))
        self.assertFalse(self.wm.client_occlusion(1).is_occluded)
        self.api.add_window(2, 11, client=(800, 600), origin=(0, 0))
        self.api.order.remove(2); self.api.order.insert(0, 2)  # cửa sổ 2 phủ lên trên
        occ = self.wm.client_occlusion(1)
        self.assertTrue(occ.is_occluded)
        self.assertEqual(occ.fraction, 1.0)
        self.assertIn(2, occ.covering_hwnds)

    def test_restore_no_activate(self):
        self.api.add_window(1, 10, minimized=True)
        self.assertTrue(self.wm.restore_no_activate(1))
        self.assertEqual(self.api.restored, [1])


if __name__ == "__main__":
    unittest.main()
