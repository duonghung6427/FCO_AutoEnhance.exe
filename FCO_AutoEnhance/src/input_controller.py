"""Gửi input vào game bằng thông điệp cửa sổ (PostMessage) - KHÔNG di chuyển chuột thật, không cần foreground.

Phân biệt rõ 3 mức:
- ``delivered``: PostMessage trả về thành công (thông điệp đã vào hàng đợi của cửa sổ). KHÔNG chứng minh game phản ứng.
- ``confirmed``: so sánh ảnh trước/sau cho thấy giao diện game thay đổi sau thao tác.
- Thất bại: không gửi được (UIPI/Access Denied, cửa sổ thu nhỏ...) hoặc gửi được nhưng game không phản ứng.

Giới hạn kỹ thuật: game dùng Raw Input/DirectInput hoặc đọc GetCursorPos/GetAsyncKeyState có thể bỏ qua
thông điệp. Khi đó công cụ báo "không phản hồi" thay vì giả vờ thành công.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

import cv2
import numpy as np

from src import privilege, win32api
from src.config import InputConfig
from src.window_manager import WindowManager

FrameSource = Callable[[], Optional[np.ndarray]]


@dataclass
class InputResult:
    """Kết quả một thao tác click."""

    delivered: bool
    confirmed: Optional[bool] = None  # None = chưa/không kiểm chứng
    reason: str = ""
    client_point: Tuple[int, int] = (0, 0)
    change: float = 0.0
    noise: float = 0.0

    @property
    def ok(self) -> bool:
        return self.delivered and self.confirmed is True


def region_change(a: np.ndarray, b: np.ndarray, box: Optional[Tuple[int, int, int, int]] = None) -> float:
    """Mức thay đổi trung bình (0..1) giữa hai khung hình, tuỳ chọn trong một hộp."""
    if a is None or b is None or a.shape != b.shape:
        return 1.0
    if box is not None:
        x, y, w, h = box
        a, b = a[y : y + h, x : x + w], b[y : y + h, x : x + w]
        if a.size == 0:
            return 0.0
    ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
    gb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    return float(np.mean(cv2.absdiff(ga, gb))) / 255.0


class InputController:
    """Gửi click nền bằng PostMessage và kiểm chứng phản hồi của game."""

    def __init__(
        self,
        wm: WindowManager,
        config: InputConfig,
        logger: Optional[logging.Logger] = None,
        api=None,  # type: ignore[no-untyped-def]
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.wm = wm
        self.config = config
        self._log = logger or logging.getLogger("FCOAutoEnhance")
        self._api = api or win32api
        self._sleep = sleep
        self._emergency = threading.Event()

    # ---- dừng khẩn cấp ----
    def emergency_stop(self) -> None:
        self._emergency.set()
        self._log.critical("EMERGENCY STOP: chặn toàn bộ input.")

    def clear_emergency(self) -> None:
        self._emergency.clear()

    @property
    def is_stopped(self) -> bool:
        return self._emergency.is_set()

    # ---- kiểm tra quyền ----
    def check_privilege(self, pid: int) -> privilege.AdminCheck:
        return privilege.evaluate(privilege.query_self(), privilege.query_pid(pid))

    # ---- tọa độ ----
    def _client_scale(self, hwnd: int) -> float:
        """Hệ số quy đổi pixel vật lý -> tọa độ client mà game hiểu.

        Game DPI-unaware nhận tọa độ ảo (logic) trong thông điệp nên cần chia theo DPI. Game DPI-aware: 1.0.
        """
        dpi, awareness = self._api.window_dpi_info(hwnd)
        if awareness == win32api.DPI_AWARENESS_UNAWARE:
            # GetDpiForWindow luôn trả 96 cho cửa sổ unaware -> dùng DPI hệ thống
            sys_dpi = self._api.system_dpi() or dpi
            if sys_dpi and sys_dpi != 96:
                return 96.0 / float(sys_dpi)
        return 1.0

    def frame_to_client(self, hwnd: int, fx: float, fy: float, frame_size: Tuple[int, int]) -> Tuple[int, int]:
        cw, ch = self._api.get_client_size(hwnd)
        fw, fh = frame_size
        if fw <= 0 or fh <= 0 or cw <= 0 or ch <= 0:
            raise ValueError(f"Kích thước không hợp lệ: khung {fw}x{fh}, client {cw}x{ch}")
        cx = fx * cw / fw
        cy = fy * ch / fh
        scale = self._client_scale(hwnd)
        return int(round(cx * scale)), int(round(cy * scale))

    # ---- gửi click ----
    def post_click(self, hwnd: int, cx: int, cy: int, label: str = "") -> InputResult:
        """Gửi MOUSEMOVE + LBUTTONDOWN + LBUTTONUP tới cửa sổ (tọa độ client)."""
        if self.is_stopped:
            return InputResult(False, reason="Đã dừng khẩn cấp: không gửi input.")
        api = self._api
        try:
            if not api.is_window(hwnd):
                return InputResult(False, reason="Cửa sổ game không còn tồn tại.")
            if api.is_iconic(hwnd):
                return InputResult(False, reason="Cửa sổ đang thu nhỏ: không gửi input (game không xử lý chuột khi thu nhỏ).")
            target = api.child_from_client_point(hwnd, cx, cy)
            if target != hwnd:
                sx, sy = api.client_to_screen(hwnd, cx, cy)
                tx, ty = api.screen_to_client(target, sx, sy)
            else:
                tx, ty = cx, cy
        except OSError as exc:
            return InputResult(False, reason=f"Lỗi xác định cửa sổ đích: {exc}")

        lparam = api.make_lparam(tx, ty)
        steps = (
            (api.WM_MOUSEMOVE, 0, 0.03),
            (api.WM_LBUTTONDOWN, api.MK_LBUTTON, random.uniform(0.045, 0.085)),
            (api.WM_LBUTTONUP, 0, 0.0),
        )
        for msg, wparam, delay in steps:
            if self.is_stopped:
                return InputResult(False, reason="Đã dừng khẩn cấp giữa chừng.", client_point=(cx, cy))
            ok, err = api.post_message(target, msg, wparam, lparam)
            if not ok:
                hint = (
                    " Windows UIPI chặn thông điệp: game chạy quyền cao hơn tool - hãy chạy tool bằng Administrator."
                    if err == win32api.ERROR_ACCESS_DENIED
                    else ""
                )
                return InputResult(False, reason=f"PostMessage 0x{msg:04X} thất bại (mã lỗi {err}).{hint}", client_point=(cx, cy))
            if delay:
                self._sleep(delay)
        self._log.info("Đã gửi click nền tới HWND %s tại client (%d,%d) [%s].", target, tx, ty, label)
        return InputResult(True, client_point=(cx, cy))

    def jittered_center(self, box: Tuple[int, int, int, int]) -> Tuple[float, float]:
        x, y, w, h = box
        j = self.config.jitter_ratio
        return (
            x + w / 2.0 + random.uniform(-j, j) * w,
            y + h / 2.0 + random.uniform(-j, j) * h,
        )

    def click_and_confirm(
        self,
        hwnd: int,
        box: Tuple[int, int, int, int],
        frame_source: FrameSource,
        label: str = "",
        confirm_box: Optional[Tuple[int, int, int, int]] = None,
    ) -> InputResult:
        """Click vào ``box`` (pixel khung hình) rồi XÁC NHẬN game phản ứng bằng so sánh ảnh.

        Nhiễu nền (video/animation) được đo bằng hai khung trước khi click; chỉ coi là phản hồi khi thay đổi
        vượt rõ ngưỡng nhiễu. ``confirm_box``: vùng kiểm tra (mặc định toàn khung).
        """
        before1 = frame_source()
        if before1 is None:
            return InputResult(False, reason="Không lấy được khung hình trước khi click.")
        self._sleep(0.15)
        before2 = frame_source()
        noise = region_change(before1, before2, confirm_box) if before2 is not None else 0.0
        fh, fw = before1.shape[:2]
        fx, fy = self.jittered_center(box)
        try:
            cx, cy = self.frame_to_client(hwnd, fx, fy, (fw, fh))
        except (ValueError, OSError) as exc:
            return InputResult(False, reason=f"Không quy đổi được tọa độ: {exc}")
        res = self.post_click(hwnd, cx, cy, label)
        if not res.delivered:
            return res
        threshold = max(float(self.config.confirm_min_change), noise * 3.0)
        deadline = time.monotonic() + float(self.config.confirm_timeout_s)
        best = 0.0
        while time.monotonic() < deadline and not self.is_stopped:
            self._sleep(0.15)
            after = frame_source()
            if after is None:
                continue
            best = max(best, region_change(before1, after, confirm_box))
            if best >= threshold:
                res.confirmed, res.change, res.noise = True, best, noise
                return res
        res.confirmed, res.change, res.noise = False, best, noise
        res.reason = (
            f"Đã gửi PostMessage nhưng giao diện không đổi (thay đổi {best:.4f} < ngưỡng {threshold:.4f}). "
            "Game có thể không nhận thông điệp cửa sổ (Raw Input/DirectInput) hoặc click trượt nút."
        )
        return res

    def probe_hover(
        self,
        hwnd: int,
        box: Tuple[int, int, int, int],
        frame_source: FrameSource,
    ) -> Tuple[Optional[bool], str]:
        """Kiểm tra AN TOÀN (không click): rê chuột nền vào nút rồi ra ngoài, xem giao diện có đổi (hover) không.

        Trả về (có phản hồi?, mô tả). Không có hiệu ứng hover KHÔNG chứng minh game bỏ qua click, nhưng
        có hiệu ứng là bằng chứng game đọc WM_MOUSEMOVE từ thông điệp cửa sổ.
        """
        base = frame_source()
        if base is None:
            return None, "Không lấy được khung hình."
        self._sleep(0.15)
        base2 = frame_source()
        noise = region_change(base, base2, box) if base2 is not None else 0.0
        fh, fw = base.shape[:2]
        x, y, w, h = box
        try:
            cx, cy = self.frame_to_client(hwnd, x + w / 2.0, y + h / 2.0, (fw, fh))
            target = self._api.child_from_client_point(hwnd, cx, cy)
        except (ValueError, OSError) as exc:
            return None, f"Không quy đổi được tọa độ: {exc}"
        ok, err = self._api.post_message(target, self._api.WM_MOUSEMOVE, 0, self._api.make_lparam(cx, cy))
        if not ok:
            return None, f"PostMessage WM_MOUSEMOVE thất bại (mã lỗi {err})."
        best = 0.0
        for _ in range(6):
            self._sleep(0.12)
            cur = frame_source()
            if cur is not None:
                best = max(best, region_change(base, cur, box))
        self._api.post_message(target, self._api.WM_MOUSEMOVE, 0, self._api.make_lparam(1, 1))
        threshold = max(0.004, noise * 3.0)
        reacted = best >= threshold
        return reacted, (
            f"Thay đổi trong nút {best:.4f} (ngưỡng {threshold:.4f}, nhiễu nền {noise:.4f}) -> "
            + ("game PHẢN HỒI rê chuột nền." if reacted else "KHÔNG thấy phản hồi hover (chưa kết luận về click).")
        )
