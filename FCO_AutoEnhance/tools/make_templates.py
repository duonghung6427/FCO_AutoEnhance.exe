"""Sinh template mốc neo từ ảnh tham chiếu (chạy lại khi có ảnh tham chiếu mới).

Khung tham chiếu: vùng client 1024x525 = ảnh tham chiếu cắt hàng [18:543] (bỏ thanh tiêu đề cửa sổ).
Mốc neo: dải chữ 3 tab "Cầu thủ đang sở hữu | Mua cầu thủ | Mua hàng loạt".
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
REF_CLIENT_ROWS = (18, 543)
ANCHOR = {"x": 498, "y": 66, "w": 262, "h": 16}
# (tên template, ảnh tham chiếu): tab nào đang được chọn thì chữ tab sáng hơn nên cần mỗi trạng thái một mẫu
TEMPLATES = [
    ("tabs_anchor_owned", "enhance_ui_ref.jpg"),
    ("tabs_anchor_bulk", "bulk_buy_ui_ref.jpg"),
]


def main() -> None:
    out = ROOT / "assets" / "templates"
    out.mkdir(parents=True, exist_ok=True)
    a = ANCHOR
    names = []
    for name, ref in TEMPLATES:
        img = cv2.imread(str(ROOT / "assets" / "references" / ref))
        client = img[REF_CLIENT_ROWS[0] : REF_CLIENT_ROWS[1]]
        tpl = client[a["y"] : a["y"] + a["h"], a["x"] : a["x"] + a["w"]]
        cv2.imwrite(str(out / f"{name}.png"), tpl)
        names.append(name)
        print("Đã tạo", out / f"{name}.png", tpl.shape)
    (out / "anchors.json").write_text(
        json.dumps(
            {"ref_x": a["x"], "ref_y": a["y"], "ref_w": 1024, "ref_h": 525, "templates": names}, indent=2
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
