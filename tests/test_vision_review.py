import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import vision


class FakeVerifier:
    enabled = True
    deadline = 10**12

    def check(self, items):
        self.items = items
        return {index: 3 for index, _path, _narration in items}


class VisionReviewTests(unittest.TestCase):
    def test_generated_illustrations_are_included_in_semantic_review(self):
        with tempfile.TemporaryDirectory() as root:
            asset_path = Path(root) / "generated.jpg"
            asset_path.write_bytes(b"image")
            flat = [{"path": asset_path, "source": "Generated illustration",
                     "vision_score": None, "reused": False}]
            verifier = FakeVerifier()
            summary = vision.review_footage(flat, ["A diagram of the mechanism."],
                                            lambda *_: None, lambda *_: None,
                                            verifier=verifier)
            self.assertEqual(summary["checked"], 1)
            self.assertEqual(verifier.items[0][0], 0)
            self.assertEqual(flat[0]["vision_score"], 3)

    def test_existing_gemini_key_can_power_vision_when_dedicated_key_absent(self):
        with patch.dict("os.environ", {"GEMINI_VISION_KEY": "", "GEMINI_API_KEY": "test-key"}):
            verifier = vision.Verifier()
        self.assertEqual(verifier.key, "test-key")


if __name__ == "__main__":
    unittest.main()
