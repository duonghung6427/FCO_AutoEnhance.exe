"""Cấu hình ứng dụng FCO Auto Enhance.

Các ROI chuẩn hóa ``[x, y, w, h]`` được định nghĩa theo **khung tham chiếu 1024x525** (vùng client của
ảnh tham chiếu trong ``assets/references``). Khi chạy, vị trí thật được tính qua mốc neo giao diện
(xem ``src/layout.py``) nên không phụ thuộc kích thước cửa sổ.

ROI mặc định nằm trong code; file JSON chỉ chứa ``roi_overrides`` (ghi đè có chủ ý). ROI cũ trong
file cấu hình phiên bản cũ KHÔNG còn ghi đè ROI mặc định (đây từng là nguyên nhân click sai vị trí).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, List

SCHEMA_VERSION = 2
REF_WIDTH = 1024
REF_HEIGHT = 525


@dataclass
class NormalizedROI:
    """Vùng quan tâm (ROI) chuẩn hóa theo tỷ lệ [0.0 .. 1.0] của khung tham chiếu (hoặc của ảnh)."""

    x: float
    y: float
    w: float
    h: float

    def to_pixels(self, width: int, height: int) -> tuple[int, int, int, int]:
        """Chuyển tọa độ chuẩn hóa sang pixel (x, y, w, h) theo kích thước ảnh."""
        px = max(0, min(width - 1, int(round(self.x * width))))
        py = max(0, min(height - 1, int(round(self.y * height))))
        pw = max(1, min(width - px, int(round(self.w * width))))
        ph = max(1, min(height - py, int(round(self.h * height))))
        return px, py, pw, ph


@dataclass
class TargetCardConfig:
    player_name: str = ""
    current_grade: int = 1
    target_grade: int = 5
    min_ovr: int = 100
    max_ovr: int = 125


@dataclass
class MaterialConfig:
    min_ovr: int = 95
    max_ovr: int = 108
    slots_per_attempt: int = 5
    min_boost_bars: int = 5
    sort_by_ovr_asc: bool = True


@dataclass
class StopConditionConfig:
    max_attempts: int = 20
    max_consecutive_failures: int = 5
    stop_on_target_reached: bool = True
    stop_on_material_empty: bool = True
    delay_between_clicks_ms: int = 450
    animation_wait_ms: int = 4500
    max_idle_seconds: int = 120
    max_capture_failures: int = 15
    max_unknown_outcomes: int = 3


@dataclass
class CaptureConfig:
    """mode: auto | wgc | printwindow | screen. minimized_policy: report | restore_no_activate."""

    mode: str = "auto"
    wgc_stale_seconds: float = 3.0
    wgc_first_frame_timeout_s: float = 1.5
    wgc_min_update_interval_ms: int = 100
    minimized_policy: str = "report"
    preview_interval_ms: int = 250
    analysis_interval_ms: int = 1500


@dataclass
class InputConfig:
    confirm_timeout_s: float = 2.5
    confirm_min_change: float = 0.01
    max_unconfirmed: int = 2
    jitter_ratio: float = 0.10


def default_rois() -> Dict[str, List[float]]:
    """ROI chuẩn hóa theo khung tham chiếu 1024x525 (hiệu chuẩn trên 2 ảnh tham chiếu thật)."""
    return {
        "target_card_slot": [0.155, 0.15, 0.105, 0.23],
        "target_ovr_ocr": [0.166, 0.190, 0.039, 0.057],
        "target_grade_ocr": [0.410, 0.190, 0.039, 0.053],
        "material_count_ocr": [0.781, 0.171, 0.098, 0.086],
        "material_list": [0.47, 0.26, 0.39, 0.56],
        "enhance_button": [0.740, 0.884, 0.098, 0.042],
        "bulk_ovr_min": [0.718, 0.390, 0.044, 0.048],
        "bulk_ovr_max": [0.767, 0.390, 0.044, 0.048],
        "bulk_max_price": [0.75, 0.555, 0.09, 0.05],
        "bulk_quantity": [0.78, 0.645, 0.06, 0.05],
    }


def _filter_kwargs(cls: type, raw: Any) -> Dict[str, Any]:
    """Chỉ giữ các khóa hợp lệ của dataclass (bỏ qua khóa lạ hoặc đã loại bỏ ở phiên bản cũ)."""
    if not isinstance(raw, dict):
        return {}
    names = {f.name for f in fields(cls)}
    return {k: v for k, v in raw.items() if k in names}


@dataclass
class AppConfig:
    """Cấu hình tổng thể của FCO Auto Enhance."""

    schema_version: int = SCHEMA_VERSION
    process_name: str = "fczf.exe"
    window_title_keyword: str = "FC ONLINE"
    save_debug_frames: bool = False
    min_confidence: float = 0.60
    target: TargetCardConfig = field(default_factory=TargetCardConfig)
    material: MaterialConfig = field(default_factory=MaterialConfig)
    stop: StopConditionConfig = field(default_factory=StopConditionConfig)
    capture: CaptureConfig = field(default_factory=CaptureConfig)
    input: InputConfig = field(default_factory=InputConfig)
    roi_overrides: Dict[str, List[float]] = field(default_factory=dict)

    @property
    def rois(self) -> Dict[str, List[float]]:
        merged = default_rois()
        merged.update(self.roi_overrides)
        return merged

    def get_roi(self, key: str) -> NormalizedROI:
        vals = self.rois.get(key, [0.0, 0.0, 0.1, 0.1])
        return NormalizedROI(float(vals[0]), float(vals[1]), float(vals[2]), float(vals[3]))

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "AppConfig":
        top = _filter_kwargs(cls, raw)
        for key, sub in (
            ("target", TargetCardConfig),
            ("material", MaterialConfig),
            ("stop", StopConditionConfig),
            ("capture", CaptureConfig),
            ("input", InputConfig),
        ):
            top[key] = sub(**_filter_kwargs(sub, raw.get(key, {})))
        # ROI của phiên bản cấu hình cũ không còn đáng tin -> bỏ qua
        if int(raw.get("schema_version", 1)) < SCHEMA_VERSION:
            top["roi_overrides"] = {}
        else:
            top["roi_overrides"] = {
                str(k): [float(x) for x in v][:4]
                for k, v in (raw.get("roi_overrides") or {}).items()
                if isinstance(v, (list, tuple)) and len(v) == 4
            }
        top["schema_version"] = SCHEMA_VERSION
        return cls(**top)

    @classmethod
    def load(cls, path: Path, defaults_path: Path | None = None) -> "AppConfig":
        """Nạp cấu hình: mặc định (đi kèm bản build) rồi ghi đè bằng file người dùng nếu có."""
        base: Dict[str, Any] = {}
        if defaults_path is not None and defaults_path.exists():
            try:
                base = json.loads(defaults_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                base = {}
        if path.exists():
            try:
                user = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(user, dict):
                    user_version = int(user.get("schema_version", 1))
                    if user_version >= SCHEMA_VERSION:
                        base = _deep_merge(base, user)
                    else:
                        # Cấu hình cũ: chỉ lấy các giá trị người dùng chỉnh được, bỏ ROI/khóa cũ.
                        user.pop("rois", None)
                        base = _deep_merge(base, {k: v for k, v in user.items() if k != "schema_version"})
            except (OSError, ValueError):
                pass
        try:
            return cls.from_dict(base)
        except (TypeError, ValueError):
            return cls()

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")


def _deep_merge(a: Dict[str, Any], b: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out
