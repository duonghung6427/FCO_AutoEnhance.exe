"""Luồng nền theo dõi game: dò tiến trình/quyền, capture xem trước tự động, nhận diện định kỳ.

Chạy hoàn toàn ngoài UI thread nên giao diện không bị treo khi capture hoặc OCR.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

from src import privilege
from src.card_recognition import CardRecognition, RecognitionSnapshot
from src.config import AppConfig
from src.screen_capture import CaptureResult, ScreenCapture
from src.vision import ComputerVision
from src.window_manager import GameDetectionResult, WindowInfo, WindowManager

PREVIEW_MAX_WIDTH = 960
DETECT_INTERVAL_S = 2.0


@dataclass
class MonitorUpdate:
    """Gói dữ liệu gửi sang UI."""

    detection: Optional[GameDetectionResult] = None
    window: Optional[WindowInfo] = None
    admin: Optional[privilege.AdminCheck] = None
    capture: Optional[CaptureResult] = None
    snapshot: Optional[RecognitionSnapshot] = None
    preview: Optional[np.ndarray] = None  # BGR đã vẽ nhận diện, đã thu nhỏ
    capture_status: str = ""
    timestamp: float = field(default_factory=time.time)


class GameMonitor:
    """Thread nền cập nhật liên tục trạng thái game, capture và nhận diện."""

    def __init__(
        self,
        config: AppConfig,
        wm: WindowManager,
        capture: ScreenCapture,
        recognition: CardRecognition,
        on_update: Callable[[MonitorUpdate], None],
        own_hwnd: Callable[[], Optional[int]] = lambda: None,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.config = config
        self.wm = wm
        self.capture = capture
        self.recognition = recognition
        self._on_update = on_update
        self._own_hwnd = own_hwnd
        self._log = logger or logging.getLogger("FCOAutoEnhance")
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._forced_hwnd: Optional[int] = None
        self._workflow_active = False
        self._self_priv = None
        self._last_snapshot: Optional[RecognitionSnapshot] = None
        self.current_hwnd: Optional[int] = None

    # ---- điều khiển ----
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="FCO-Monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3.0)

    def force_window(self, hwnd: Optional[int]) -> None:
        with self._lock:
            self._forced_hwnd = hwnd

    def set_workflow_active(self, active: bool) -> None:
        self._workflow_active = active

    def feed_snapshot(self, snap: RecognitionSnapshot) -> None:
        """Workflow chia sẻ kết quả nhận diện để xem trước không phải OCR lại."""
        self._last_snapshot = snap

    # ---- vòng lặp ----
    def _run(self) -> None:
        last_detect = 0.0
        last_analysis = 0.0
        detection: Optional[GameDetectionResult] = None
        window: Optional[WindowInfo] = None
        admin: Optional[privilege.AdminCheck] = None
        preview_s = max(0.05, self.config.capture.preview_interval_ms / 1000.0)
        analysis_s = max(0.3, self.config.capture.analysis_interval_ms / 1000.0)

        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                if detection is None or window is None or t0 - last_detect >= DETECT_INTERVAL_S:
                    last_detect = t0
                    detection, window, admin = self._detect()
                    if window is not None:
                        self.current_hwnd = window.hwnd
                    else:
                        self.current_hwnd = None
                        self.capture.release()

                update = MonitorUpdate(detection=detection, window=window, admin=admin)
                if window is not None:
                    # cập nhật thông tin cửa sổ (kích thước, thu nhỏ)
                    fresh = self.wm.get_window_info(window.hwnd)
                    if fresh is None:
                        detection, window = None, None
                        last_detect = 0.0
                        continue
                    window = fresh
                    update.window = window
                    res = self.capture.capture(window.hwnd)
                    update.capture = res
                    update.capture_status = self.capture.status_text()
                    frame = res.frame
                    if res.ok and frame is not None and not self._workflow_active and t0 - last_analysis >= analysis_s:
                        last_analysis = t0
                        self._last_snapshot = self.recognition.analyze(frame)
                    snap = self._last_snapshot
                    update.snapshot = snap
                    if frame is not None:
                        dets = snap.detections if (snap and res.ok) else []
                        update.preview = ComputerVision.draw_detections_overlay(frame, dets, max_width=PREVIEW_MAX_WIDTH)
                else:
                    update.capture_status = ""
                self._on_update(update)
            except Exception as exc:  # noqa: BLE001
                self._log.exception("Lỗi trong luồng theo dõi: %s", exc)
                self._stop.wait(1.0)
            elapsed = time.monotonic() - t0
            self._stop.wait(max(0.02, preview_s - elapsed))

    def _detect(self):  # type: ignore[no-untyped-def]
        with self._lock:
            forced = self._forced_hwnd
        if forced:
            info = self.wm.get_window_info(forced)
            if info is None:
                return GameDetectionResult(self.config.process_name, message="Cửa sổ đã chọn thủ công không còn tồn tại."), None, None
            det = GameDetectionResult(
                process_name=info.process_name, pids=[info.pid], windows=[info], selected_window=info,
                message=f"Chọn thủ công: {info.display_label}",
            )
            return det, info, self._admin_for(info.pid)
        det = self.wm.detect_game(self.config.process_name, self.config.window_title_keyword, self._own_hwnd())
        info = det.selected_window
        return det, info, (self._admin_for(info.pid) if info else None)

    def _admin_for(self, pid: int) -> privilege.AdminCheck:
        if self._self_priv is None or not self._self_priv.queried:
            self._self_priv = privilege.query_self()
        return privilege.evaluate(self._self_priv, privilege.query_pid(pid))
