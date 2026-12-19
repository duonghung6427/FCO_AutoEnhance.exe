"""Đối tượng giả (fake) dùng cho test logic không cần Windows/game thật."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import win32api as real  # noqa: E402


def ref_client(name: str) -> np.ndarray:
    """Vùng client 1024x525 từ ảnh tham chiếu thật."""
    path = ROOT / "assets" / "references" / name
    return cv2.imread(str(path))[18:543]


def scaled(img: np.ndarray, s: float) -> np.ndarray:
    return cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC if s > 1 else cv2.INTER_AREA)


class FakeWin32:
    """Giả lập module win32api: cửa sổ, tiến trình, hàng đợi message."""

    WS_EX_TOOLWINDOW = real.WS_EX_TOOLWINDOW
    ERROR_ACCESS_DENIED = real.ERROR_ACCESS_DENIED
    WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON = real.WM_MOUSEMOVE, real.WM_LBUTTONDOWN, real.WM_LBUTTONUP, real.MK_LBUTTON
    SW_SHOWNOACTIVATE = real.SW_SHOWNOACTIVATE
    DPI_AWARENESS_UNAWARE = real.DPI_AWARENESS_UNAWARE

    def __init__(self) -> None:
        self.procs: List[Tuple[int, int, str]] = []
        self.paths: Dict[int, Tuple[str, int]] = {}
        self.windows: Dict[int, dict] = {}
        self.order: List[int] = []  # z-order: phần tử đầu = trên cùng
        self.posted: List[Tuple[int, int, int, int]] = []
        self.post_result: Tuple[bool, int] = (True, 0)
        self.own_pid = 4242
        self.dpi = (96, real.DPI_AWARENESS_PER_MONITOR_AWARE)
        self.sys_dpi = 96
        self.restored: List[int] = []

    # --- tiến trình
    def current_pid(self): return self.own_pid
    def list_processes(self): return list(self.procs)
    def get_process_image_path(self, pid): return self.paths.get(pid, ("", 5))

    # --- cửa sổ
    def add_window(self, hwnd, pid, title="FC ONLINE", client=(1024, 576), origin=(100, 100), minimized=False,
                   visible=True, ex_style=0, cls="FCOWnd"):
        self.windows[hwnd] = dict(pid=pid, title=title, client=client, origin=origin, minimized=minimized,
                                  visible=visible, ex_style=ex_style, cls=cls)
        self.order.append(hwnd)

    def enum_top_level_windows(self): return list(self.order)
    def is_window(self, h): return h in self.windows
    def is_visible(self, h): return self.windows[h]["visible"]
    def is_iconic(self, h): return self.windows[h]["minimized"]
    def get_window_text(self, h): return self.windows[h]["title"]
    def get_class_name(self, h): return self.windows[h]["cls"]
    def get_window_pid(self, h): return self.windows[h]["pid"]
    def is_cloaked(self, h): return False
    def get_ex_style(self, h): return self.windows[h]["ex_style"]
    def get_client_size(self, h):
        if self.windows[h]["minimized"]:
            return 0, 0
        return self.windows[h]["client"]
    def client_to_screen(self, h, x=0, y=0):
        ox, oy = self.windows[h]["origin"]
        return ox + x, oy + y
    def screen_to_client(self, h, x, y):
        ox, oy = self.windows[h]["origin"]
        return x - ox, y - oy
    def get_window_placement(self, h):
        w, hh = self.windows[h]["client"]
        return 1, (0, 0, w, hh)
    def get_root(self, h): return h
    def window_from_point(self, x, y):
        for h in self.order:  # trên cùng trước
            w = self.windows[h]
            if w["minimized"] or not w["visible"]:
                continue
            ox, oy = w["origin"]; cw, ch = w["client"]
            if ox <= x < ox + cw and oy <= y < oy + ch:
                return h
        return 0
    def child_from_client_point(self, h, cx, cy): return h
    def get_foreground_window(self): return self.order[0] if self.order else 0
    def show_window(self, h, cmd):
        self.windows[h]["minimized"] = False
        self.restored.append(h)
        return True
    def get_extended_frame_bounds(self, h): return None
    def get_window_rect(self, h):
        ox, oy = self.windows[h]["origin"]; cw, ch = self.windows[h]["client"]
        return ox, oy, ox + cw, oy + ch
    def window_dpi_info(self, h): return self.dpi
    def system_dpi(self): return self.sys_dpi

    # --- input
    def post_message(self, h, msg, wparam, lparam):
        self.posted.append((h, msg, wparam, lparam))
        return self.post_result
    make_lparam = staticmethod(real.make_lparam)
