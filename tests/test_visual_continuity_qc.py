import unittest

from src.quality import compare_visual_samples


class VisualContinuityTests(unittest.TestCase):
    def test_flags_large_adjacent_brightness_or_saturation_change(self):
        samples = [
            {"seconds": 0, "brightness": 0.2, "saturation": 0.2, "contrast": 0.3},
            {"seconds": 8, "brightness": 0.65, "saturation": 0.25, "contrast": 0.35},
            {"seconds": 16, "brightness": 0.66, "saturation": 0.85, "contrast": 0.4},
        ]
        flagged = compare_visual_samples(samples)
        self.assertEqual(len(flagged), 2)
        self.assertEqual(flagged[0]["from_seconds"], 0)
        self.assertIn("may be intentional", flagged[0]["reason"])

    def test_small_changes_are_not_flagged(self):
        samples = [
            {"seconds": 0, "brightness": 0.40, "saturation": 0.35, "contrast": 0.3},
            {"seconds": 8, "brightness": 0.48, "saturation": 0.50, "contrast": 0.35},
        ]
        self.assertEqual(compare_visual_samples(samples), [])


if __name__ == "__main__":
    unittest.main()
