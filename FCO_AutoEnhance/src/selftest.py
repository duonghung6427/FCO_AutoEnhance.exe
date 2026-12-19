"""Tự kiểm tra headless cho bản build (chạy trên Windows runner / máy người dùng).

Phân loại kết quả:
- PASS/FAIL (bắt buộc): tài nguyên, cấu hình, nhận diện trên ảnh tham chiếu ở nhiều tỉ lệ, Win32 binding.
- INFO: đánh giá capture/input trên CỬA SỔ THỬ NGHIỆM do chính selftest tạo (KHÔNG phải FC Online).
"""

from __future__ import annotations

import json
import logging
import sys
import time
import traceback
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, List, Optional

import cv2

from src import __version__, privilege, win32api
from src.paths import is_frozen, logs_dir, resource_path


@dataclass
class Check:
    name: str
    status: str  # PASS | FAIL | INFO | SKIP
    required: bool
    detail: str = ""


class _Runner:
    def __init__(self) -> None:
        self.checks: List[Check] = []

    def run(self, name: str, fn: Callable[[], str], required: bool = True, windows_only: bool = False) -> None:
        if windows_only and not win32api.IS_WINDOWS:
            self.checks.append(Check(name, "SKIP", required, "Chỉ chạy trên Windows"))
            return
        try:
            detail = fn()
            self.checks.append(Check(name, "PASS" if required else "INFO", required, detail or ""))
        except AssertionError as exc:
            self.checks.append(Check(name, "FAIL" if required else "INFO", required, f"Sai kỳ vọng: {exc}"))
        except Exception as exc:  # noqa: BLE001
            tb = traceback.format_exc(limit=4)
            self.checks.append(Check(name, "FAIL" if required else "INFO", required, f"{type(exc).__name__}: {exc}\n{tb}"))

    @property
    def ok(self) -> bool:
        return not any(c.status == "FAIL" and c.required for c in self.checks)


# ------------------------------------------------------------------ các kiểm tra
def _check_resources() -> str:
    need = [
        resource_path("config", "default_config.json"),
        resource_path("assets", "references", "enhance_ui_ref.jpg"),
        resource_path("assets", "references", "bulk_buy_ui_ref.jpg"),
        resource_path("assets", "templates", "anchors.json"),
        resource_path("assets", "templates", "tabs_anchor_owned.png"),
        resource_path("assets", "templates", "tabs_anchor_bulk.png"),
    ]
    missing = [str(p) for p in need if not p.exists()]
    assert not missing, f"thiếu file: {missing}"
    import rapidocr_onnxruntime

    models = list(Path(rapidocr_onnxruntime.__file__).parent.rglob("*.onnx"))
    assert len(models) >= 3, f"thiếu model OCR (.onnx tìm thấy: {len(models)})"
    return f"đủ {len(need)} file tài nguyên; {len(models)} model OCR; bundle={resource_path('.')}"


def _check_config() -> str:
    from src.config import AppConfig
    from src.paths import default_config_path

    cfg = AppConfig.load(Path("__khong_ton_tai__.json"), default_config_path())
    legacy_key = "dry" + "_run"  # chức năng đã bị xóa hoàn toàn
    assert not hasattr(cfg, legacy_key) and legacy_key not in json.dumps(cfg.__dict__, default=lambda o: o.__dict__).lower()
    assert cfg.process_name == "fczf.exe"
    roi = cfg.get_roi("enhance_button")
    assert roi.y > 0.85, f"ROI nút nâng cấp lệch: {roi}"
    return f"process={cfg.process_name}, ROI nút=({roi.x},{roi.y},{roi.w},{roi.h}), capture.mode={cfg.capture.mode}"


def _check_recognition(logger: logging.Logger) -> str:
    from src.card_recognition import CardRecognition, EnhanceScreenState, ScreenMode
    from src.config import AppConfig

    rec = CardRecognition(AppConfig(), logger=logger)
    assert rec.ocr.is_available, f"OCR không khởi tạo được: {rec.ocr.init_error}"
    refs = {
        "enhance": cv2.imread(str(resource_path("assets", "references", "enhance_ui_ref.jpg")))[18:543],
        "bulk": cv2.imread(str(resource_path("assets", "references", "bulk_buy_ui_ref.jpg")))[18:543],
    }
    out = []
    for name, base in refs.items():
        for s in (1.0, 1.25, 1.875, 2.5):
            frame = cv2.resize(base, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC if s > 1 else cv2.INTER_AREA)
            snap = rec.analyze(frame)
            tag = f"{name}@{frame.shape[1]}x{frame.shape[0]}"
            assert snap.is_confident, f"{tag}: không tin cậy ({snap.overall_confidence:.2f}) {snap.note}"
            if name == "enhance":
                assert snap.screen_mode == ScreenMode.ENHANCE_SCREEN, f"{tag}: {snap.screen_mode}"
                assert snap.target_ovr == 75 and snap.target_grade == 3, f"{tag}: ovr={snap.target_ovr} grade={snap.target_grade}"
                assert snap.material_count == 0 and snap.material_max == 5, f"{tag}: đếm phôi {snap.material_count}/{snap.material_max}"
                assert snap.state == EnhanceScreenState.NEED_MATERIAL, f"{tag}: {snap.state}"
            else:
                assert snap.screen_mode == ScreenMode.BULK_BUY_SCREEN, f"{tag}: {snap.screen_mode}"
                assert (snap.bulk_min_ovr, snap.bulk_max_ovr) == (75, 76), f"{tag}: {snap.bulk_min_ovr}-{snap.bulk_max_ovr}"
                assert snap.state != EnhanceScreenState.READY_TO_ENHANCE
            out.append(f"{tag}: tin cậy {snap.overall_confidence:.2f}")
    blank = rec.analyze(__import__("numpy").full((600, 1000, 3), 25, dtype="uint8"))
    assert not blank.is_confident, "ảnh trống bị nhận diện là tin cậy"
    return "; ".join(out)


def _check_win32() -> str:
    from src.window_manager import WindowManager

    me = privilege.query_self()
    assert me.queried, f"không truy vấn được quyền của chính tool: {me.error} (mã {me.error_code})"
    wm = WindowManager()
    exe = Path(sys.executable).name
    procs = wm._api.list_processes()  # kiểm tra binding Toolhelp32 trả dữ liệu thật
    own = win32api.current_pid()
    assert any(pid == own for pid, _pp, _n in procs), "Toolhelp32 không thấy chính tiến trình tool (lỗi binding?)"
    path, err = win32api.get_process_image_path(own)
    assert path, f"QueryFullProcessImageName lỗi (mã {err})"
    wins = wm.list_windows(min_width=1, min_height=1)
    return f"tool PID {own} {me.level_text}; {len(procs)} tiến trình; exe={exe}; {len(wins)} cửa sổ hiển thị"


def _check_backends_available() -> str:
    from src.config import CaptureConfig
    from src.screen_capture import PrintWindowBackend, ScreenCopyBackend, WgcBackend

    parts = []
    for be in (WgcBackend(CaptureConfig()), PrintWindowBackend(), ScreenCopyBackend()):
        ok, why = be.available()
        parts.append(f"{be.name}: {'có' if ok else 'KHÔNG - ' + why}")
    return "; ".join(parts)


def _check_synthetic_window(logger: logging.Logger) -> str:
    """Đánh giá capture/input trên cửa sổ thử nghiệm (INFO). Không phải kết quả của FC Online."""
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QColor, QPainter
    from PySide6.QtWidgets import QApplication, QWidget

    from src.config import AppConfig
    from src.diagnostics import ProbeMatrix, run_capture_probe
    from src.input_controller import InputController
    from src.screen_capture import ScreenCapture
    from src.window_manager import WindowManager

    app = QApplication.instance() or QApplication(sys.argv[:1])

    class Win(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle("FCO_SELFTEST_WINDOW")
            self.setGeometry(120, 120, 520, 420)
            self.phase = 0
            self.clicks = 0
            self._t = QTimer(self)
            self._t.timeout.connect(self._tick)
            self._t.start(40)

        def _tick(self) -> None:
            self.phase = (self.phase + 7) % 255
            self.update()

        def paintEvent(self, _e) -> None:  # type: ignore[no-untyped-def]
            p = QPainter(self)
            p.fillRect(self.rect(), QColor(self.phase, 80, 255 - self.phase))
            p.fillRect(20, 20, 120, 40, QColor(255, 255, 255))

        def mousePressEvent(self, _e) -> None:  # type: ignore[no-untyped-def]
            self.clicks += 1

    def pump(seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    cfg = AppConfig()
    wm = WindowManager()
    cap = ScreenCapture(wm, cfg.capture, logger)
    win = Win()
    win.show()
    win.raise_()
    pump(1.0)
    hwnd = int(win.winId())
    matrix = ProbeMatrix()
    lines: List[str] = []

    def sleeper(dt: float) -> None:
        pump(dt)

    rep = run_capture_probe(cap, wm, hwnd, seconds=1.5, interval=0.2, sleep=sleeper)
    matrix.add(rep)
    lines.append(rep.to_text())

    ictl = InputController(wm, cfg.input, logger)
    res = ictl.post_click(hwnd, 100, 100, "selftest")
    pump(0.5)
    lines.append(f"PostMessage click: delivered={res.delivered}, cửa sổ nhận {win.clicks} lần nhấn ({res.reason or 'ok'})")

    cover = Win()
    cover.setWindowFlag(__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.WindowType.WindowStaysOnTopHint, True)
    cover.setGeometry(win.geometry())
    cover.show()
    cover.raise_()
    pump(1.0)
    rep = run_capture_probe(cap, wm, hwnd, seconds=1.5, interval=0.2, sleep=sleeper)
    matrix.add(rep)
    lines.append(rep.to_text())
    cover.close()
    pump(0.3)

    win.showMinimized()
    pump(1.0)
    rep = run_capture_probe(cap, wm, hwnd, seconds=1.5, interval=0.2, sleep=sleeper)
    matrix.add(rep)
    lines.append(rep.to_text())
    lines.append(matrix.to_text())
    cap.release()
    win.close()
    return "\n" + "\n".join(lines)


# ------------------------------------------------------------------ chạy
def run_selftest(report_dir: Optional[str], logger: logging.Logger) -> int:
    out_dir = Path(report_dir) if report_dir else logs_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    r = _Runner()
    r.run("Tài nguyên & model OCR", _check_resources)
    r.run("Cấu hình (ROI đúng, không còn khóa cũ)", _check_config)
    r.run("Nhận diện trên ảnh tham chiếu (nhiều tỉ lệ, OCR thật)", lambda: _check_recognition(logger))
    r.run("Win32: Toolhelp32 / quyền / đường dẫn tiến trình", _check_win32, windows_only=True)
    r.run("Backend capture khả dụng", _check_backends_available, required=False)
    r.run("Capture + Input trên cửa sổ thử nghiệm (KHÔNG phải FC Online)", lambda: _check_synthetic_window(logger),
          required=False, windows_only=True)

    report = {
        "version": __version__,
        "platform": sys.platform,
        "frozen": is_frozen(),
        "python": sys.version.split()[0],
        "ok": r.ok,
        "checks": [asdict(c) for c in r.checks],
    }
    (out_dir / "selftest_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    text = [f"FCO Auto Enhance v{__version__} selftest | frozen={is_frozen()} | {'ĐẠT' if r.ok else 'KHÔNG ĐẠT'}"]
    for c in r.checks:
        text.append(f"[{c.status}] {'(bắt buộc) ' if c.required else ''}{c.name}: {c.detail}")
    (out_dir / "selftest_report.txt").write_text("\n".join(text), encoding="utf-8")
    try:
        print("\n".join(text))
    except Exception:  # noqa: BLE001
        pass
    return 0 if r.ok else 1
