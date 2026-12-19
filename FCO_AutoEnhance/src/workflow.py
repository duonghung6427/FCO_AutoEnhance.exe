"""Luồng tự động nâng cấp: capture -> nhận diện -> (khi sẵn sàng) click nền -> xác nhận phản hồi -> đọc kết quả.

Nguyên tắc an toàn:
- Chỉ click khi nhận diện TIN CẬY, đúng màn hình Nâng cấp và trạng thái SẴN SÀNG (kiểm tra lại ngay trước click).
- Không bao giờ click ở màn hình Mua hàng loạt (nút ở cùng vị trí sẽ MUA THẬT).
- Click chỉ được tính khi game phản hồi (ảnh đổi); không phản hồi -> dừng với lý do rõ ràng.
- Kết quả nâng cấp được xác định bằng so sánh cấp thẻ (OCR) trước/sau, không phải hằng số; không đọc được -> "không rõ".
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

import cv2

from src.card_recognition import CardRecognition, EnhanceScreenState, RecognitionSnapshot, ScreenMode
from src.config import AppConfig
from src.input_controller import InputController
from src.paths import debug_dir
from src.screen_capture import CaptureResult, ScreenCapture
from src.vision import ComputerVision

SETTLE_TIMEOUT_S = 20.0
NEED_MATERIAL_STOP_S = 15.0


@dataclass
class WorkflowStats:
    attempts: int = 0
    successes: int = 0
    failures: int = 0
    unknown_outcomes: int = 0
    unconfirmed_clicks: int = 0
    consecutive_failures: int = 0
    started_at: float = 0.0
    stop_reason: str = ""

    @property
    def elapsed(self) -> float:
        return time.time() - self.started_at if self.started_at else 0.0


SnapshotCb = Callable[[CaptureResult, RecognitionSnapshot], None]
FinishedCb = Callable[[WorkflowStats], None]


class EnhancementWorkflow:
    """Điều khiển vòng lặp tự động trong thread riêng (không chặn UI)."""

    def __init__(
        self,
        config: AppConfig,
        capture: ScreenCapture,
        recognition: CardRecognition,
        input_ctl: InputController,
        logger: Optional[logging.Logger] = None,
        on_snapshot: Optional[SnapshotCb] = None,
        on_finished: Optional[FinishedCb] = None,
    ) -> None:
        self.config = config
        self.capture = capture
        self.recognition = recognition
        self.input = input_ctl
        self._log = logger or logging.getLogger("FCOAutoEnhance")
        self._on_snapshot = on_snapshot
        self._on_finished = on_finished
        self.stats = WorkflowStats()
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._debug_saved = 0

    # ---- điều khiển ----
    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, hwnd: int) -> None:
        if self.is_running:
            return
        self.stats = WorkflowStats(started_at=time.time())
        self._stop.clear()
        self._paused.clear()
        self.input.clear_emergency()
        self.recognition.reset()
        self._thread = threading.Thread(target=self._run, args=(hwnd,), name="FCO-Workflow", daemon=True)
        self._thread.start()

    def stop(self, reason: str = "Người dùng nhấn Stop") -> None:
        if not self.stats.stop_reason:
            self.stats.stop_reason = reason
        self._stop.set()

    def emergency_stop(self) -> None:
        self.input.emergency_stop()
        self.stop("EMERGENCY STOP")

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def join(self, timeout: Optional[float] = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _finish(self, reason: str) -> None:
        if not self.stats.stop_reason:
            self.stats.stop_reason = reason
        self._log.warning("DỪNG: %s", self.stats.stop_reason)
        self._stop.set()

    def _wait(self, seconds: float) -> bool:
        """Ngủ có thể ngắt; trả về True nếu bị yêu cầu dừng."""
        return self._stop.wait(max(0.0, seconds))

    # ---- vòng lặp ----
    def _analyze(self, hwnd: int) -> tuple[CaptureResult, Optional[RecognitionSnapshot]]:
        res = self.capture.capture(hwnd)
        if not res.ok or res.frame is None:
            return res, None
        snap = self.recognition.analyze(res.frame)
        if self._on_snapshot:
            try:
                self._on_snapshot(res, snap)
            except Exception as exc:  # noqa: BLE001
                self._log.debug("Callback snapshot lỗi: %s", exc)
        return res, snap

    def _run(self, hwnd: int) -> None:
        cfg, st = self.config, self.stats
        self._log.info("BẮT ĐẦU workflow trên HWND %s (tối đa %d lần).", hwnd, cfg.stop.max_attempts)
        capture_fail = 0
        last_progress = time.monotonic()
        need_since: Optional[float] = None
        consecutive_unconfirmed = 0
        try:
            while not self._stop.is_set():
                if self._paused.is_set():
                    if self._wait(0.2):
                        break
                    continue
                if st.attempts >= cfg.stop.max_attempts:
                    self._finish(f"Đã đạt số lần tối đa ({cfg.stop.max_attempts}).")
                    break

                res, snap = self._analyze(hwnd)
                if snap is None:
                    capture_fail += 1
                    if capture_fail in (1, 5) or capture_fail % 10 == 0:
                        self._log.error("Capture thất bại (%d lần liên tiếp): %s", capture_fail, res.error)
                    if capture_fail >= cfg.stop.max_capture_failures:
                        self._finish(f"Capture thất bại {capture_fail} lần liên tiếp: {res.error}")
                        break
                    if self._wait(0.5):
                        break
                    continue
                capture_fail = 0

                on_enhance = snap.is_confident and snap.screen_mode == ScreenMode.ENHANCE_SCREEN
                if on_enhance and cfg.stop.stop_on_target_reached and snap.target_grade is not None \
                        and snap.target_grade >= cfg.target.target_grade:
                    self._finish(f"Thẻ đã đạt cấp mục tiêu +{snap.target_grade}.")
                    break

                if on_enhance and snap.state == EnhanceScreenState.READY_TO_ENHANCE:
                    need_since = None
                    outcome = self._enhance_once(hwnd, snap)
                    if outcome == "stop":
                        break
                    if outcome == "unconfirmed":
                        consecutive_unconfirmed += 1
                        if consecutive_unconfirmed >= cfg.input.max_unconfirmed:
                            self._finish(
                                f"Game không phản hồi input sau {consecutive_unconfirmed} lần thử "
                                "(PostMessage không được game tiếp nhận hoặc click trượt nút)."
                            )
                            break
                    else:
                        consecutive_unconfirmed = 0
                        last_progress = time.monotonic()
                    if self._wait(cfg.stop.delay_between_clicks_ms / 1000.0):
                        break
                    continue

                # Không ở trạng thái hành động
                if on_enhance and snap.state == EnhanceScreenState.NEED_MATERIAL and cfg.stop.stop_on_material_empty:
                    need_since = need_since or time.monotonic()
                    if time.monotonic() - need_since > NEED_MATERIAL_STOP_S:
                        self._finish(f"Chưa đủ phôi/nút chưa sáng quá {NEED_MATERIAL_STOP_S:.0f}s: {snap.note}")
                        break
                else:
                    need_since = None
                if time.monotonic() - last_progress > cfg.stop.max_idle_seconds:
                    self._finish(f"Không có tiến triển trong {cfg.stop.max_idle_seconds}s. Lý do gần nhất: {snap.note or snap.status_text}")
                    break
                if self._wait(0.8):
                    break
        except Exception as exc:  # noqa: BLE001 - không để thread chết im lặng
            self._log.exception("Lỗi không mong đợi trong workflow")
            self._finish(f"Lỗi nội bộ: {type(exc).__name__}: {exc}")
        finally:
            if not st.stop_reason:
                st.stop_reason = "Đã dừng"
            self._log.info(
                "KẾT THÚC | lần: %d | thành công: %d | thất bại: %d | không rõ: %d | chưa xác nhận: %d | lý do: %s",
                st.attempts, st.successes, st.failures, st.unknown_outcomes, st.unconfirmed_clicks, st.stop_reason,
            )
            if self._on_finished:
                try:
                    self._on_finished(st)
                except Exception as exc:  # noqa: BLE001
                    self._log.debug("Callback finished lỗi: %s", exc)

    # ---- một lần nâng cấp ----
    def _enhance_once(self, hwnd: int, snap: RecognitionSnapshot) -> str:
        """Trả về 'done' | 'unconfirmed' | 'stop'."""
        cfg, st = self.config, self.stats

        # Kiểm tra lại ngay trước khi click (trạng thái có thể vừa đổi)
        res = self.capture.capture(hwnd)
        if not res.ok or res.frame is None:
            self._log.warning("Bỏ qua click: capture lại thất bại (%s).", res.error)
            return "unconfirmed"
        fresh = self.recognition.analyze(res.frame)
        if not (fresh.is_confident and fresh.screen_mode == ScreenMode.ENHANCE_SCREEN
                and fresh.state == EnhanceScreenState.READY_TO_ENHANCE and fresh.enhance_button_box):
            self._log.info("Bỏ qua click: trạng thái đã thay đổi (%s).", fresh.state.value)
            return "done"

        grade_before = fresh.target_grade
        self._save_debug("truoc_click", res.frame, fresh)
        result = self.input.click_and_confirm(
            hwnd, fresh.enhance_button_box, lambda: self.capture.capture_client(hwnd), label="Tiếp theo"
        )
        if not result.delivered:
            self._finish(f"Không gửi được input: {result.reason}")
            return "stop"
        if not result.confirmed:
            st.unconfirmed_clicks += 1
            self._log.error("Click CHƯA ĐƯỢC XÁC NHẬN: %s", result.reason)
            self._save_debug("khong_phan_hoi", res.frame, fresh)
            return "unconfirmed"

        st.attempts += 1
        self._log.info("Lần %d: game đã phản hồi click (thay đổi %.3f, nhiễu nền %.3f).", st.attempts, result.change, result.noise)
        if self._wait(cfg.stop.animation_wait_ms / 1000.0):
            return "stop"

        after = self._wait_for_settled(hwnd)
        if self._stop.is_set():
            return "stop"
        self._record_outcome(grade_before, after)
        if st.consecutive_failures >= cfg.stop.max_consecutive_failures:
            self._finish(f"Thất bại liên tiếp {st.consecutive_failures} lần.")
            return "stop"
        if st.unknown_outcomes >= cfg.stop.max_unknown_outcomes:
            self._finish(
                f"Không đọc được kết quả {st.unknown_outcomes} lần (giao diện sau nâng cấp chưa được hiệu chuẩn?)."
            )
            return "stop"
        return "done"

    def _wait_for_settled(self, hwnd: int) -> Optional[RecognitionSnapshot]:
        """Chờ giao diện trở lại màn hình Nâng cấp ổn định để đọc cấp thẻ."""
        deadline = time.monotonic() + SETTLE_TIMEOUT_S
        last: Optional[RecognitionSnapshot] = None
        while time.monotonic() < deadline and not self._stop.is_set():
            _res, snap = self._analyze(hwnd)
            if snap is not None and snap.is_confident and snap.screen_mode == ScreenMode.ENHANCE_SCREEN \
                    and snap.target_grade is not None:
                return snap
            last = snap
            if self._wait(0.6):
                break
        if last is not None:
            self._log.warning("Giao diện chưa trở lại màn hình Nâng cấp sau %.0fs: %s", SETTLE_TIMEOUT_S, last.note or last.status_text)
        return None

    def _record_outcome(self, grade_before: Optional[int], after: Optional[RecognitionSnapshot]) -> None:
        st = self.stats
        grade_after = after.target_grade if after is not None else None
        if grade_before is None or grade_after is None:
            st.unknown_outcomes += 1
            self._log.warning("Kết quả: KHÔNG RÕ (không đọc được cấp thẻ trước/sau: %s -> %s).", grade_before, grade_after)
            return
        if grade_after > grade_before:
            st.successes += 1
            st.consecutive_failures = 0
            self._log.info("Kết quả: THÀNH CÔNG (cấp %d -> %d).", grade_before, grade_after)
        else:
            st.failures += 1
            st.consecutive_failures += 1
            self._log.info("Kết quả: THẤT BẠI (cấp %d -> %d).", grade_before, grade_after)

    def _save_debug(self, tag: str, frame, snap: RecognitionSnapshot) -> None:
        if not self.config.save_debug_frames or self._debug_saved >= 50:
            return
        try:
            out = debug_dir()
            out.mkdir(parents=True, exist_ok=True)
            img = ComputerVision.draw_detections_overlay(frame, snap.detections, max_width=1600)
            cv2.imwrite(str(out / f"{time.strftime('%Y%m%d_%H%M%S')}_{tag}.png"), img)
            self._debug_saved += 1
        except Exception as exc:  # noqa: BLE001
            self._log.debug("Không lưu được ảnh debug: %s", exc)
