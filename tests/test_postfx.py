import unittest
from unittest.mock import patch

from src import postfx


class PostFxTests(unittest.TestCase):
    def test_reference_uses_median_not_outlier(self):
        profile = postfx.reference_profile([
            {"luma": 0.30, "saturation": 0.40},
            {"luma": 0.40, "saturation": 0.50},
            {"luma": 0.95, "saturation": 0.99},
        ])
        self.assertEqual(profile["luma"], 0.4)
        self.assertEqual(profile["saturation"], 0.5)
        self.assertEqual(profile["samples"], 3)

    def test_match_filter_is_conservative_and_neutral_without_data(self):
        self.assertEqual(postfx.match_filter(None, None), "eq=brightness=0:saturation=1")
        result = postfx.match_filter({"luma": 0.1, "saturation": 0.1},
                                     {"luma": 0.9, "saturation": 0.9})
        self.assertIn("brightness=0.1000", result)
        self.assertIn("saturation=1.1800", result)

    def test_stabilization_is_optional_and_filter_gated(self):
        with patch.object(postfx, "has_filter", return_value=True):
            self.assertIn("deshake", postfx.stabilization_filter(True))
        with patch.object(postfx, "has_filter", return_value=False):
            self.assertEqual(postfx.stabilization_filter(True), "")
        self.assertEqual(postfx.stabilization_filter(False), "")


if __name__ == "__main__":
    unittest.main()
