"""Quản lý tiến trình và cửa sổ Windows cho FC Online (fczf.exe).

Sửa so với bản cũ:
- Dùng ``src.win32api`` (ctypes có argtypes/restype) thay cho ctypes thô -> Toolhelp32/OpenProcess đúng 64-bit.
- Giữ cả cửa sổ đang thu nhỏ (trước đây bị loại vì client 0x0 nên báo "không thấy cửa sổ game").
- Không còn dò theo tiêu đề trên mọi tiến trình (dễ nhận nhầm trình duyệt/cửa sổ khác).
- Báo rõ đường dẫn tiến trình, PID chính/phụ, lý do khi không truy cập được.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from src import win32api as _default_api
from src.win32api import enable_dpi_awareness  # noqa: F401  (giữ tên cũ cho main.py)


@dataclass(frozen=True)
class ProcessInfo:
    """Thông tin tiến trình Windows."""

    pid: int
    name: str
    parent_pid: int = 0
    path: str = ""
    path_error: int = 0


@dataclass(frozen=True)
class WindowInfo:
    """Thông tin cửa sổ Windows kèm tên tiến trình."""

    hwnd: int
    title: str
    class_name: str
    pid: int
    process_name: str
    client_x: int
    client_y: int
    client_width: int
    client_height: int
    is_minimized: bool = False
    visible: bool = True
    normal_width: int = 0
    normal_height: int = 0

    @property
    def display_label(self) -> str:
        proc = self.process_name or "unknown.exe"
        state = " [THU NHỎ]" if self.is_minimized else ""
        return (
            f"{proc} | PID:{self.pid} | {self.title or '(không tiêu đề)'} "
            f"[{self.client_width}x{self.client_height}]{state} (HWND:{self.hwnd})"
        )


@dataclass
class GameDetectionResult:
    """Kết quả dò tìm tiến trình & cửa sổ game (tách biệt 2 bước)."""

    process_name: str
    pids: List[int] = field(default_factory=list)
    processes: List[ProcessInfo] = field(default_factory=list)
    windows: List[WindowInfo] = field(default_factory=list)
    selected_window: Optional[WindowInfo] = None
    auxiliary_pids: List[int] = field(default_factory=list)
    message: str = ""

    @property
    def main_pid(self) -> int:
        return self.selected_window.pid if self.selected_window else 0


@dataclass(frozen=True)
class OcclusionInfo:
    """Mức độ vùng client bị cửa sổ khác che (lấy mẫu điểm bằng WindowFromPoint)."""

    sampled: int
    covered: int
    covering_hwnds: Tuple[int, ...] = ()

    @property
    def fraction(self) -> float:
        return self.covered / self.sampled if self.sampled else 0.0

    @property
    def is_occluded(self) -> bool:
        return self.covered > 0


# Hàm tương thích cũ (UI/tests cũ import trực tiếp)
def is_current_process_elevated() -> bool:
    from src import privilege

    info = privilege.query_self()
    return bool(info.elevated)


def get_process_elevation(pid: int) -> Optional[bool]:
    from src import privilege

    info = privilege.query_pid(pid)
    return info.elevated if info.queried else None


def get_process_name(pid: int) -> str:
    try:
        path, _err = _default_api.get_process_image_path(pid)
    except OSError:
        return ""
    return Path(path).name if path else ""


class WindowManager:
    """Liệt kê, tìm kiếm tiến trình game (fczf.exe) và theo dõi vùng Client."""

    def __init__(self, api=None) -> None:  # type: ignore[no-untyped-def]
        self._api = api or _default_api

    # ---- Tiến trình ----
    def find_processes_by_name(self, exe_name: str = "fczf.exe") -> List[ProcessInfo]:
        """Quét snapshot tiến trình khớp CHÍNH XÁC tên file thực thi (không tính tiến trình của tool)."""
        target = exe_name.strip().lower()
        own = self._api.current_pid()
        found: List[ProcessInfo] = []
        try:
            procs = self._api.list_processes()
        except OSError:
            return found
        for pid, ppid, name in procs:
            if name.strip().lower() != target or pid == own:
                continue
            path, err = "", 0
            try:
                path, err = self._api.get_process_image_path(pid)
            except OSError:
                pass
            found.append(ProcessInfo(pid=pid, name=name.strip(), parent_pid=ppid, path=path, path_error=err))
        return found

    # ---- Cửa sổ ----
    def _normal_size(self, hwnd: int) -> Tuple[int, int]:
        pl = self._api.get_window_placement(hwnd)
        if not pl:
            return 0, 0
        l, t, r, b = pl[1]
        return max(0, r - l), max(0, b - t)

    def get_window_info(self, hwnd: int, process_name: Optional[str] = None) -> Optional[WindowInfo]:
        """Lấy thông tin cập nhật theo thời gian thực của một HWND."""
        api = self._api
        try:
            if not hwnd or not api.is_window(hwnd):
                return None
            title = api.get_window_text(hwnd)
            class_name = api.get_class_name(hwnd)
            pid = api.get_window_pid(hwnd)
            proc = process_name if process_name is not None else get_process_name(pid)
            visible = api.is_visible(hwnd)
            minimized = api.is_iconic(hwnd)
            nw, nh = self._normal_size(hwnd)
            if minimized:
                return WindowInfo(
                    hwnd=hwnd, title=title, class_name=class_name, pid=pid, process_name=proc,
                    client_x=0, client_y=0, client_width=0, client_height=0,
                    is_minimized=True, visible=visible, normal_width=nw, normal_height=nh,
                )
            width, height = api.get_client_size(hwnd)
            sx, sy = api.client_to_screen(hwnd, 0, 0)
            return WindowInfo(
                hwnd=hwnd, title=title, class_name=class_name, pid=pid, process_name=proc,
                client_x=sx, client_y=sy, client_width=width, client_height=height,
                is_minimized=False, visible=visible, normal_width=nw or width, normal_height=nh or height,
            )
        except OSError:
            return None

    def list_windows(
        self,
        keyword: str = "",
        process_filter: str = "",
        pid_filter: Optional[set] = None,
        min_width: int = 200,
        min_height: int = 150,
        include_minimized: bool = True,
    ) -> List[WindowInfo]:
        """Liệt kê cửa sổ cấp cao đang hiển thị (kể cả thu nhỏ) kèm tên tiến trình, PID, tiêu đề, ClientRect."""
        api = self._api
        kw = keyword.strip().lower()
        pf = process_filter.strip().lower()
        name_cache: dict[int, str] = {}
        results: List[WindowInfo] = []
        try:
            hwnds = api.enum_top_level_windows()
        except OSError:
            return results
        for hwnd in hwnds:
            try:
                if not api.is_visible(hwnd):
                    continue
                title = api.get_window_text(hwnd)
                if kw and kw not in title.lower():
                    continue
                pid = api.get_window_pid(hwnd)
                if pid_filter is not None and pid not in pid_filter:
                    continue
                if api.is_cloaked(hwnd):
                    continue
                if api.get_ex_style(hwnd) & api.WS_EX_TOOLWINDOW:
                    continue
                if pid not in name_cache:
                    name_cache[pid] = get_process_name(pid)
                proc = name_cache[pid]
                if pf and pf != proc.lower():
                    continue
                info = self.get_window_info(hwnd, process_name=proc)
            except OSError:
                continue
            if not info:
                continue
            if info.is_minimized:
                if include_minimized and info.normal_width >= min_width and info.normal_height >= min_height:
                    results.append(info)
            elif info.client_width >= min_width and info.client_height >= min_height:
                results.append(info)
        results.sort(key=lambda w: (w.process_name.lower(), w.title.lower()))
        return results

    def detect_game(
        self,
        process_name: str = "fczf.exe",
        title_keyword: str = "FC ONLINE",
        exclude_hwnd: Optional[int] = None,
    ) -> GameDetectionResult:
        """Bước 1: tìm tiến trình ``process_name``. Bước 2: chọn cửa sổ hợp lệ thuộc CHÍNH các PID đó.

        Không bao giờ chọn cửa sổ của tiến trình khác chỉ vì trùng tiêu đề.
        """
        procs = self.find_processes_by_name(process_name)
        pids = [p.pid for p in procs]
        if not pids:
            return GameDetectionResult(
                process_name=process_name,
                message=f"Không tìm thấy tiến trình {process_name} đang chạy. Hãy mở FC Online.",
            )

        pid_set = set(pids)
        wins = [
            w
            for w in self.list_windows(pid_filter=pid_set, min_width=320, min_height=240)
            if w.hwnd != exclude_hwnd
        ]
        path_note = ""
        denied = [p.pid for p in procs if not p.path and p.path_error]
        if denied:
            path_note = f" (không đọc được đường dẫn PID {denied}, mã lỗi {procs[0].path_error})"

        if not wins:
            return GameDetectionResult(
                process_name=process_name,
                pids=pids,
                processes=procs,
                auxiliary_pids=list(pids),
                message=(
                    f"Đã thấy {process_name} (PID: {pids}){path_note} nhưng chưa có cửa sổ hợp lệ "
                    "(game có thể đang khởi động hoặc cửa sổ chưa hiển thị)."
                ),
            )

        kw = title_keyword.strip().lower()
        scored = sorted(
            wins,
            key=lambda w: (
                1 if (kw and kw in w.title.lower()) else 0,
                0 if w.is_minimized else 1,
                (w.client_width * w.client_height) or (w.normal_width * w.normal_height),
            ),
            reverse=True,
        )
        best = scored[0]
        aux = [pid for pid in pids if pid != best.pid]
        best_proc = next((p for p in procs if p.pid == best.pid), None)
        path = f" | {best_proc.path}" if best_proc and best_proc.path else ""
        state = " (đang THU NHỎ)" if best.is_minimized else ""
        return GameDetectionResult(
            process_name=process_name,
            pids=pids,
            processes=procs,
            windows=scored,
            selected_window=best,
            auxiliary_pids=aux,
            message=(
                f"Tìm thấy {process_name} PID {best.pid}{path}{path_note} -> cửa sổ [{best.title}] "
                f"{best.client_width}x{best.client_height}{state}."
                + (f" Tiến trình phụ: {aux}." if aux else "")
            ),
        )

    # ---- Trạng thái ----
    def is_minimized(self, hwnd: int) -> bool:
        try:
            return bool(self._api.is_window(hwnd) and self._api.is_iconic(hwnd))
        except OSError:
            return False

    def is_foreground(self, hwnd: int) -> bool:
        try:
            return self._api.get_foreground_window() == hwnd
        except OSError:
            return False

    def restore_no_activate(self, hwnd: int) -> bool:
        """Khôi phục cửa sổ đang thu nhỏ mà KHÔNG giành foreground (SW_SHOWNOACTIVATE)."""
        try:
            if not self._api.is_window(hwnd):
                return False
            if self._api.is_iconic(hwnd):
                self._api.show_window(hwnd, self._api.SW_SHOWNOACTIVATE)
            return not self._api.is_iconic(hwnd)
        except OSError:
            return False

    def client_occlusion(self, hwnd: int, grid: int = 3) -> OcclusionInfo:
        """Lấy mẫu lưới ``grid x grid`` điểm trong vùng client; điểm nào thuộc cửa sổ gốc khác = bị che."""
        api = self._api
        try:
            w, h = api.get_client_size(hwnd)
            if w <= 0 or h <= 0:
                return OcclusionInfo(0, 0)
            my_root = api.get_root(hwnd) or hwnd
            covered, sampled = 0, 0
            covering: list[int] = []
            for iy in range(grid):
                for ix in range(grid):
                    cx = int((ix + 0.5) * w / grid)
                    cy = int((iy + 0.5) * h / grid)
                    sx, sy = api.client_to_screen(hwnd, cx, cy)
                    top = api.window_from_point(sx, sy)
                    sampled += 1
                    root = (api.get_root(top) or top) if top else 0
                    if root != my_root:
                        covered += 1
                        if root and root not in covering:
                            covering.append(root)
            return OcclusionInfo(sampled, covered, tuple(covering))
        except OSError:
            return OcclusionInfo(0, 0)

    def capture_geometry(self, hwnd: int) -> dict:
        """Dữ liệu hình học để cắt khung WGC (cả cửa sổ) về vùng client."""
        api = self._api
        geo: dict = {}
        try:
            geo["client_size"] = api.get_client_size(hwnd)
            geo["client_origin"] = api.client_to_screen(hwnd, 0, 0)
            geo["window_rect"] = api.get_window_rect(hwnd)
            geo["frame_bounds"] = api.get_extended_frame_bounds(hwnd)
        except OSError:
            pass
        return geo
