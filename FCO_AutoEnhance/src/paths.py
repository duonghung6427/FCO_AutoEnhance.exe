"""Đường dẫn tài nguyên và thư mục ghi dữ liệu; hoạt động cả khi chạy Python lẫn khi đóng gói EXE.

- Tài nguyên chỉ đọc (assets, config mặc định, model OCR) nằm trong ``bundle_dir()``:
  * Python thường: thư mục gốc dự án.
  * PyInstaller (onedir): ``sys._MEIPASS`` (thư mục ``_internal``).
- Dữ liệu ghi (config người dùng, logs, ảnh debug) nằm trong ``data_dir()``:
  * Ưu tiên thư mục chứa EXE; nếu không ghi được (vd Program Files) thì dùng %LOCALAPPDATA%.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Optional

APP_NAME = "FCO_AutoEnhance"
_data_dir_cache: Optional[Path] = None


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """Thư mục chứa tài nguyên chỉ đọc."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def exe_dir() -> Path:
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_path(*parts: str) -> Path:
    return bundle_dir().joinpath(*parts)


def _is_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".w_", dir=str(path))
        os.close(fd)
        os.unlink(name)
        return True
    except OSError:
        return False


def data_dir() -> Path:
    """Thư mục ghi dữ liệu người dùng (config, logs, debug)."""
    global _data_dir_cache
    if _data_dir_cache is not None:
        return _data_dir_cache
    primary = exe_dir()
    if _is_writable(primary):
        _data_dir_cache = primary
    else:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        fallback = Path(base) / APP_NAME
        fallback.mkdir(parents=True, exist_ok=True)
        _data_dir_cache = fallback
    return _data_dir_cache


def reset_data_dir_cache() -> None:
    """Dùng cho test."""
    global _data_dir_cache
    _data_dir_cache = None


def logs_dir() -> Path:
    return data_dir() / "logs"


def config_dir() -> Path:
    return data_dir() / "config"


def debug_dir() -> Path:
    return data_dir() / "debug"


def default_config_path() -> Path:
    return resource_path("config", "default_config.json")


def user_config_path() -> Path:
    return config_dir() / "user_config.json"
