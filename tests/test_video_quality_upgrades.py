import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src import common, edit, pipeline, shorts


class VideoQualityUpgradeTests(unittest.TestCase):
    def test_subtitle_words_get_progressive_karaoke_highlighting(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "subs.ass"
            edit.make_ass([{"narration": "Evidence changes the story."}], [3.0], path)
            content = path.read_text(encoding="utf-8")
        self.assertIn(r"{\kf", content)
        self.assertIn("Evidence", content)

    def test_music_phone_band_gate_rejects_inaudible_track(self):
        with tempfile.TemporaryDirectory() as tmp:
            track = Path(tmp) / "music.wav"
            track.write_bytes(b"a" * 5000)
            quiet = SimpleNamespace(returncode=0, stderr="mean_volume: -45.0 dB")
            with patch.object(edit.subprocess, "run", return_value=quiet) as run:
                result = edit.music_quality_review(track, minimum_phone_band_db=-38)
        self.assertFalse(result["ok"])
        self.assertIn("highpass=f=180", " ".join(run.call_args.args[0]))

    def test_short_hook_is_a_factual_excerpt_and_not_an_invented_claim(self):
        self.assertEqual("THE MACHINE SURVIVED BENEATH THE SEA",
                         shorts.short_hook_text("The machine survived beneath the sea for centuries.", 6))

    def test_short_render_gets_large_scene_derived_hook(self):
        result = SimpleNamespace(returncode=0, stderr="")
        with patch.object(shorts.subprocess, "run", return_value=result) as run:
            shorts.make_short("master.mp4", 12, 45, "short.mp4", hook_text="THE GEAR SURVIVED")
        args = run.call_args.args[0]
        self.assertIn("THE GEAR SURVIVED", args[args.index("-filter_complex") + 1])
        self.assertIn("fontsize=78", args[args.index("-filter_complex") + 1])

    def test_mix_includes_opening_riser_as_a_separate_audio_layer(self):
        with patch.object(edit, "cfg", return_value={"audio": {}}):
            graph = edit._mix_filter([], 600)
        self.assertIn("[5:a]", graph)
        self.assertIn("[opening_riser]", graph)

    def test_telegram_failure_alert_retries_transient_network_error(self):
        ok = SimpleNamespace(status_code=200)
        with patch.object(common, "env", side_effect=lambda name, required=False:
                          "dummy-value" if name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID") else ""), \
             patch.object(common.requests, "post", side_effect=[common.requests.ConnectionError(), ok]) as post, \
             patch.object(common.time, "sleep"):
            common.notify("render failed")
        self.assertEqual(2, post.call_count)

    def test_unverified_footage_does_not_enter_render_only_retry_loop(self):
        self.assertFalse(pipeline._is_render_media_feedback(["footage relevance is unverified: asset-1"]))


if __name__ == "__main__":
    unittest.main()

