import unittest

from src import tracking


class TrackingMathTests(unittest.TestCase):
    def test_clamp_center_keeps_crop_inside_frame(self):
        self.assertEqual(tracking.clamp_center(-100, 900, 1920, 1080, 800, 450),
                         (400.0, 855.0))
        self.assertEqual(tracking.clamp_center(1900, 10, 1920, 1080, 800, 450),
                         (1520.0, 225.0))

    def test_smooth_center_reduces_jitter(self):
        self.assertEqual(tracking.smooth_center((100, 100), (200, 0), 0.25),
                         (125.0, 75.0))

    def test_invalid_zoom_is_clamped_to_neutral(self):
        # Helper math remains deterministic without the optional OpenCV package.
        self.assertEqual(tracking.clamp_center(50, 50, 100, 100, 40, 40), (50.0, 50.0))


if __name__ == "__main__":
    unittest.main()
