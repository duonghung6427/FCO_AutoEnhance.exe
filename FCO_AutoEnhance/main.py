"""Điểm khởi chạy chính của FCO Auto Enhance.

Dùng:
    FCO_AutoEnhance.exe                       chạy ứng dụng
    FCO_AutoEnhance.exe --selftest            tự kiểm tra headless, ghi selftest_report.json, mã thoát 0 = đạt
    FCO_AutoEnhance.exe --selftest --report-dir <thư mục>
"""

from __future__ import annotations

import argparse
import os
import sys


def _fix_stdio_for_windowed_exe() -> None:
    """EXE windowed (console=False) có sys.stdout/stderr = None -> thư viện ghi ra console sẽ sập."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115


_fix_stdio_for_windowed_exe()

from src import win32api  # noqa: E402
from src.config import AppConfig  # noqa: E402
from src.logger import setup_logger  # noqa: E402
from src.paths import default_config_path, logs_dir, user_config_path  # noqa: E402


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="FCO_AutoEnhance", add_help=True)
    p.add_argument("--selftest", action="store_true", help="Chạy tự kiểm tra headless rồi thoát.")
    p.add_argument("--report-dir", default="", help="Thư mục ghi báo cáo selftest.")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    win32api.enable_dpi_awareness()
    logger = setup_logger(log_dir=logs_dir())

    if args.selftest:
        from src.selftest import run_selftest

        return run_selftest(args.report_dir or None, logger)

    from PySide6.QtWidgets import QApplication

    from src.ui.main_window import MainWindow

    config = AppConfig.load(user_config_path(), default_config_path())
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = MainWindow(config=config, config_path=user_config_path(), logger=logger)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
