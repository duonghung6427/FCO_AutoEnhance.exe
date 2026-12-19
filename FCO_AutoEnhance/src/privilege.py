"""Kiểm tra quyền Administrator / Integrity Level của tool và game (xử lý lỗi, không đoán).

Nguyên tắc: chỉ kết luận "thiếu quyền" khi đã XÁC MINH được cả hai phía. Nếu không truy vấn được quyền
của game (Access Denied...), báo rõ "không xác minh được" kèm mã lỗi - không báo thiếu quyền.
UIPI so sánh Integrity Level, nên ngoài TokenElevation ta đọc cả Integrity Level.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from src import win32api

INTEGRITY_NAMES = {
    0x0000: "Untrusted",
    0x1000: "Low",
    0x2000: "Medium",
    0x2100: "Medium+",
    0x3000: "High",
    0x4000: "System",
    0x5000: "Protected",
}


def integrity_name(rid: Optional[int]) -> str:
    if rid is None:
        return "?"
    best = max((k for k in INTEGRITY_NAMES if k <= rid), default=0)
    return INTEGRITY_NAMES[best]


@dataclass(frozen=True)
class PrivilegeInfo:
    """Kết quả truy vấn quyền của một tiến trình."""

    pid: int
    queried: bool  # đã truy vấn thành công ít nhất elevation hoặc integrity
    elevated: Optional[bool] = None
    integrity: Optional[int] = None
    error_code: int = 0
    error: str = ""

    @property
    def level_text(self) -> str:
        if not self.queried:
            return f"không xác minh được ({self.error or 'lỗi không rõ'})"
        elev = {True: "Administrator", False: "Người dùng thường", None: "?"}[self.elevated]
        return f"{elev} (Integrity: {integrity_name(self.integrity)})"


def _describe_error(code: int) -> str:
    if code == win32api.ERROR_ACCESS_DENIED:
        return "Access Denied, mã 5"
    return f"mã lỗi {code}" if code else ""


def query_pid(pid: int) -> PrivilegeInfo:
    """Truy vấn quyền của PID bất kỳ."""
    if pid <= 0:
        return PrivilegeInfo(pid=pid, queried=False, error="PID không hợp lệ")
    try:
        elevated, integrity, err = win32api.query_process_privilege(pid)
    except OSError as exc:
        return PrivilegeInfo(pid=pid, queried=False, error=str(exc))
    if elevated is None and integrity is None:
        return PrivilegeInfo(pid=pid, queried=False, error_code=err, error=_describe_error(err))
    return PrivilegeInfo(pid=pid, queried=True, elevated=elevated, integrity=integrity, error_code=err)


def query_self() -> PrivilegeInfo:
    """Quyền của chính tiến trình tool (đúng với cả `python main.py` lẫn bản EXE)."""
    pid = win32api.current_pid()
    try:
        elevated, integrity, err = win32api.query_self_privilege()
    except OSError as exc:
        return PrivilegeInfo(pid=pid, queried=False, error=str(exc))
    if elevated is None and integrity is None:
        return PrivilegeInfo(pid=pid, queried=False, error_code=err, error=_describe_error(err))
    return PrivilegeInfo(pid=pid, queried=True, elevated=elevated, integrity=integrity, error_code=err)


@dataclass(frozen=True)
class AdminCheck:
    """Đánh giá tương thích quyền giữa tool và game."""

    tool: PrivilegeInfo
    game: Optional[PrivilegeInfo]
    verified: bool  # đã xác minh được cả hai phía
    blocked: bool  # chỉ True khi XÁC MINH tool có quyền thấp hơn game
    message: str

    @property
    def tool_pid(self) -> int:
        return self.tool.pid

    @property
    def game_pid(self) -> int:
        return self.game.pid if self.game else 0


def evaluate(tool: PrivilegeInfo, game: Optional[PrivilegeInfo]) -> AdminCheck:
    """Quyết định có chặn thao tác hay không dựa trên dữ liệu đã xác minh."""
    if game is None:
        return AdminCheck(tool, None, False, False, "Chưa có tiến trình game để so sánh quyền.")

    if not tool.queried:
        return AdminCheck(
            tool, game, False, False,
            f"Không xác minh được quyền của tool (PID {tool.pid}): {tool.error}. Không kết luận thiếu quyền.",
        )

    if not game.queried:
        base = (
            f"Không xác minh được quyền của game (PID {game.pid}): {game.error}. "
            f"Tool: {tool.level_text}."
        )
        if tool.elevated:
            return AdminCheck(tool, game, False, False, base + " Tool đã chạy Administrator nên không cần thêm quyền.")
        return AdminCheck(
            tool, game, False, False,
            base + " Nếu thao tác bị từ chối (Access Denied) hãy chạy tool bằng quyền Administrator.",
        )

    # Cả hai đã xác minh.
    if tool.integrity is not None and game.integrity is not None:
        lower = tool.integrity < game.integrity
    else:
        lower = bool(game.elevated) and not bool(tool.elevated)

    if lower:
        return AdminCheck(
            tool, game, True, True,
            f"Tool (PID {tool.pid}): {tool.level_text} thấp hơn Game (PID {game.pid}): {game.level_text}. "
            "Windows UIPI sẽ chặn thông điệp gửi vào game. Hãy chạy tool bằng quyền Administrator.",
        )
    return AdminCheck(
        tool, game, True, False,
        f"Tương thích: Tool (PID {tool.pid}): {tool.level_text} | Game (PID {game.pid}): {game.level_text}.",
    )
