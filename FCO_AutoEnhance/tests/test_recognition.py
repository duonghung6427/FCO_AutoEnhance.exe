"""Test nhận diện trên ảnh tham chiếu thật ở nhiều kích thước (OCR thật, không dùng mock)."""

import unittest

import numpy as np

from tests.helpers import ref_client, scaled

from src.card_recognition import CardRecognition, EnhanceScreenState, ScreenMode
from src.config import AppConfig
from src.layout import Layout
from src.vision import AnchorLocator


class RecognitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rec = CardRecognition(AppConfig())
        cls.enh = ref_client("enhance_ui_ref.jpg")
        cls.bulk = ref_client("bulk_buy_ui_ref.jpg")

    def test_enhance_screen_across_resolutions(self):
        for s in (0.75, 1.0, 1.25, 1.875, 2.5):
            with self.subTest(scale=s):
                snap = self.rec.analyze(scaled(self.enh, s))
                self.assertEqual(snap.screen_mode, ScreenMode.ENHANCE_SCREEN)
                self.assertTrue(snap.is_confident, snap.note)
                self.assertEqual((snap.target_ovr, snap.target_grade), (75, 3))
                self.assertEqual((snap.material_count, snap.material_max), (0, 5))
                self.assertEqual(snap.state, EnhanceScreenState.NEED_MATERIAL)
                self.assertFalse(snap.button_active)

    def test_bulk_screen_never_ready_to_click(self):
        for s in (1.0, 2.0):
            snap = self.rec.analyze(scaled(self.bulk, s))
            self.assertEqual(snap.screen_mode, ScreenMode.BULK_BUY_SCREEN)
            self.assertNotEqual(snap.state, EnhanceScreenState.READY_TO_ENHANCE)
            self.assertEqual((snap.bulk_min_ovr, snap.bulk_max_ovr), (75, 76))

    def test_letterboxed_frame(self):
        f = scaled(self.enh, 1.5)
        canvas = np.zeros((1200, 1920, 3), np.uint8)
        oy, ox = (1200 - f.shape[0]) // 2, (1920 - f.shape[1]) // 2
        canvas[oy:oy + f.shape[0], ox:ox + f.shape[1]] = f
        snap = self.rec.analyze(canvas)
        self.assertTrue(snap.is_confident)
        self.assertEqual(snap.target_ovr, 75)

    def test_confidence_is_measured_not_constant(self):
        good = self.rec.analyze(self.enh)
        noisy = self.enh.copy()
        rng = np.random.default_rng(3)
        noisy = np.clip(noisy.astype(int) + rng.integers(-70, 70, noisy.shape), 0, 255).astype(np.uint8)
        worse = self.rec.analyze(noisy)
        self.assertGreater(good.anchor_score, worse.anchor_score)
        self.assertNotEqual(good.overall_confidence, worse.overall_confidence)

    def test_non_game_frames_are_rejected(self):
        for frame in (np.full((600, 1000, 3), 30, np.uint8),
                      np.random.default_rng(1).integers(0, 255, (720, 1280, 3), dtype=np.uint8),
                      self.enh[300:, :, :]):
            snap = self.rec.analyze(frame)
            self.assertFalse(snap.is_confident)
            self.assertNotEqual(snap.state, EnhanceScreenState.READY_TO_ENHANCE)

    def test_none_frame(self):
        self.assertEqual(self.rec.analyze(None).screen_mode, ScreenMode.NO_FRAME)

    def test_button_box_is_inside_frame_and_scaled(self):
        for s in (1.0, 2.5):
            f = scaled(self.enh, s)
            snap = self.rec.analyze(f)
            x, y, w, h = snap.enhance_button_box
            self.assertTrue(0 <= x and 0 <= y and x + w <= f.shape[1] and y + h <= f.shape[0])
            self.assertAlmostEqual(w / (100 * s), 1.0, delta=0.15)  # nút rộng ~100px ở khung tham chiếu

    def test_ready_state_requires_material_count_and_active_button(self):
        """Giả lập nút sáng + đủ phôi bằng cách sửa ảnh/đếm: chỉ READY khi cả hai điều kiện thỏa."""
        cfg = AppConfig()
        cfg.material.slots_per_attempt = 0  # không đòi phôi
        rec = CardRecognition(cfg)
        img = self.enh.copy()
        x, y, w, h = rec.analyze(img).enhance_button_box
        img[y:y + h, x:x + w] = (40, 200, 60)  # nút xanh lá bão hòa
        snap = rec.analyze(img)
        self.assertTrue(snap.button_active)
        self.assertEqual(snap.state, EnhanceScreenState.READY_TO_ENHANCE)
        # cùng ảnh nhưng đòi 5 phôi mà bộ đếm là 0/5 -> không sẵn sàng
        rec2 = CardRecognition(AppConfig())
        self.assertEqual(rec2.analyze(img).state, EnhanceScreenState.NEED_MATERIAL)


class LayoutTests(unittest.TestCase):
    def test_layout_maps_reference_points(self):
        lay = Layout.from_anchor(2.0, 1000, 200, 498, 66, 2560, 1440, 0.99)
        self.assertEqual(lay.ref_point(498, 66), (1000.0, 200.0))
        x, y, w, h = lay.ref_box(498, 66, 100, 10)
        self.assertEqual((x, y, w, h), (1000, 200, 200, 20))

    def test_fallback_is_not_anchored(self):
        self.assertFalse(Layout.fallback(1000, 500).anchored)


class AnchorLocatorTests(unittest.TestCase):
    def test_empty_templates(self):
        self.assertFalse(AnchorLocator([]).locate(np.zeros((10, 10, 3), np.uint8)).found)


if __name__ == "__main__":
    unittest.main()
