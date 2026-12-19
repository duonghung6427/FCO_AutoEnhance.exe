"""Lớp mỏng gọi Win32 API bằng ctypes với khai báo ``argtypes/restype`` đầy đủ (an toàn x64).

Lỗi gốc của phiên bản cũ: gọi ``ctypes.windll.*`` không khai báo kiểu nên HANDLE bị cắt về 32-bit
và ``INVALID_HANDLE_VALUE`` không bao giờ khớp. Mọi hàm ở đây khai báo kiểu rõ ràng.

Module import được trên Linux (để chạy test logic); gọi hàm Win32 trên hệ khác sẽ ném ``OSError``.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import List, Optional, Tuple

IS_WINDOWS = sys.platform == "win32"

# --- Hằng số ---
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION_CLASS = 20
TOKEN_INTEGRITY_LEVEL_CLASS = 25
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

GA_ROOT = 2
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
SW_SHOWNOACTIVATE = 4
SW_SHOWMINNOACTIVE = 7
SW_RESTORE = 9
SW_SHOWMINIMIZED = 2

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
MK_LBUTTON = 0x0001

PW_CLIENTONLY = 0x1
PW_RENDERFULLCONTENT = 0x2

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14

CWP_ALL = 0x0000
CWP_SKIPINVISIBLE = 0x0001
CWP_SKIPTRANSPARENT = 0x0004

ERROR_ACCESS_DENIED = 5
VK_F12 = 0x7B

DPI_AWARENESS_UNAWARE = 0
DPI_AWARENESS_SYSTEM_AWARE = 1
DPI_AWARENESS_PER_MONITOR_AWARE = 2


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.UINT),
        ("flags", wintypes.UINT),
        ("showCmd", wintypes.UINT),
        ("ptMinPosition", POINT),
        ("ptMaxPosition", POINT),
        ("rcNormalPosition", RECT),
    ]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),  # ULONG_PTR
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


class TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", wintypes.DWORD)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class Win32Error(OSError):
    """Lỗi Win32 kèm mã lỗi."""

    def __init__(self, message: str, code: int = 0) -> None:
        super().__init__(message)
        self.code = code


# --- Nạp DLL ---
user32 = kernel32 = advapi32 = gdi32 = dwmapi = None  # type: ignore[assignment]

if IS_WINDOWS:  # pragma: no cover - chỉ chạy trên Windows
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    try:
        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    except OSError:
        dwmapi = None

    LRESULT_T = ctypes.c_ssize_t
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _sig(fn, restype, argtypes):
        fn.restype = restype
        fn.argtypes = argtypes

    _sig(user32.EnumWindows, wintypes.BOOL, [WNDENUMPROC, wintypes.LPARAM])
    _sig(user32.IsWindow, wintypes.BOOL, [wintypes.HWND])
    _sig(user32.IsWindowVisible, wintypes.BOOL, [wintypes.HWND])
    _sig(user32.IsIconic, wintypes.BOOL, [wintypes.HWND])
    _sig(user32.GetWindowTextLengthW, ctypes.c_int, [wintypes.HWND])
    _sig(user32.GetWindowTextW, ctypes.c_int, [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int])
    _sig(user32.GetClassNameW, ctypes.c_int, [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int])
    _sig(user32.GetWindowThreadProcessId, wintypes.DWORD, [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)])
    _sig(user32.GetClientRect, wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(RECT)])
    _sig(user32.GetWindowRect, wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(RECT)])
    _sig(user32.ClientToScreen, wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(POINT)])
    _sig(user32.ScreenToClient, wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(POINT)])
    _sig(user32.GetAncestor, wintypes.HWND, [wintypes.HWND, wintypes.UINT])
    _sig(user32.GetWindow, wintypes.HWND, [wintypes.HWND, wintypes.UINT])
    _sig(user32.WindowFromPoint, wintypes.HWND, [POINT])
    _sig(user32.ChildWindowFromPointEx, wintypes.HWND, [wintypes.HWND, POINT, wintypes.UINT])
    _sig(user32.PostMessageW, wintypes.BOOL, [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM])
    _sig(user32.ShowWindow, wintypes.BOOL, [wintypes.HWND, ctypes.c_int])
    _sig(user32.GetForegroundWindow, wintypes.HWND, [])
    _sig(user32.GetWindowPlacement, wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT)])
    _sig(user32.GetWindowLongW, ctypes.c_long, [wintypes.HWND, ctypes.c_int])
    _sig(user32.GetDC, wintypes.HDC, [wintypes.HWND])
    _sig(user32.ReleaseDC, ctypes.c_int, [wintypes.HWND, wintypes.HDC])
    _sig(user32.PrintWindow, wintypes.BOOL, [wintypes.HWND, wintypes.HDC, wintypes.UINT])
    _sig(user32.GetAsyncKeyState, ctypes.c_short, [ctypes.c_int])
    _sig(user32.GetCursorPos, wintypes.BOOL, [ctypes.POINTER(POINT)])
    _sig(user32.GetSystemMetrics, ctypes.c_int, [ctypes.c_int])

    _sig(gdi32.CreateCompatibleDC, wintypes.HDC, [wintypes.HDC])
    _sig(gdi32.CreateCompatibleBitmap, wintypes.HBITMAP, [wintypes.HDC, ctypes.c_int, ctypes.c_int])
    _sig(gdi32.SelectObject, wintypes.HGDIOBJ, [wintypes.HDC, wintypes.HGDIOBJ])
    _sig(gdi32.DeleteObject, wintypes.BOOL, [wintypes.HGDIOBJ])
    _sig(gdi32.DeleteDC, wintypes.BOOL, [wintypes.HDC])
    _sig(
        gdi32.GetDIBits,
        ctypes.c_int,
        [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
         ctypes.POINTER(BITMAPINFO), wintypes.UINT],
    )

    _sig(kernel32.OpenProcess, wintypes.HANDLE, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD])
    _sig(kernel32.CloseHandle, wintypes.BOOL, [wintypes.HANDLE])
    _sig(kernel32.GetCurrentProcess, wintypes.HANDLE, [])
    _sig(kernel32.GetCurrentProcessId, wintypes.DWORD, [])
    _sig(
        kernel32.QueryFullProcessImageNameW,
        wintypes.BOOL,
        [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)],
    )
    _sig(kernel32.CreateToolhelp32Snapshot, wintypes.HANDLE, [wintypes.DWORD, wintypes.DWORD])
    _sig(kernel32.Process32FirstW, wintypes.BOOL, [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)])
    _sig(kernel32.Process32NextW, wintypes.BOOL, [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)])

    _sig(advapi32.OpenProcessToken, wintypes.BOOL, [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)])
    _sig(
        advapi32.GetTokenInformation,
        wintypes.BOOL,
        [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)],
    )
    _sig(advapi32.GetSidSubAuthorityCount, ctypes.POINTER(ctypes.c_ubyte), [ctypes.c_void_p])
    _sig(advapi32.GetSidSubAuthority, ctypes.POINTER(wintypes.DWORD), [ctypes.c_void_p, wintypes.DWORD])

    if dwmapi is not None:
        _sig(dwmapi.DwmGetWindowAttribute, ctypes.c_long, [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD])

    # Các hàm DPI chỉ có trên Win10+; nạp mềm.
    for _name, _res, _args in (
        ("GetDpiForWindow", wintypes.UINT, [wintypes.HWND]),
        ("GetWindowDpiAwarenessContext", ctypes.c_void_p, [wintypes.HWND]),
        ("GetAwarenessFromDpiAwarenessContext", ctypes.c_int, [ctypes.c_void_p]),
        ("SetProcessDpiAwarenessContext", wintypes.BOOL, [ctypes.c_void_p]),
        ("GetDpiForSystem", wintypes.UINT, []),
    ):
        _fn = getattr(user32, _name, None)
        if _fn is not None:
            _sig(_fn, _res, _args)


def _require_windows() -> None:
    if not IS_WINDOWS:
        raise OSError("Chức năng này chỉ hỗ trợ Windows.")


def last_error() -> int:
    return ctypes.get_last_error() if IS_WINDOWS else 0


# --- DPI ---
def enable_dpi_awareness() -> None:
    """Bật Per-Monitor V2 để tọa độ pixel chính xác (gọi trước khi tạo QApplication)."""
    if not IS_WINDOWS:
        return
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass


def window_dpi_info(hwnd: int) -> Tuple[Optional[int], Optional[int]]:
    """(dpi, awareness) của cửa sổ; awareness: 0=unaware,1=system,2=per-monitor. None nếu không lấy được."""
    if not IS_WINDOWS:
        return None, None
    dpi = awareness = None
    try:
        dpi = int(user32.GetDpiForWindow(hwnd)) or None
    except (AttributeError, OSError):
        pass
    try:
        ctx = user32.GetWindowDpiAwarenessContext(hwnd)
        awareness = int(user32.GetAwarenessFromDpiAwarenessContext(ctx))
    except (AttributeError, OSError):
        pass
    return dpi, awareness


def system_dpi() -> Optional[int]:
    """DPI hệ thống (96 = 100%). Cửa sổ DPI-unaware luôn báo 96 qua GetDpiForWindow nên phải dùng giá trị này."""
    if not IS_WINDOWS:
        return None
    try:
        return int(user32.GetDpiForSystem()) or None
    except (AttributeError, OSError):
        return None


# --- Cửa sổ ---
def is_window(hwnd: int) -> bool:
    _require_windows()
    return bool(user32.IsWindow(hwnd))


def is_visible(hwnd: int) -> bool:
    _require_windows()
    return bool(user32.IsWindowVisible(hwnd))


def is_iconic(hwnd: int) -> bool:
    _require_windows()
    return bool(user32.IsIconic(hwnd))


def get_window_text(hwnd: int) -> str:
    _require_windows()
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 2)
    user32.GetWindowTextW(hwnd, buf, n + 2)
    return buf.value


def get_class_name(hwnd: int) -> str:
    _require_windows()
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def get_window_pid(hwnd: int) -> int:
    _require_windows()
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def get_client_size(hwnd: int) -> Tuple[int, int]:
    _require_windows()
    rc = RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rc)):
        raise Win32Error("GetClientRect thất bại", last_error())
    return int(rc.right - rc.left), int(rc.bottom - rc.top)


def client_to_screen(hwnd: int, x: int = 0, y: int = 0) -> Tuple[int, int]:
    _require_windows()
    pt = POINT(x, y)
    if not user32.ClientToScreen(hwnd, ctypes.byref(pt)):
        raise Win32Error("ClientToScreen thất bại", last_error())
    return int(pt.x), int(pt.y)


def screen_to_client(hwnd: int, x: int, y: int) -> Tuple[int, int]:
    _require_windows()
    pt = POINT(x, y)
    if not user32.ScreenToClient(hwnd, ctypes.byref(pt)):
        raise Win32Error("ScreenToClient thất bại", last_error())
    return int(pt.x), int(pt.y)


def get_window_rect(hwnd: int) -> Tuple[int, int, int, int]:
    _require_windows()
    rc = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rc)):
        raise Win32Error("GetWindowRect thất bại", last_error())
    return int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)


def get_extended_frame_bounds(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    """Khung nhìn thấy của cửa sổ (bỏ viền bóng đổ) - phần WGC thực sự ghi lại. None nếu không có DWM."""
    _require_windows()
    if dwmapi is None:
        return None
    rc = RECT()
    hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rc), ctypes.sizeof(rc))
    if hr != 0:
        return None
    return int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)


def is_cloaked(hwnd: int) -> bool:
    _require_windows()
    if dwmapi is None:
        return False
    val = wintypes.DWORD(0)
    hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val))
    return hr == 0 and val.value != 0


def get_ex_style(hwnd: int) -> int:
    _require_windows()
    return int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE)) & 0xFFFFFFFF


def get_owner(hwnd: int) -> int:
    _require_windows()
    return int(user32.GetWindow(hwnd, GW_OWNER) or 0)


def get_root(hwnd: int) -> int:
    _require_windows()
    return int(user32.GetAncestor(hwnd, GA_ROOT) or 0)


def window_from_point(x: int, y: int) -> int:
    _require_windows()
    return int(user32.WindowFromPoint(POINT(x, y)) or 0)


def child_from_client_point(hwnd: int, cx: int, cy: int) -> int:
    """Cửa sổ con sâu nhất tại điểm client (tọa độ client của ``hwnd``); trả về chính hwnd nếu không có."""
    _require_windows()
    current = hwnd
    px, py = cx, cy
    for _ in range(8):
        child = int(user32.ChildWindowFromPointEx(current, POINT(px, py), CWP_SKIPINVISIBLE) or 0)
        if not child or child == current:
            break
        sx, sy = client_to_screen(current, px, py)
        px, py = screen_to_client(child, sx, sy)
        current = child
    return current


def get_foreground_window() -> int:
    _require_windows()
    return int(user32.GetForegroundWindow() or 0)


def get_window_placement(hwnd: int) -> Optional[Tuple[int, Tuple[int, int, int, int]]]:
    """(showCmd, (l,t,r,b) vị trí khi khôi phục) - dùng cho cửa sổ đang thu nhỏ."""
    _require_windows()
    wp = WINDOWPLACEMENT()
    wp.length = ctypes.sizeof(WINDOWPLACEMENT)
    if not user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
        return None
    r = wp.rcNormalPosition
    return int(wp.showCmd), (int(r.left), int(r.top), int(r.right), int(r.bottom))


def show_window(hwnd: int, cmd: int) -> bool:
    _require_windows()
    return bool(user32.ShowWindow(hwnd, cmd))


def enum_top_level_windows() -> List[int]:
    _require_windows()
    found: List[int] = []

    def _cb(hwnd, _lparam):  # type: ignore[no-untyped-def]
        found.append(int(hwnd))
        return True

    cb = WNDENUMPROC(_cb)
    user32.EnumWindows(cb, 0)
    return found


def post_message(hwnd: int, msg: int, wparam: int, lparam: int) -> Tuple[bool, int]:
    """PostMessageW; trả về (thành công, mã lỗi). Bị UIPI chặn sẽ cho (False, 5)."""
    _require_windows()
    ctypes.set_last_error(0)
    ok = bool(user32.PostMessageW(hwnd, msg, wparam, lparam))
    return ok, (0 if ok else last_error())


def make_lparam(x: int, y: int) -> int:
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def is_key_down(vk: int) -> bool:
    if not IS_WINDOWS:
        return False
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


# --- Tiến trình ---
def list_processes() -> List[Tuple[int, int, str]]:
    """[(pid, parent_pid, exe_name)] từ Toolhelp32 (kiểm tra handle đúng kiểu 64-bit)."""
    _require_windows()
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap is None or snap == INVALID_HANDLE_VALUE:
        raise Win32Error("CreateToolhelp32Snapshot thất bại", last_error())
    out: List[Tuple[int, int, str]] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            out.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID), str(entry.szExeFile)))
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    return out


def get_process_image_path(pid: int) -> Tuple[str, int]:
    """(đường dẫn đầy đủ, mã lỗi). Rỗng + mã lỗi nếu bị từ chối truy cập."""
    _require_windows()
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return "", last_error()
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value, 0
        return "", last_error()
    finally:
        kernel32.CloseHandle(h)


def current_pid() -> int:
    import os

    return os.getpid()


# --- Token / quyền ---
def query_token_privilege(process_handle) -> Tuple[Optional[bool], Optional[int], int]:  # type: ignore[no-untyped-def]
    """(elevated, integrity_rid, error_code). Giá trị None khi không truy vấn được."""
    _require_windows()
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(process_handle, TOKEN_QUERY, ctypes.byref(token)):
        return None, None, last_error()
    try:
        elevated: Optional[bool] = None
        integrity: Optional[int] = None
        err = 0

        elev = TOKEN_ELEVATION()
        ret = wintypes.DWORD(0)
        if advapi32.GetTokenInformation(token, TOKEN_ELEVATION_CLASS, ctypes.byref(elev), ctypes.sizeof(elev), ctypes.byref(ret)):
            elevated = bool(elev.TokenIsElevated)
        else:
            err = last_error()

        need = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL_CLASS, None, 0, ctypes.byref(need))
        if need.value:
            buf = ctypes.create_string_buffer(need.value)
            if advapi32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL_CLASS, buf, need.value, ctypes.byref(need)):
                # TOKEN_MANDATORY_LABEL: SID_AND_ATTRIBUTES { PSID Sid; DWORD Attributes }
                psid = ctypes.c_void_p.from_buffer(buf).value
                if psid:
                    count_ptr = advapi32.GetSidSubAuthorityCount(psid)
                    count = count_ptr[0]
                    if count:
                        integrity = int(advapi32.GetSidSubAuthority(psid, count - 1)[0])
        return elevated, integrity, err
    finally:
        kernel32.CloseHandle(token)


def query_process_privilege(pid: int) -> Tuple[Optional[bool], Optional[int], int]:
    _require_windows()
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None, None, last_error()
    try:
        return query_token_privilege(h)
    finally:
        kernel32.CloseHandle(h)


def query_self_privilege() -> Tuple[Optional[bool], Optional[int], int]:
    _require_windows()
    return query_token_privilege(kernel32.GetCurrentProcess())


# --- Chụp bằng PrintWindow (GDI) ---
def print_window_bgra(hwnd: int, width: int, height: int, flags: int = PW_CLIENTONLY | PW_RENDERFULLCONTENT):
    """Trả về ndarray (h, w, 4) BGRA qua PrintWindow. Ném Win32Error nếu thất bại."""
    import numpy as np

    _require_windows()
    hdc_win = user32.GetDC(hwnd)
    if not hdc_win:
        raise Win32Error("GetDC thất bại", last_error())
    mem_dc = bmp = old = None
    try:
        mem_dc = gdi32.CreateCompatibleDC(hdc_win)
        bmp = gdi32.CreateCompatibleBitmap(hdc_win, width, height)
        if not mem_dc or not bmp:
            raise Win32Error("Không tạo được DC/bitmap tương thích", last_error())
        old = gdi32.SelectObject(mem_dc, bmp)
        if not user32.PrintWindow(hwnd, mem_dc, flags):
            raise Win32Error("PrintWindow trả về 0 (cửa sổ không hỗ trợ/không trả nội dung)", last_error())
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB
        buf = (ctypes.c_ubyte * (width * height * 4))()
        got = gdi32.GetDIBits(mem_dc, bmp, 0, height, buf, ctypes.byref(bmi), 0)
        if got != height:
            raise Win32Error(f"GetDIBits lấy {got}/{height} dòng", last_error())
        return np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 4).copy()
    finally:
        if old:
            gdi32.SelectObject(mem_dc, old)
        if bmp:
            gdi32.DeleteObject(bmp)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hdc_win)
