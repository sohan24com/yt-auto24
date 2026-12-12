import json
import tempfile
import unittest
from pathlib import Path

from src.voice import word_timing_report


class WordTimingReportTests(unittest.TestCase):
    def test_reports_measured_edge_tts_word_boundaries(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "v00.src.words.json").write_text(json.dumps([
                [0.0, 0.2, "The"], [0.21, 0.45, "answer"], [0.46, 0.7, "arrived."]
            ]), encoding="utf-8")
            scenes = [{"narration": "The answer arrived."}]
            timings = [[(0.0, 0.2), (0.21, 0.45), (0.46, 0.7)]]
            report = word_timing_report(root, scenes, timings)
            self.assertEqual(report["status"], "measured")
            self.assertEqual(report["coverage"], 1.0)
            self.assertEqual(report["scenes"][0]["source"], "tts_word_boundary")
            self.assertEqual(report["warning"], "")

    def test_zero_width_interpolations_are_not_counted_as_measured(self):
        with tempfile.TemporaryDirectory() as root:
            scenes = [{"narration": "One two three four"}]
            timings = [[(0.0, 0.0), (0.2, 0.4), (0.4, 0.4), (0.5, 0.8)]]
            report = word_timing_report(root, scenes, timings)
            self.assertEqual(report["measured_word_count"], 2)
            self.assertEqual(report["status"], "partial")
            self.assertTrue(report["warning"])

    def test_missing_timing_is_reported_as_estimated_not_exact(self):
        with tempfile.TemporaryDirectory() as root:
            report = word_timing_report(root, [{"narration": "No timing data"}], [None])
            self.assertEqual(report["status"], "estimated")
            self.assertEqual(report["scenes"][0]["source"], "estimated_scene_spread")


if __name__ == "__main__":
    unittest.main()
