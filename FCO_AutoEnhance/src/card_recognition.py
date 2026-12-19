"""Nhận diện giao diện Nâng cấp / Mua hàng loạt của FC Online bằng Computer Vision + OCR.

Quy trình (mọi số liệu tin cậy đều ĐO từ ảnh, không dùng hằng số giả):
1. Dò mốc neo (dải 3 tab) đa tỉ lệ -> điểm tương quan thật, tỉ lệ và vị trí -> ``Layout``.
2. Đo gạch chân dưới từng tab để biết tab nào đang chọn.
3. OCR các ROI (cấp thẻ, OVR, bộ đếm phôi...) -> độ tin cậy lấy từ chính OCR.
4. Tổng hợp độ tin cậy; không có mốc neo thì ``is_confident=False`` và hệ thống không được thao tác.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from src.config import AppConfig
from src.layout import Layout
from src.ocr_engine import OcrEngine, normalize_text
from src.paths import resource_path
from src.vision import AnchorLocator, DetectedRegion

# Hình học tab trong khung tham chiếu 1024x525 (đo từ ảnh tham chiếu thật)
TAB_UNDERLINE_ROWS = (83, 4)  # (y, h)
TAB_RANGES = {"owned": (499, 86), "buy": (585, 86), "bulk": (672, 86)}  # (x, w)
UNDERLINE_BRIGHTNESS = 110
UNDERLINE_ACTIVE_FRACTION = 0.60
UNDERLINE_INACTIVE_FRACTION = 0.30
TAB_STRIP_REF = (490, 62, 280, 24)  # vùng OCR dải tab (x, y, w, h)
BUTTON_ACTIVE_SATURATION = 100.0  # S trung bình (0..255): nút màu vs nút xám. CHƯA hiệu chuẩn cho nút "Tiếp theo" đang bật.
ANCHOR_MIN_SCORE = 0.75
ANCHOR_FULL_SCORE = 0.90


class ScreenMode(str, Enum):
    """Loại giao diện đang hiển thị."""

    NO_FRAME = "Không có khung hình"
    UNKNOWN = "Không nhận diện được giao diện"
    ENHANCE_SCREEN = "Giao diện Nâng cấp (Cầu thủ đang sở hữu)"
    BUY_TAB_SCREEN = "Tab Mua cầu thủ (không hỗ trợ)"
    BULK_BUY_SCREEN = "Giao diện Mua hàng loạt"


class EnhanceScreenState(str, Enum):
    """Trạng thái chi tiết của luồng nâng cấp."""

    UNKNOWN = "Không xác định"
    NO_FRAME = "Không có khung hình"
    IDLE_SELECT_TARGET = "Chờ chọn thẻ mục tiêu"
    NEED_MATERIAL = "Chưa đủ phôi / nút chưa sáng"
    READY_TO_ENHANCE = "Sẵn sàng nâng cấp"
    BULK_BUY_READY = "Đang ở màn hình Mua hàng loạt"
    OTHER_TAB = "Đang ở tab khác"


@dataclass
class RecognitionSnapshot:
    """Kết quả nhận diện một khung hình."""

    screen_mode: ScreenMode = ScreenMode.NO_FRAME
    state: EnhanceScreenState = EnhanceScreenState.NO_FRAME
    detections: List[DetectedRegion] = field(default_factory=list)
    overall_confidence: float = 0.0
    is_confident: bool = False
    frame_size: Tuple[int, int] = (0, 0)
    anchored: bool = False
    anchor_score: float = 0.0
    layout_scale: float = 0.0
    tab_scores: Dict[str, float] = field(default_factory=dict)
    evidence: Dict[str, float] = field(default_factory=dict)
    target_ovr: Optional[int] = None
    target_grade: Optional[int] = None
    material_count: Optional[int] = None
    material_max: Optional[int] = None
    button_saturation: Optional[float] = None
    button_active: Optional[bool] = None
    enhance_button_box: Optional[Tuple[int, int, int, int]] = None
    bulk_min_ovr: Optional[int] = None
    bulk_max_ovr: Optional[int] = None
    change_vs_prev: float = 1.0
    note: str = ""

    @property
    def status_text(self) -> str:
        ok = "THÀNH CÔNG" if self.is_confident else "THẤT BẠI"
        return f"Nhận diện {ok} | {self.screen_mode.value} | tin cậy {self.overall_confidence:.0%}"


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def load_anchor_templates() -> Tuple[List[Tuple[str, np.ndarray]], Tuple[int, int]]:
    """Nạp template mốc neo từ assets/templates (đóng gói cùng bản build)."""
    meta_path = resource_path("assets", "templates", "anchors.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    tpls: List[Tuple[str, np.ndarray]] = []
    for name in meta["templates"]:
        img = cv2.imread(str(resource_path("assets", "templates", f"{name}.png")), cv2.IMREAD_GRAYSCALE)
        if img is not None:
            tpls.append((name, img))
    return tpls, (int(meta["ref_x"]), int(meta["ref_y"]))


class CardRecognition:
    """Nhận diện giao diện theo mốc neo + OCR; thread-safe."""

    def __init__(
        self,
        config: AppConfig,
        ocr: Optional[OcrEngine] = None,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.config = config
        self.ocr = ocr or OcrEngine(logger)
        self._logger = logger or logging.getLogger("FCOAutoEnhance")
        self._lock = threading.Lock()
        self._prev_small: Optional[np.ndarray] = None
        self._ocr_cache: Dict[str, Tuple[np.ndarray, object]] = {}
        templates, self._ref_xy = load_anchor_templates()
        self._locator = AnchorLocator(templates)
        if not self._locator.available:
            self._logger.error("Không nạp được template mốc neo (assets/templates).")

    # ---- Đo đặc trưng ----
    @staticmethod
    def _underline_fraction(gray: np.ndarray, layout: Layout, x: int, w: int) -> Tuple[float, Tuple[int, int, int, int]]:
        bx, by, bw, bh = layout.ref_box(x, TAB_UNDERLINE_ROWS[0], w, TAB_UNDERLINE_ROWS[1])
        band = gray[by : by + max(1, bh), bx : bx + bw]
        if band.size == 0:
            return 0.0, (bx, by, bw, bh)
        col_max = band.max(axis=0)
        return float(np.count_nonzero(col_max > UNDERLINE_BRIGHTNESS)) / float(col_max.size), (bx, by, bw, bh)

    def _change_vs_prev(self, frame: np.ndarray) -> float:
        small = cv2.cvtColor(cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        prev, self._prev_small = self._prev_small, small
        if prev is None:
            return 1.0
        return float(np.mean(cv2.absdiff(prev, small))) / 255.0

    def reset(self) -> None:
        with self._lock:
            self._prev_small = None
            self._ocr_cache.clear()

    def _cached(self, key: str, crop: np.ndarray, fn):  # type: ignore[no-untyped-def]
        """Dùng lại kết quả OCR nếu nội dung ROI gần như không đổi (OCR là bước tốn kém nhất)."""
        if crop.size == 0:
            return fn(crop)
        small = cv2.cvtColor(cv2.resize(crop, (48, 24), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        hit = self._ocr_cache.get(key)
        if hit is not None and float(np.mean(cv2.absdiff(hit[0], small))) < 1.5:
            return hit[1]
        result = fn(crop)
        self._ocr_cache[key] = (small, result)
        return result

    def _roi_crop(self, frame: np.ndarray, layout: Layout, key: str) -> Tuple[np.ndarray, Tuple[int, int, int, int]]:
        box = layout.roi_box(self.config.get_roi(key))
        x, y, w, h = box
        return frame[y : y + h, x : x + w], box

    # ---- Phân tích ----
    def analyze(self, frame: Optional[np.ndarray], read_ocr: bool = True) -> RecognitionSnapshot:
        with self._lock:
            return self._analyze_locked(frame, read_ocr)

    def _analyze_locked(self, frame: Optional[np.ndarray], read_ocr: bool) -> RecognitionSnapshot:
        if frame is None or frame.size == 0:
            return RecognitionSnapshot(note="Không có khung hình để phân tích.")
        fh, fw = frame.shape[:2]
        snap = RecognitionSnapshot(frame_size=(fw, fh))
        snap.change_vs_prev = self._change_vs_prev(frame)

        # 1) Mốc neo
        anchor = self._locator.locate(frame)
        snap.anchor_score = anchor.score
        c_anchor = _clamp01((anchor.score - 0.45) / (ANCHOR_FULL_SCORE - 0.45))
        snap.evidence["anchor"] = round(c_anchor, 3)
        if not anchor.found or anchor.score < ANCHOR_MIN_SCORE:
            snap.screen_mode = ScreenMode.UNKNOWN
            snap.state = EnhanceScreenState.UNKNOWN
            snap.overall_confidence = round(min(0.35, c_anchor), 3)
            snap.note = (
                f"Không tìm thấy mốc neo giao diện (điểm {anchor.score:.2f} < {ANCHOR_MIN_SCORE}). "
                "Có thể không phải màn hình Nâng cấp, đang có hộp thoại/hiệu ứng, hoặc khung ảnh không đúng."
            )
            return snap

        layout = Layout.from_anchor(
            anchor.scale, anchor.x, anchor.y, self._ref_xy[0], self._ref_xy[1], fw, fh, anchor.score
        )
        snap.anchored = True
        snap.layout_scale = round(layout.scale, 4)
        tw = int(round(262 * layout.scale))
        th = int(round(16 * layout.scale))
        snap.detections.append(
            DetectedRegion("anchor", "Mốc neo tab", (anchor.x, anchor.y, tw, max(1, th)), anchor.score,
                           f"x{layout.scale:.2f}", (255, 200, 0))
        )

        # 2) Tab đang chọn
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        scores: Dict[str, float] = {}
        boxes: Dict[str, Tuple[int, int, int, int]] = {}
        for key, (x, w) in TAB_RANGES.items():
            scores[key], boxes[key] = self._underline_fraction(gray, layout, x, w)
        snap.tab_scores = {k: round(v, 3) for k, v in scores.items()}
        active = max(scores, key=lambda k: scores[k])
        others = max(v for k, v in scores.items() if k != active)
        tab_ok = scores[active] >= UNDERLINE_ACTIVE_FRACTION and others <= UNDERLINE_INACTIVE_FRACTION
        c_tab = _clamp01(scores[active] - others) if tab_ok else 0.0
        snap.evidence["tab"] = round(c_tab, 3)
        tab_labels = {"owned": "Tab Cầu thủ đang sở hữu", "buy": "Tab Mua cầu thủ", "bulk": "Tab Mua hàng loạt"}
        for key, box in boxes.items():
            is_active = tab_ok and key == active
            snap.detections.append(
                DetectedRegion(f"tab_{key}", tab_labels[key] + (" [ĐANG CHỌN]" if is_active else ""), box,
                               scores[key], "", (0, 220, 120) if is_active else (110, 110, 110))
            )

        if not tab_ok:
            snap.screen_mode = ScreenMode.UNKNOWN
            snap.state = EnhanceScreenState.UNKNOWN
            snap.overall_confidence = round(0.45 * c_anchor, 3)
            snap.note = "Thấy mốc neo nhưng không xác định được tab đang chọn (có thể đang có hộp thoại phủ lên)."
            return snap

        if active == "buy":
            snap.screen_mode = ScreenMode.BUY_TAB_SCREEN
            snap.state = EnhanceScreenState.OTHER_TAB
        elif active == "bulk":
            snap.screen_mode = ScreenMode.BULK_BUY_SCREEN
            snap.state = EnhanceScreenState.BULK_BUY_READY
        else:
            snap.screen_mode = ScreenMode.ENHANCE_SCREEN
            snap.state = EnhanceScreenState.UNKNOWN

        # 3) OCR + nút
        c_ocr: Optional[float] = None
        if read_ocr and self.ocr.is_available and snap.screen_mode in (
            ScreenMode.ENHANCE_SCREEN,
            ScreenMode.BULK_BUY_SCREEN,
        ):
            c_ocr = self._read_fields(frame, layout, snap)
        elif read_ocr and not self.ocr.is_available:
            snap.note = f"OCR không khả dụng: {self.ocr.init_error or 'chưa khởi tạo'}."

        # Nút hành động (Tiếp theo / Mua hàng loạt)
        crop, bbox = self._roi_crop(frame, layout, "enhance_button")
        snap.enhance_button_box = bbox
        if crop.size:
            sat = float(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)[..., 1].mean())
            snap.button_saturation = round(sat, 1)
            snap.button_active = sat >= BUTTON_ACTIVE_SATURATION
            snap.detections.append(
                DetectedRegion("action_button", "Nút hành động", bbox, c_anchor,
                               f"{'sáng' if snap.button_active else 'xám'} (S={sat:.0f})", (80, 200, 255))
            )

        # 4) Trạng thái nâng cấp
        if snap.screen_mode == ScreenMode.ENHANCE_SCREEN:
            self._decide_enhance_state(snap)

        # 5) Tổng hợp độ tin cậy
        if c_ocr is None:
            overall = (0.55 * c_anchor + 0.45 * c_tab)
        else:
            overall = 0.45 * c_anchor + 0.35 * c_tab + 0.20 * c_ocr
            snap.evidence["ocr"] = round(c_ocr, 3)
        snap.overall_confidence = round(_clamp01(overall), 3)
        snap.is_confident = c_anchor >= 0.5 and snap.overall_confidence >= self.config.min_confidence
        return snap

    def _read_fields(self, frame: np.ndarray, layout: Layout, snap: RecognitionSnapshot) -> float:
        """OCR các trường; trả về tỉ lệ trường đọc được (trọng số theo độ tin cậy OCR)."""
        got: List[float] = []
        expected = 0

        def add_det(name: str, label: str, box, conf: float, text: str) -> None:
            snap.detections.append(DetectedRegion(name, label, box, conf, text, (60, 190, 255)))

        # cấp thẻ + OVR (hai chế độ đều có thẻ mục tiêu bên trái)
        for key, label, lo, hi, attr in (
            ("target_ovr_ocr", "OVR thẻ", 1, 250, "target_ovr"),
            ("target_grade_ocr", "Cấp thẻ", 1, 13, "target_grade"),
        ):
            expected += 1
            crop, box = self._roi_crop(frame, layout, key)
            val, conf = self._cached(key, crop, lambda c, lo=lo, hi=hi: self.ocr.read_int_conf(c, lo, hi))
            setattr(snap, attr, val)
            add_det(key, label, box, conf, "" if val is None else str(val))
            got.append(conf if val is not None else 0.0)

        if snap.screen_mode == ScreenMode.ENHANCE_SCREEN:
            expected += 1
            crop, box = self._roi_crop(frame, layout, "material_count_ocr")
            a, b, conf = self._cached("material_count_ocr", crop, self.ocr.read_fraction)
            snap.material_count, snap.material_max = a, b
            add_det("material_count_ocr", "Số phôi đã chọn", box, conf, "" if a is None else f"{a}/{b}")
            got.append(conf if a is not None else 0.0)
        else:
            for key, label, attr in (
                ("bulk_ovr_min", "OVR tối thiểu", "bulk_min_ovr"),
                ("bulk_ovr_max", "OVR tối đa", "bulk_max_ovr"),
            ):
                expected += 1
                crop, box = self._roi_crop(frame, layout, key)
                val, conf = self._cached(key, crop, lambda c: self.ocr.read_int_conf(c, 1, 250))
                setattr(snap, attr, val)
                add_det(key, label, box, conf, "" if val is None else str(val))
                got.append(conf if val is not None else 0.0)

        # Xác nhận chữ trên dải tab (bằng chứng phụ)
        x, y, w, h = layout.ref_box(*TAB_STRIP_REF)
        txt = normalize_text(self._cached("tab_strip", frame[y : y + h, x : x + w], self.ocr.read_text))
        snap.evidence["tab_text"] = 1.0 if ("muahang" in txt or "muacau" in txt or "loat" in txt) else 0.0
        return float(sum(got) / expected) if expected else 0.0

    def _decide_enhance_state(self, snap: RecognitionSnapshot) -> None:
        need = self.config.material.slots_per_attempt
        if snap.target_ovr is None:
            snap.state = EnhanceScreenState.IDLE_SELECT_TARGET
            snap.note = "Chưa đọc được OVR thẻ mục tiêu (chưa chọn thẻ hoặc OCR lỗi)."
        elif snap.material_count is None:
            snap.state = EnhanceScreenState.UNKNOWN
            snap.note = "Không đọc được bộ đếm phôi (a/b) nên không thể khẳng định sẵn sàng."
        elif snap.material_count < need:
            snap.state = EnhanceScreenState.NEED_MATERIAL
            snap.note = f"Đã chọn {snap.material_count}/{snap.material_max} phôi, cần ít nhất {need}."
        elif snap.button_active:
            snap.state = EnhanceScreenState.READY_TO_ENHANCE
            snap.note = f"Đủ phôi ({snap.material_count}/{snap.material_max}) và nút đang sáng."
        else:
            snap.state = EnhanceScreenState.NEED_MATERIAL
            snap.note = "Đủ phôi nhưng nút hành động chưa sáng."
