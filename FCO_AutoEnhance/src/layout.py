"""Ánh xạ khung tham chiếu 1024x525 -> khung hình thực nhờ mốc neo (thích ứng mọi kích thước cửa sổ).

Giả định (cần kiểm chứng trên game thật): giao diện FC Online co giãn ĐỒNG ĐỀU theo kích thước cửa sổ.
Khi đó vị trí thật = vị trí tham chiếu * scale + offset, trong đó scale/offset suy ra từ vị trí và tỉ lệ
tìm thấy của mốc neo. Không có mốc neo -> ``anchored=False`` và hệ thống không được phép thao tác.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

from src.config import REF_HEIGHT, REF_WIDTH, NormalizedROI


@dataclass(frozen=True)
class Layout:
    scale: float
    ox: float
    oy: float
    frame_w: int
    frame_h: int
    anchored: bool = False
    anchor_score: float = 0.0

    @classmethod
    def from_anchor(
        cls, scale: float, found_x: int, found_y: int, ref_x: int, ref_y: int,
        frame_w: int, frame_h: int, score: float,
    ) -> "Layout":
        return cls(
            scale=scale,
            ox=found_x - ref_x * scale,
            oy=found_y - ref_y * scale,
            frame_w=frame_w,
            frame_h=frame_h,
            anchored=True,
            anchor_score=score,
        )

    @classmethod
    def fallback(cls, frame_w: int, frame_h: int, score: float = 0.0) -> "Layout":
        """Ước lượng thô khi không có mốc neo (độ tin cậy bị ép thấp, không dùng để thao tác)."""
        s = min(frame_w / REF_WIDTH, frame_h / REF_HEIGHT)
        return cls(
            scale=s,
            ox=(frame_w - REF_WIDTH * s) / 2.0,
            oy=(frame_h - REF_HEIGHT * s) / 2.0,
            frame_w=frame_w,
            frame_h=frame_h,
            anchored=False,
            anchor_score=score,
        )

    def ref_point(self, x: float, y: float) -> Tuple[float, float]:
        return x * self.scale + self.ox, y * self.scale + self.oy

    def ref_box(self, x: float, y: float, w: float, h: float) -> Tuple[int, int, int, int]:
        """Hộp (x, y, w, h) theo pixel khung tham chiếu -> pixel khung thật, kẹp trong khung hình."""
        fx, fy = self.ref_point(x, y)
        fw, fh = w * self.scale, h * self.scale
        x0 = max(0, min(self.frame_w - 1, int(round(fx))))
        y0 = max(0, min(self.frame_h - 1, int(round(fy))))
        x1 = max(x0 + 1, min(self.frame_w, int(round(fx + fw))))
        y1 = max(y0 + 1, min(self.frame_h, int(round(fy + fh))))
        return x0, y0, x1 - x0, y1 - y0

    def roi_box(self, roi: NormalizedROI) -> Tuple[int, int, int, int]:
        return self.ref_box(roi.x * REF_WIDTH, roi.y * REF_HEIGHT, roi.w * REF_WIDTH, roi.h * REF_HEIGHT)
