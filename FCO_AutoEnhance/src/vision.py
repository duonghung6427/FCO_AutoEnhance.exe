"""Module Computer Vision (OpenCV) xử lý ROI, template matching, màu sắc và bounding box."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from src.config import NormalizedROI


@dataclass(frozen=True)
class MatchResult:
    """Kết quả tìm kiếm mẫu ảnh (Template Matching)."""

    found: bool
    confidence: float
    center_norm: Optional[Tuple[float, float]] = None
    box_px: Optional[Tuple[int, int, int, int]] = None


@dataclass(frozen=True)
class DetectedRegion:
    """Vùng giao diện đã nhận diện kèm bounding box và độ tin cậy."""

    name: str
    label: str
    box_px: Tuple[int, int, int, int]
    confidence: float
    value_text: str = ""
    color_bgr: Tuple[int, int, int] = (0, 220, 120)


@dataclass(frozen=True)
class AnchorMatch:
    """Kết quả dò mốc neo đa tỉ lệ (điểm số là hệ số tương quan chuẩn hóa thật, không phải hằng số)."""

    found: bool
    score: float
    scale: float = 1.0
    x: int = 0
    y: int = 0
    template: str = ""


class AnchorLocator:
    """Tìm dải tab làm mốc neo ở mọi tỉ lệ: dò thô trên ảnh thu nhỏ, tinh chỉnh trong cửa sổ hẹp.

    ``templates``: [(tên, ảnh xám)] - mỗi trạng thái tab đang chọn một mẫu.
    """

    COARSE_STEP = 1.07
    # Giới hạn tỉ lệ (so với khung tham chiếu 1024 px): dưới 0.5 chữ quá nhỏ, dễ khớp nhầm.
    SCALE_MIN, SCALE_MAX = 0.5, 3.2
    MIN_COARSE_SCORE = 0.30

    def __init__(self, templates: Sequence[Tuple[str, np.ndarray]], search_fraction: float = 0.6) -> None:
        self._tpls = [(n, t) for n, t in templates if t is not None and t.size > 0]
        self._search_fraction = search_fraction
        self._last_scale: Optional[float] = None
        self._last_xy: Optional[Tuple[int, int]] = None

    @property
    def available(self) -> bool:
        return bool(self._tpls)

    @staticmethod
    def _resize(tpl: np.ndarray, s: float) -> np.ndarray:
        interp = cv2.INTER_AREA if s < 1.0 else cv2.INTER_CUBIC
        return cv2.resize(tpl, None, fx=s, fy=s, interpolation=interp)

    @staticmethod
    def _match(img: np.ndarray, tpl: np.ndarray) -> Tuple[float, Tuple[int, int]]:
        if tpl.shape[0] < 4 or tpl.shape[1] < 4 or tpl.shape[0] > img.shape[0] or tpl.shape[1] > img.shape[1]:
            return -1.0, (0, 0)
        res = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        return float(mx), (int(loc[0]), int(loc[1]))

    def _refine(self, gray: np.ndarray, center_scale: float, approx: Tuple[int, int], span: float, steps: int) -> AnchorMatch:
        best = AnchorMatch(False, -1.0)
        h, w = gray.shape[:2]
        for name, tpl in self._tpls:
            for i in range(steps):
                s = center_scale * (1.0 - span + 2 * span * i / max(1, steps - 1))
                t = self._resize(tpl, s)
                th, tw = t.shape[:2]
                pad = max(12, int(0.04 * max(tw, th)) + 8)
                x0, y0 = max(0, approx[0] - pad), max(0, approx[1] - pad)
                x1, y1 = min(w, approx[0] + tw + pad), min(h, approx[1] + th + pad)
                win = gray[y0:y1, x0:x1]
                sc, (lx, ly) = self._match(win, t)
                if sc > best.score:
                    best = AnchorMatch(True, sc, s, x0 + lx, y0 + ly, name)
        return best

    def locate(self, frame_bgr: Optional[np.ndarray], min_score: float = 0.0) -> AnchorMatch:
        if not self._tpls or frame_bgr is None or frame_bgr.size == 0:
            return AnchorMatch(False, 0.0)
        fh, fw = frame_bgr.shape[:2]
        gray_full = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        region_h = max(8, int(fh * self._search_fraction))
        gray = gray_full[:region_h]

        # Đường nhanh: tỉ lệ lần trước
        if self._last_scale is not None and self._last_xy is not None:
            guess = self._refine(gray, self._last_scale, self._last_xy, 0.02, 3)
            if guess.score >= 0.90:
                self._last_scale, self._last_xy = guess.scale, (guess.x, guess.y)
                return guess

        ds = min(1.0, 1024.0 / max(1, fw))
        small = cv2.resize(gray, None, fx=ds, fy=ds, interpolation=cv2.INTER_AREA) if ds < 1.0 else gray
        best_c = (-1.0, 1.0, (0, 0))
        for _name, ref_tpl in self._tpls:
            s = self.SCALE_MIN * ds
            while s <= self.SCALE_MAX * ds:
                sc, loc = self._match(small, self._resize(ref_tpl, s))
                if sc > best_c[0]:
                    best_c = (sc, s, loc)
                s *= self.COARSE_STEP
        if best_c[0] < self.MIN_COARSE_SCORE:
            return AnchorMatch(False, max(0.0, best_c[0]))

        full_scale = best_c[1] / ds
        approx = (int(best_c[2][0] / ds), int(best_c[2][1] / ds))
        m = self._refine(gray, full_scale, approx, 0.045, 10)
        if m.score >= 0.0:
            self._last_scale, self._last_xy = m.scale, (m.x, m.y)
        found = m.score >= min_score
        return AnchorMatch(found, max(0.0, m.score), m.scale, m.x, m.y, m.template)


class ComputerVision:
    """Các phép toán thị giác máy tính trên khung hình BGR."""

    @staticmethod
    def crop_roi(frame: np.ndarray, roi: NormalizedROI) -> np.ndarray:
        """Cắt vùng ảnh theo tọa độ chuẩn hóa [0..1]."""
        h, w = frame.shape[:2]
        x, y, rw, rh = roi.to_pixels(w, h)
        return frame[y : y + rh, x : x + rw]

    @staticmethod
    def match_template(
        frame: np.ndarray,
        template: np.ndarray,
        threshold: float = 0.80,
        roi: Optional[NormalizedROI] = None,
    ) -> MatchResult:
        """Tìm mẫu `template` trong `frame` (hoặc trong `roi`)."""
        if frame is None or template is None or frame.size == 0 or template.size == 0:
            return MatchResult(False, 0.0)

        fh, fw = frame.shape[:2]
        offset_x, offset_y = 0, 0
        search_img = frame
        if roi is not None:
            offset_x, offset_y, rw, rh = roi.to_pixels(fw, fh)
            search_img = frame[offset_y : offset_y + rh, offset_x : offset_x + rw]

        sh, sw = search_img.shape[:2]
        th, tw = template.shape[:2]
        if sh < th or sw < tw:
            return MatchResult(False, 0.0)

        gray_src = cv2.cvtColor(search_img, cv2.COLOR_BGR2GRAY)
        gray_tpl = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
        res = cv2.matchTemplate(gray_src, gray_tpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)

        if max_val < threshold:
            return MatchResult(False, float(max_val))

        bx = offset_x + max_loc[0]
        by = offset_y + max_loc[1]
        cx_norm = (bx + tw / 2.0) / max(1, fw)
        cy_norm = (by + th / 2.0) / max(1, fh)
        return MatchResult(
            found=True,
            confidence=float(max_val),
            center_norm=(cx_norm, cy_norm),
            box_px=(bx, by, tw, th),
        )

    @staticmethod
    def load_template(path: Path) -> Optional[np.ndarray]:
        if not path.exists():
            return None
        return cv2.imread(str(path), cv2.IMREAD_COLOR)

    @staticmethod
    def hsv_color_ratio(
        bgr_img: np.ndarray,
        lower_hsv: Tuple[int, int, int],
        upper_hsv: Tuple[int, int, int],
    ) -> float:
        """Tính tỷ lệ pixel nằm trong dải màu HSV."""
        if bgr_img is None or bgr_img.size == 0:
            return 0.0
        hsv = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(
            hsv,
            np.array(lower_hsv, dtype=np.uint8),
            np.array(upper_hsv, dtype=np.uint8),
        )
        return float(np.count_nonzero(mask)) / float(mask.size)

    @staticmethod
    def frame_diff_ratio(prev_bgr: Optional[np.ndarray], curr_bgr: np.ndarray) -> float:
        """Tính mức độ thay đổi giữa 2 khung hình (dùng phát hiện animation)."""
        if prev_bgr is None or prev_bgr.shape != curr_bgr.shape:
            return 1.0
        g1 = cv2.cvtColor(prev_bgr, cv2.COLOR_BGR2GRAY)
        g2 = cv2.cvtColor(curr_bgr, cv2.COLOR_BGR2GRAY)
        diff = cv2.absdiff(g1, g2)
        return float(np.mean(diff)) / 255.0

    @staticmethod
    def draw_roi_overlay(
        frame: np.ndarray,
        rois: Dict[str, list[float]],
    ) -> np.ndarray:
        """Vẽ khung ROI mặc định lên bản sao khung hình."""
        vis = frame.copy()
        h, w = vis.shape[:2]
        for name, vals in rois.items():
            roi = NormalizedROI(*vals)
            x, y, rw, rh = roi.to_pixels(w, h)
            cv2.rectangle(vis, (x, y), (x + rw, y + rh), (90, 170, 90), 1)
            cv2.putText(
                vis,
                name,
                (x + 2, max(12, y + 12)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.38,
                (120, 210, 120),
                1,
                cv2.LINE_AA,
            )
        return vis

    @staticmethod
    def ascii_label(text: str) -> str:
        """cv2.putText không vẽ được dấu tiếng Việt -> bỏ dấu cho nhãn trên ảnh."""
        import unicodedata

        text = text.replace("đ", "d").replace("Đ", "D")
        nfd = unicodedata.normalize("NFD", text)
        return "".join(c for c in nfd if unicodedata.category(c) != "Mn")

    @staticmethod
    def draw_detections_overlay(
        frame: np.ndarray,
        detections: List[DetectedRegion],
        max_width: Optional[int] = None,
    ) -> np.ndarray:
        """Vẽ bounding box, tên vùng, giá trị và độ tin cậy lên ảnh xem trước (có thể thu nhỏ trước khi vẽ)."""
        scale = 1.0
        if max_width and frame.shape[1] > max_width:
            scale = max_width / float(frame.shape[1])
            vis = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        else:
            vis = frame.copy()
        font_scale = 0.42 if scale >= 0.6 else 0.36
        for det in detections:
            x, y, w, h = (int(round(v * scale)) for v in det.box_px)
            cv2.rectangle(vis, (x, y), (x + w, y + h), det.color_bgr, 2 if scale >= 0.6 else 1)
            tag = ComputerVision.ascii_label(det.label)
            if det.value_text:
                tag += f": {ComputerVision.ascii_label(det.value_text)}"
            tag += f" ({det.confidence:.0%})"
            (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, font_scale, 1)
            ty = max(th + 4, y - 4)
            cv2.rectangle(vis, (x, ty - th - 4), (min(vis.shape[1] - 1, x + tw + 6), ty + 2), (20, 20, 24), -1)
            cv2.putText(vis, tag, (x + 3, ty - 2), cv2.FONT_HERSHEY_SIMPLEX, font_scale, det.color_bgr, 1, cv2.LINE_AA)
        return vis
