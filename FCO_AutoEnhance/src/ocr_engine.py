"""Module OCR sử dụng RapidOCR (ONNX Runtime) với tiền xử lý ảnh; trả về cả độ tin cậy THẬT của OCR."""

from __future__ import annotations

import logging
import re
import threading
import unicodedata
from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np


def normalize_text(text: str) -> str:
    """Bỏ dấu tiếng Việt, chữ thường, chỉ giữ chữ-số: 'Mua hàng loạt' -> 'muahangloat'."""
    text = text.replace("đ", "d").replace("Đ", "D")
    nfd = unicodedata.normalize("NFD", text)
    stripped = "".join(c for c in nfd if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]", "", stripped.lower())


@dataclass(frozen=True)
class OcrReading:
    text: str = ""
    confidence: float = 0.0


class OcrEngine:
    """Nhận diện chữ và chỉ số (OVR, cấp thẻ, bộ đếm phôi) từ vùng ảnh. Thread-safe."""

    def __init__(self, logger: Optional[logging.Logger] = None) -> None:
        self._logger = logger or logging.getLogger("FCOAutoEnhance")
        self._engine = None
        self._init_error: Optional[str] = None
        self._initialized = False
        self._lock = threading.Lock()

    def _ensure_loaded(self) -> bool:
        if self._initialized:
            return self._engine is not None
        with self._lock:
            if self._initialized:
                return self._engine is not None
            self._initialized = True
            try:
                from rapidocr_onnxruntime import RapidOCR

                self._engine = RapidOCR()
                self._logger.info("Đã khởi tạo RapidOCR thành công.")
            except Exception as exc:  # noqa: BLE001 - báo lỗi rõ ràng, không che giấu
                self._init_error = f"{type(exc).__name__}: {exc}"
                self._logger.error("Không thể nạp RapidOCR (%s). Chế độ OCR bị tắt.", self._init_error)
                self._engine = None
            return self._engine is not None

    @property
    def is_available(self) -> bool:
        return self._ensure_loaded()

    @property
    def init_error(self) -> Optional[str]:
        return self._init_error

    @staticmethod
    def preprocess_for_ocr(bgr_img: np.ndarray, scale: float = 2.5) -> np.ndarray:
        """Phóng to và tăng tương phản vùng ảnh nhỏ trước khi đưa vào OCR."""
        if bgr_img is None or bgr_img.size == 0:
            return bgr_img
        up = cv2.resize(bgr_img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        gray = cv2.cvtColor(up, cv2.COLOR_BGR2GRAY)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4))
        return cv2.cvtColor(clahe.apply(gray), cv2.COLOR_GRAY2BGR)

    def read(self, bgr_img: np.ndarray, preprocess: bool = True) -> OcrReading:
        """Đọc văn bản kèm độ tin cậy trung bình (0..1). Rỗng nếu không đọc được."""
        if bgr_img is None or bgr_img.size == 0:
            return OcrReading()
        if not self._ensure_loaded():
            return OcrReading()
        try:
            img = self.preprocess_for_ocr(bgr_img) if preprocess else bgr_img
            with self._lock:
                result, _ = self._engine(img)  # type: ignore[misc]
            if not result:
                return OcrReading()
            texts, scores = [], []
            for item in result:
                if len(item) >= 2 and item[1]:
                    texts.append(str(item[1]).strip())
                    try:
                        scores.append(float(item[2]) if len(item) >= 3 else 0.0)
                    except (TypeError, ValueError):
                        scores.append(0.0)
            if not texts:
                return OcrReading()
            return OcrReading(" ".join(texts).strip(), float(sum(scores) / len(scores)))
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Lỗi OCR: %s: %s", type(exc).__name__, exc)
            return OcrReading()

    def read_text(self, bgr_img: np.ndarray, preprocess: bool = True) -> str:
        return self.read(bgr_img, preprocess).text

    def read_int_conf(
        self, bgr_img: np.ndarray, min_val: int = 1, max_val: int = 200
    ) -> tuple[Optional[int], float]:
        """Số nguyên đầu tiên trong khoảng [min_val, max_val] và độ tin cậy OCR."""
        rd = self.read(bgr_img, preprocess=True)
        if not rd.text:
            return None, 0.0
        for m in re.findall(r"\d+", rd.text):
            val = int(m)
            if min_val <= val <= max_val:
                return val, rd.confidence
        return None, 0.0

    def read_int(self, bgr_img: np.ndarray, min_val: int = 1, max_val: int = 200) -> Optional[int]:
        return self.read_int_conf(bgr_img, min_val, max_val)[0]

    def read_fraction(self, bgr_img: np.ndarray) -> tuple[Optional[int], Optional[int], float]:
        """Đọc dạng 'a/b' (vd bộ đếm phôi '0/5') -> (a, b, độ tin cậy)."""
        rd = self.read(bgr_img, preprocess=True)
        m = re.search(r"(\d+)\s*[/|\\]\s*(\d+)", rd.text)
        if not m:
            return None, None, 0.0
        return int(m.group(1)), int(m.group(2)), rd.confidence
