"""Capture khung hình game theo nhiều backend, đánh giá riêng theo trạng thái cửa sổ.

Backend (thứ tự ``auto``):
1. **WGC** (Windows Graphics Capture theo HWND, gói ``windows-capture``): chụp nội dung cửa sổ độc lập với
   cửa sổ che phía trên. KHÔNG có frame mới khi cửa sổ thu nhỏ; game phải còn render. Chưa kiểm chứng trên FCO.
2. **PrintWindow** (PW_RENDERFULLCONTENT): đôi khi trả ảnh đen/cũ với game DirectX - phải kiểm tra ảnh.
3. **Screen copy** (mss): copy pixel màn hình. CHỈ dùng khi cửa sổ hiển thị và KHÔNG bị che (nếu bị che nó
   sẽ chụp nhầm cửa sổ khác - lỗi của phiên bản cũ).

Mỗi lần capture trả về ``CaptureResult`` ghi rõ phương pháp, trạng thái cửa sổ, tuổi frame và lý do từng
backend thất bại. Ảnh không tươi (WGC không còn frame mới) KHÔNG được coi là thành công.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Tuple

import numpy as np

from src import win32api
from src.config import CaptureConfig
from src.window_manager import WindowInfo, WindowManager


class CaptureState(str, Enum):
    """Trạng thái cửa sổ game tại thời điểm capture."""

    NORMAL = "Hiển thị bình thường"
    OCCLUDED = "Bị cửa sổ khác che"
    MINIMIZED = "Đang thu nhỏ"
    UNKNOWN = "Không xác định"


class CaptureError(Exception):
    """Backend không lấy được ảnh (kèm lý do đọc được)."""


@dataclass
class BackendAttempt:
    backend: str
    ok: bool
    detail: str
    elapsed_ms: float = 0.0
    age_s: float = 0.0


@dataclass
class BackendFrame:
    frame: np.ndarray
    age_s: float = 0.0
    note: str = ""


@dataclass
class CaptureResult:
    ok: bool
    frame: Optional[np.ndarray] = None  # có thể có cả khi ok=False (ảnh cũ chỉ để xem trước)
    method: str = ""
    state: CaptureState = CaptureState.UNKNOWN
    error: str = ""
    width: int = 0
    height: int = 0
    frame_age_s: float = 0.0
    note: str = ""
    attempts: List[BackendAttempt] = field(default_factory=list)
    timestamp: float = field(default_factory=time.time)

    @property
    def summary(self) -> str:
        if self.ok:
            return f"{self.method} | {self.state.value} | {self.width}x{self.height} | frame {self.frame_age_s * 1000:.0f} ms"
        return f"THẤT BẠI | {self.state.value} | {self.error}"


# ---------------------------------------------------------------- tiện ích ảnh
def is_frame_blank(frame: Optional[np.ndarray]) -> bool:
    """Ảnh đen hoặc đồng màu (PrintWindow/DirectX thường trả ảnh kiểu này khi không đọc được)."""
    if frame is None or frame.size == 0:
        return True
    sample = frame[:: max(1, frame.shape[0] // 64), :: max(1, frame.shape[1] // 64)]
    return float(sample.mean()) < 2.0 or float(sample.std()) < 1.5


def crop_to_client(
    frame: np.ndarray,
    client_size: Tuple[int, int],
    client_origin: Tuple[int, int],
    window_bounds: Optional[Tuple[int, int, int, int]],
) -> Tuple[np.ndarray, str]:
    """Cắt khung WGC (cả cửa sổ gồm thanh tiêu đề/viền) về vùng client.

    ``window_bounds``: khung nhìn thấy của cửa sổ theo tọa độ màn hình (DWM extended frame bounds).
    Trả về (ảnh, ghi chú). Ghi chú nêu rõ nếu phải ước lượng.
    """
    fh, fw = frame.shape[:2]
    cw, ch = client_size
    if cw <= 0 or ch <= 0:
        return frame, "client 0x0: không cắt"
    if (fw, fh) == (cw, ch):
        return frame, "khung WGC = vùng client"
    if window_bounds is not None:
        l, t, r, b = window_bounds
        if abs((r - l) - fw) <= 2 and abs((b - t) - fh) <= 2:
            x0, y0 = client_origin[0] - l, client_origin[1] - t
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(fw, x0 + cw), min(fh, y0 + ch)
            if x1 - x0 > 0 and y1 - y0 > 0:
                return frame[y0:y1, x0:x1], f"cắt từ khung cửa sổ tại ({x0},{y0})"
    if fw >= cw and fh >= ch:
        border = (fw - cw) // 2
        x0, y0 = border, max(0, fh - ch - border)
        return frame[y0 : y0 + ch, x0 : x0 + cw], f"ƯỚC LƯỢNG viền ({x0},{y0}); WGC {fw}x{fh} vs client {cw}x{ch}"
    return frame, f"CẢNH BÁO kích thước WGC {fw}x{fh} khác client {cw}x{ch} (DPI?)"


# ---------------------------------------------------------------- backend
class CaptureBackend:
    name = "base"

    def available(self) -> Tuple[bool, str]:
        return True, ""

    def grab(self, info: WindowInfo, state: CaptureState, wm: WindowManager) -> BackendFrame:
        raise NotImplementedError

    def release(self) -> None:
        pass

    def status(self) -> str:
        return ""


class WgcBackend(CaptureBackend):
    """Windows Graphics Capture theo HWND, phiên chạy nền, lưu frame mới nhất."""

    name = "WGC"

    def __init__(self, cfg: CaptureConfig, logger: Optional[logging.Logger] = None, module=None) -> None:  # type: ignore[no-untyped-def]
        self._cfg = cfg
        self._log = logger or logging.getLogger("FCOAutoEnhance")
        self._module = module
        self._avail: Optional[Tuple[bool, str]] = None
        self._lock = threading.Lock()
        self._control = None
        self._hwnd = 0
        self._latest: Optional[Tuple[np.ndarray, float]] = None
        self._frames_total = 0
        self._session_started = 0.0
        self._closed = False
        self._cb_error = ""

    def available(self) -> Tuple[bool, str]:
        if self._avail is None:
            if self._module is not None:
                self._avail = (True, "")
            else:
                try:
                    import windows_capture as wc  # noqa: WPS433

                    self._module = wc
                    self._avail = (True, "")
                except Exception as exc:  # noqa: BLE001
                    self._avail = (False, f"Không nạp được gói windows-capture ({type(exc).__name__}: {exc})")
        return self._avail

    # -- phiên
    def _stop_locked(self) -> None:
        ctrl, self._control = self._control, None
        if ctrl is not None:
            try:
                ctrl.stop()
            except Exception as exc:  # noqa: BLE001
                self._log.debug("Dừng phiên WGC lỗi: %s", exc)
        self._latest = None
        self._frames_total = 0
        self._closed = False

    def _start_locked(self, hwnd: int) -> None:
        ok, why = self.available()
        if not ok:
            raise CaptureError(why)
        wc = self._module
        try:
            cap = wc.WindowsCapture(
                cursor_capture=False,
                draw_border=False,
                minimum_update_interval=int(self._cfg.wgc_min_update_interval_ms),
                window_hwnd=int(hwnd),
            )
        except Exception as exc:  # noqa: BLE001
            raise CaptureError(f"WGC không tạo được phiên cho HWND {hwnd}: {type(exc).__name__}: {exc}") from exc

        def on_frame_arrived(frame, control):  # type: ignore[no-untyped-def]
            try:
                bgr = np.ascontiguousarray(frame.frame_buffer[:, :, :3])  # sao chép: buffer gốc chỉ hợp lệ trong callback
                with self._lock:
                    self._latest = (bgr, time.monotonic())
                    self._frames_total += 1
            except Exception as exc:  # noqa: BLE001
                self._cb_error = f"{type(exc).__name__}: {exc}"

        def on_closed():  # type: ignore[no-untyped-def]
            self._closed = True

        cap.event(on_frame_arrived)
        cap.event(on_closed)
        try:
            self._control = cap.start_free_threaded()
        except Exception as exc:  # noqa: BLE001
            raise CaptureError(f"WGC không bắt đầu được: {type(exc).__name__}: {exc}") from exc
        self._hwnd = hwnd
        self._session_started = time.monotonic()
        self._cb_error = ""
        self._log.info("Đã mở phiên WGC cho HWND %s.", hwnd)

    def _ensure_session(self, hwnd: int) -> None:
        with self._lock:
            alive = self._control is not None and self._hwnd == hwnd and not self._closed
            if alive:
                try:
                    alive = not self._control.is_finished()
                except Exception:  # noqa: BLE001
                    alive = False
            if alive:
                return
            self._stop_locked()
            self._start_locked(hwnd)

    def grab(self, info: WindowInfo, state: CaptureState, wm: WindowManager) -> BackendFrame:
        self._ensure_session(info.hwnd)
        deadline = time.monotonic() + float(self._cfg.wgc_first_frame_timeout_s)
        while True:
            with self._lock:
                latest = self._latest
            if latest is not None or time.monotonic() >= deadline:
                break
            time.sleep(0.02)
        if latest is None:
            extra = f" Lỗi callback: {self._cb_error}." if self._cb_error else ""
            raise CaptureError(
                f"WGC chưa nhận frame nào sau {self._cfg.wgc_first_frame_timeout_s:.1f}s "
                f"(cửa sổ {state.value.lower()}; game có thể không render hoặc chặn capture).{extra}"
            )
        frame, ts = latest
        age = max(0.0, time.monotonic() - ts)
        note = ""
        if not info.is_minimized:
            geo = wm.capture_geometry(info.hwnd)
            if "client_size" in geo:
                frame, note = crop_to_client(
                    frame, geo["client_size"], geo.get("client_origin", (0, 0)),
                    geo.get("frame_bounds") or geo.get("window_rect"),
                )
        return BackendFrame(frame, age, note)

    def release(self) -> None:
        with self._lock:
            self._stop_locked()
            self._hwnd = 0

    def status(self) -> str:
        with self._lock:
            if self._control is None:
                return "WGC: chưa có phiên"
            dur = max(0.001, time.monotonic() - self._session_started)
            age = (time.monotonic() - self._latest[1]) if self._latest else -1.0
            closed = " | ĐÃ ĐÓNG" if self._closed else ""
            age_txt = "chưa có frame" if age < 0 else f"frame cuối {age:.1f}s trước"
            return f"WGC: {self._frames_total} frame, {self._frames_total / dur:.1f} fps, {age_txt}{closed}"


class PrintWindowBackend(CaptureBackend):
    name = "PrintWindow"

    def available(self) -> Tuple[bool, str]:
        return (True, "") if win32api.IS_WINDOWS else (False, "Chỉ hỗ trợ Windows")

    def grab(self, info: WindowInfo, state: CaptureState, wm: WindowManager) -> BackendFrame:
        if info.is_minimized or info.client_width <= 0 or info.client_height <= 0:
            raise CaptureError("Cửa sổ thu nhỏ (client 0x0): PrintWindow không có nội dung để vẽ.")
        try:
            bgra = win32api.print_window_bgra(info.hwnd, info.client_width, info.client_height)
        except win32api.Win32Error as exc:
            raise CaptureError(f"{exc} (mã {exc.code})") from exc
        except OSError as exc:
            raise CaptureError(str(exc)) from exc
        return BackendFrame(np.ascontiguousarray(bgra[:, :, :3]), 0.0, "")


class ScreenCopyBackend(CaptureBackend):
    """Copy pixel màn hình: chỉ đúng khi vùng client hiển thị và không bị che."""

    name = "Screen"

    def __init__(self) -> None:
        self._local = threading.local()

    def available(self) -> Tuple[bool, str]:
        try:
            import mss  # noqa: F401

            return True, ""
        except Exception as exc:  # noqa: BLE001
            return False, f"Không nạp được mss ({exc})"

    def grab(self, info: WindowInfo, state: CaptureState, wm: WindowManager) -> BackendFrame:
        if state == CaptureState.MINIMIZED:
            raise CaptureError("Cửa sổ thu nhỏ: không có pixel nào trên màn hình để copy.")
        if state == CaptureState.OCCLUDED:
            raise CaptureError(
                "Cửa sổ đang bị che: copy màn hình sẽ lấy pixel của cửa sổ khác, từ chối để tránh nhận diện sai."
            )
        if info.client_width <= 0 or info.client_height <= 0:
            raise CaptureError("Kích thước client không hợp lệ.")
        import mss

        sct = getattr(self._local, "sct", None)
        if sct is None:
            sct = mss.mss()
            self._local.sct = sct
        region = {"left": info.client_x, "top": info.client_y, "width": info.client_width, "height": info.client_height}
        shot = np.array(sct.grab(region), dtype=np.uint8)
        return BackendFrame(np.ascontiguousarray(shot[:, :, :3]), 0.0, "")

    def release(self) -> None:
        sct = getattr(self._local, "sct", None)
        if sct is not None:
            try:
                sct.close()
            except Exception:  # noqa: BLE001
                pass
            self._local.sct = None


# ---------------------------------------------------------------- điều phối
class ScreenCapture:
    """Điều phối backend theo trạng thái cửa sổ, kiểm tra ảnh trước khi trả về."""

    def __init__(
        self,
        wm: WindowManager,
        config: CaptureConfig,
        logger: Optional[logging.Logger] = None,
        backends: Optional[dict] = None,
    ) -> None:
        self.wm = wm
        self.config = config
        self._log = logger or logging.getLogger("FCOAutoEnhance")
        self._backends = backends or {
            "wgc": WgcBackend(config, self._log),
            "printwindow": PrintWindowBackend(),
            "screen": ScreenCopyBackend(),
        }
        self._lock = threading.RLock()
        self.last_result: Optional[CaptureResult] = None

    def backend(self, key: str) -> CaptureBackend:
        return self._backends[key]

    def order(self) -> List[str]:
        mode = (self.config.mode or "auto").lower()
        if mode in self._backends:
            return [mode]
        return ["wgc", "printwindow", "screen"]

    def classify_state(self, info: WindowInfo) -> CaptureState:
        if info.is_minimized:
            return CaptureState.MINIMIZED
        occ = self.wm.client_occlusion(info.hwnd)
        if occ.sampled == 0:
            return CaptureState.UNKNOWN
        return CaptureState.OCCLUDED if occ.is_occluded else CaptureState.NORMAL

    def capture(self, hwnd: int) -> CaptureResult:
        with self._lock:
            result = self._capture_locked(hwnd)
            self.last_result = result
            return result

    def capture_client(self, hwnd: int) -> Optional[np.ndarray]:
        res = self.capture(hwnd)
        return res.frame if res.ok else None

    def _capture_locked(self, hwnd: int) -> CaptureResult:
        info = self.wm.get_window_info(hwnd)
        if info is None:
            return CaptureResult(False, error="Cửa sổ game không còn tồn tại.")
        notes: List[str] = []
        state = self.classify_state(info)
        if state == CaptureState.MINIMIZED and self.config.minimized_policy == "restore_no_activate":
            if self.wm.restore_no_activate(hwnd):
                time.sleep(0.4)
                info = self.wm.get_window_info(hwnd) or info
                state = self.classify_state(info)
                notes.append("Đã khôi phục cửa sổ không giành focus (SW_SHOWNOACTIVATE).")
            else:
                notes.append("Không khôi phục được cửa sổ thu nhỏ.")
        if not info.is_minimized and (info.client_width <= 0 or info.client_height <= 0):
            return CaptureResult(False, state=state, error="Vùng client của cửa sổ có kích thước 0.")

        attempts: List[BackendAttempt] = []
        stale: Optional[Tuple[np.ndarray, str, float]] = None
        for key in self.order():
            be = self._backends[key]
            t0 = time.perf_counter()
            ok, why = be.available()
            if not ok:
                attempts.append(BackendAttempt(be.name, False, why))
                continue
            try:
                bf = be.grab(info, state, self.wm)
            except CaptureError as exc:
                attempts.append(BackendAttempt(be.name, False, str(exc), (time.perf_counter() - t0) * 1000))
                continue
            except Exception as exc:  # noqa: BLE001
                attempts.append(BackendAttempt(be.name, False, f"{type(exc).__name__}: {exc}", (time.perf_counter() - t0) * 1000))
                continue
            ms = (time.perf_counter() - t0) * 1000
            if is_frame_blank(bf.frame):
                attempts.append(BackendAttempt(be.name, False, "Ảnh đen/đồng màu (game có thể chặn capture hoặc không render).", ms, bf.age_s))
                continue
            if bf.age_s > float(self.config.wgc_stale_seconds):
                attempts.append(BackendAttempt(be.name, False, f"Frame cũ {bf.age_s:.1f}s (không có frame mới - cửa sổ không render?)", ms, bf.age_s))
                if stale is None:
                    stale = (bf.frame, be.name, bf.age_s)
                continue
            attempts.append(BackendAttempt(be.name, True, bf.note or "OK", ms, bf.age_s))
            h, w = bf.frame.shape[:2]
            return CaptureResult(
                True, bf.frame, be.name, state, "", w, h, bf.age_s,
                " ".join(notes + ([bf.note] if bf.note else [])), attempts,
            )

        errors = "; ".join(f"{a.backend}: {a.detail}" for a in attempts) or "Không có backend nào chạy được."
        frame = stale[0] if stale else None
        h, w = (frame.shape[:2] if frame is not None else (0, 0))
        return CaptureResult(
            False, frame, stale[1] if stale else "", state, errors, w, h, stale[2] if stale else 0.0,
            " ".join(notes), attempts,
        )

    def status_text(self) -> str:
        parts = [be.status() for be in self._backends.values() if be.status()]
        return " | ".join(parts)

    def release(self) -> None:
        for be in self._backends.values():
            try:
                be.release()
            except Exception as exc:  # noqa: BLE001
                self._log.debug("Giải phóng backend lỗi: %s", exc)
