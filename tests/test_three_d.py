import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import three_d


class ThreeDTests(unittest.TestCase):
    def test_blender_script_is_a_transparent_extruded_title(self):
        script = three_d.blender_script("Antikythera Mechanism", "/tmp/title.png")
        self.assertIn("film_transparent = True", script)
        self.assertIn("data.extrude", script)
        self.assertIn("Antikythera Mechanism", script)
        self.assertIn("EVIDENCE-LED DOCUMENTARY", script)

    def test_missing_blender_is_reported_without_modifying_master(self):
        with tempfile.TemporaryDirectory() as root:
            video = Path(root) / "master.mp4"
            video.write_bytes(b"placeholder")
            with patch.object(three_d.shutil, "which", return_value=None):
                report = three_d.apply_intro(video, "Test topic", root)
            self.assertEqual(report["status"], "skipped")
            self.assertEqual(video.read_bytes(), b"placeholder")


if __name__ == "__main__":
    unittest.main()
