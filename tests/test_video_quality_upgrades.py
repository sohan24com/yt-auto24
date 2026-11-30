import tempfile
import unittest
import shutil
import subprocess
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
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(shorts.subprocess, "run", return_value=result) as run:
                shorts.make_short("master.mp4", 12, 45, Path(tmp) / "short.mp4",
                                  hook_text="THE GEAR SURVIVED")
        args = run.call_args.args[0]
        filter_graph = args[args.index("-filter_complex") + 1]
        self.assertIn("textfile=", filter_graph)
        self.assertIn("fontsize=64", filter_graph)
        self.assertIn("expansion=none", filter_graph)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                         "real FFmpeg/FFprobe binaries are required")
    def test_real_ffmpeg_short_render_handles_apostrophe_and_wrapped_hook(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp) / "source.mp4", Path(tmp) / "short.mp4"
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                            "color=c=navy:s=320x180:r=24:d=2.4", "-f", "lavfi", "-i",
                            "sine=frequency=440:duration=2.4", "-shortest", "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)],
                           check=True, capture_output=True, text=True)
            shorts.make_short(source, 0, 2.2, output,
                              hook_text="EARTH'S ANCIENT MACHINE SURVIVED BENEATH THE DEEP BLUE SEA")
            probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                    "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0",
                                    str(output)], check=True, capture_output=True, text=True)
            self.assertEqual("1080x1920", probe.stdout.strip())
            self.assertGreater(output.stat().st_size, 20_000)

    @unittest.skipUnless(shutil.which("ffmpeg"), "real FFmpeg binary is required")
    def test_generated_music_clears_phone_gate_and_final_graph_ducks_under_voice(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(edit, "cfg", return_value={
                "audio": {"min_phone_band_db": -38.0, "target_lufs": -14.0,
                          "true_peak_dbtp": -1.0, "lra": 10.0}}):
            root = Path(tmp)
            music, voice, silence, mix = (root / name for name in
                                          ("music.wav", "voice.wav", "silence.wav", "mix.wav"))
            edit.make_music(6, music, root, scenes=[{"emotion": "wonder"}], durs=[6],
                            audio_plan=[{"profile": "wonder", "music": None}])
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                            "-af", "volume=0.25", str(voice)], check=True, capture_output=True, text=True)
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                            "-t", "6", str(silence)], check=True, capture_output=True, text=True)
            for name in ("whoosh.wav", "impact.wav", "ambience.wav", "riser.wav"):
                (root / name).write_bytes(silence.read_bytes())
            edit.mix_audio(voice, music, silence, silence, [], 6, mix,
                           ambience=silence, riser=silence)
            result = edit.music_quality_review(music, mixed_path=mix, voice_path=voice)
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["dialogue_balance_ok"])
            self.assertGreaterEqual(result["phone_band_mean_db"], -38.0)
            graph = edit._mix_filter([], 6)
            self.assertIn("sidechaincompress=threshold=0.035:ratio=6", graph)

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

