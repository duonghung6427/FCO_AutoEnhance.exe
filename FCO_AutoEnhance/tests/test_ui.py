"""Smoke test giao diện (offscreen): dựng cửa sổ, nhận cập nhật, không có nút chụp thủ công/Dry Run."""

import logging
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

from tests.helpers import ref_client

from src.config import AppConfig


class UiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_window_builds_and_handles_updates(self):
        from PySide6.QtWidgets import QPushButton

        from src.card_recognition import CardRecognition
        from src.monitor import MonitorUpdate
        from src.screen_capture import CaptureResult, CaptureState
        from src.ui.main_window import MainWindow
        from src.window_manager import GameDetectionResult, WindowInfo

        with tempfile.TemporaryDirectory() as d:
            logger = logging.getLogger("ui_test")
            win = MainWindow(AppConfig(), logger, Path(d) / "u.json")
            try:
                texts = [b.text() for b in win.findChildren(QPushButton)]
                joined = " ".join(texts).lower()
                self.assertIn("start", joined)
                self.assertIn("stop", joined)
                self.assertIn("emergency", joined)
                self.assertNotIn("dry", joined)
                self.assertNotIn("chụp", joined)  # không còn nút chụp thủ công

                info = WindowInfo(1, "FC ONLINE", "cls", 4321, "fczf.exe", 0, 0, 1024, 525)
                frame = ref_client("enhance_ui_ref.jpg")
                snap = CardRecognition(win.config, logger=logger).analyze(frame)
                from src.vision import ComputerVision
                prev = ComputerVision.draw_detections_overlay(frame, snap.detections, max_width=960)
                upd = MonitorUpdate(
                    detection=GameDetectionResult("fczf.exe", [4321], [], [info], info, [], "ok"),
                    window=info,
                    capture=CaptureResult(True, frame, "WGC", CaptureState.NORMAL, "", 1024, 525, 0.05),
                    snapshot=snap, preview=prev, capture_status="WGC: 10 frame",
                )
                win._on_update(upd)
                self.assertIn("ĐÃ KẾT NỐI", win.lbl_game.text())
                self.assertIn("4321", win.lbl_proc.text())
                self.assertIn("WGC", win.lbl_capture.text())
                self.assertIn("THÀNH CÔNG", win.lbl_recog.text())
                self.assertIn("OVR thẻ: 75", win.txt_result.toPlainText())
                self.assertIsNotNone(win.lbl_preview.pixmap())

                win._on_update(MonitorUpdate(detection=GameDetectionResult("fczf.exe", message="Không tìm thấy tiến trình fczf.exe")))
                self.assertIn("CHƯA KẾT NỐI", win.lbl_game.text())
            finally:
                win.close()
            self.assertTrue((Path(d) / "u.json").exists())  # đóng cửa sổ lưu cấu hình người dùng


if __name__ == "__main__":
    unittest.main()
