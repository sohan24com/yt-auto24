import tempfile
import json
import unittest
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src import common, edit, pipeline, quality, shorts


class VideoQualityUpgradeTests(unittest.TestCase):
    def test_subtitle_words_get_progressive_karaoke_highlighting(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "subs.ass"
            edit.make_ass([{"narration": "Evidence changes the story."}], [3.0], path)
            content = path.read_text(encoding="utf-8")
        self.assertIn(r"{\kf", content)
        self.assertIn("Evidence", content)

    def test_nonstandard_master_codec_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "master.mp4"
            path.write_bytes(b"container")
            probe = {
                "format": {"duration": "5.0"},
                "streams": [
                    {"codec_type": "video", "codec_name": "av1", "pix_fmt": "yuv420p",
                     "width": 1920, "height": 1080, "duration": "5.0", "avg_frame_rate": "30/1"},
                    {"codec_type": "audio", "codec_name": "aac", "duration": "5.0",
                     "sample_rate": "48000", "channels": 2},
                ],
            }
            with patch("src.quality.subprocess.run", return_value=SimpleNamespace(
                    returncode=0, stdout=json.dumps(probe))):
                issues = quality.validate_video(path, min_bytes=0, expected_fps=30, deep=False)
        self.assertIn("wrong video codec: av1 (required h264)", issues)

    def test_wrong_frame_rate_is_publish_blocking(self):
        with patch("src.pipeline.quality.validate_video",
                   return_value=["wrong frame rate: 24 fps"]):
            problems = pipeline.media_problems("unused.mp4", expected_fps=30)
        self.assertEqual(["wrong frame rate: 24 fps"], problems)

    def test_nonstandard_pixel_format_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "master.mp4"
            path.write_bytes(b"container")
            probe = {
                "format": {"duration": "5.0"},
                "streams": [
                    {"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv444p",
                     "width": 1920, "height": 1080, "duration": "5.0", "avg_frame_rate": "30/1"},
                    {"codec_type": "audio", "codec_name": "aac", "duration": "5.0",
                     "sample_rate": "48000", "channels": 2},
                ],
            }
            with patch("src.quality.subprocess.run", return_value=SimpleNamespace(
                    returncode=0, stdout=json.dumps(probe))):
                issues = quality.validate_video(path, min_bytes=0, expected_fps=30, deep=False)
        self.assertIn("wrong pixel format: yuv444p (required yuv420p)", issues)

    def test_non_aac_audio_codec_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "master.mp4"
            path.write_bytes(b"container")
            probe = {
                "format": {"duration": "5.0"},
                "streams": [
                    {"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p",
                     "width": 1920, "height": 1080, "duration": "5.0", "avg_frame_rate": "30/1"},
                    {"codec_type": "audio", "codec_name": "mp3", "duration": "5.0",
                     "sample_rate": "48000", "channels": 2},
                ],
            }
            with patch("src.quality.subprocess.run", return_value=SimpleNamespace(
                    returncode=0, stdout=json.dumps(probe))):
                issues = quality.validate_video(path, min_bytes=0, expected_fps=30, deep=False)
        self.assertIn("wrong audio codec: mp3 (required aac)", issues)

    def test_relevance_audit_internal_failure_holds_publication(self):
        with patch.object(pipeline.RELEVANCE, "audit", side_effect=ValueError("audit failed")):
            with self.assertRaisesRegex(RuntimeError, "publish held: mandatory footage relevance audit failed"):
                pipeline._audit_relevance([], [], lambda *_: None, lambda *_: None)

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
    def test_normalized_voice_and_music_gate_across_level_extremes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(edit, "cfg", return_value={
                "audio": {"min_phone_band_db": -38.0, "target_lufs": -14.0,
                          "voice_stem_lufs": -18.0, "music_voice_offset_db": 12.0,
                          "true_peak_dbtp": -1.0, "lra": 10.0}}):
            root = Path(tmp)
            duration = 8
            raw_voices, normalized_voices = {}, {}
            for level in (-32, -26, -20, -14):
                raw = root / f"voice-{level}.wav"
                # aevalsrc 0.8 sine has a mean close to -5 dBFS; offset for the requested test level.
                subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                                f"aevalsrc=0.8*sin(2*PI*440*t):s=44100:d={duration}",
                                "-af", f"volume={level + 5}dB", str(raw)],
                               check=True, capture_output=True, text=True)
                raw_voices[level] = raw

            synth = root / "synth.wav"
            edit.make_music(duration, synth, root, scenes=[{"emotion": "wonder"}], durs=[duration],
                            audio_plan=[{"profile": "wonder", "music": None}])
            quiet, loud = root / "quiet-music.wav", root / "loud-music.wav"
            for target, gain in ((quiet, "-30dB"), (loud, "6dB")):
                subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                                f"aevalsrc='0.2*sin(2*PI*220*t)+0.12*sin(2*PI*277*t)+0.08*sin(2*PI*330*t)':s=44100:d={duration}",
                                "-af", f"volume={gain}", str(target)],
                               check=True, capture_output=True, text=True)
            silence = root / "silence.wav"
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                            "-t", str(duration), str(silence)], check=True, capture_output=True, text=True)
            graph = edit._mix_filter([], duration)
            self.assertIn("sidechaincompress=threshold=0.035:ratio=6", graph)

            normalized_musics = {}
            for level, raw in raw_voices.items():
                work = root / f"normalized-voice-{level}"
                normalized_voice, normalized_music, _ = edit.normalize_mix_stems(raw, synth, work)
                self.assertAlmostEqual(-18.0, float(edit._loudnorm_report(normalized_voice)["input_i"]),
                                       delta=1.5)
                normalized_voices[level] = normalized_voice
                normalized_musics.setdefault("synth", normalized_music)
            for music_name, source in (("quiet", quiet), ("loud", loud)):
                work = root / f"normalized-{music_name}"
                _, normalized_music, _ = edit.normalize_mix_stems(raw_voices[-32], source, work)
                normalized_musics[music_name] = normalized_music
            for music_name, normalized_music in normalized_musics.items():
                self.assertAlmostEqual(-30.0, float(edit._loudnorm_report(normalized_music)["input_i"]),
                                       delta=1.5)
                for level, normalized_voice in normalized_voices.items():
                    mix = root / f"mix-{music_name}-{level}.wav"
                    subprocess.run(["ffmpeg", "-y", "-i", str(normalized_voice), "-i",
                                    str(normalized_music), "-i", str(silence), "-i", str(silence),
                                    "-i", str(silence), "-i", str(silence), "-filter_complex", graph,
                                    "-map", "[mix]", "-t", str(duration), "-ar", "48000", str(mix)],
                                   check=True, capture_output=True, text=True)
                    result = edit.music_quality_review(normalized_music, mixed_path=mix,
                                                       voice_path=normalized_voice)
                    self.assertTrue(result["ok"], (music_name, level, result))
                    self.assertGreaterEqual(result["phone_band_mean_db"], -38.0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "real FFmpeg binary is required")
    def test_every_synth_mood_clears_phone_band_after_normalization(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(edit, "cfg", return_value={
                "audio": {"min_phone_band_db": -38.0, "voice_stem_lufs": -18.0,
                          "music_voice_offset_db": 12.0, "true_peak_dbtp": -1.0, "lra": 10.0}}):
            root = Path(tmp)
            for mood in edit.MUSIC_CHORDS:
                raw, normalized = root / f"{mood}.wav", root / f"{mood}-normalized.wav"
                edit.make_music(8, raw, root, scenes=[{"emotion": mood}], durs=[8],
                                audio_plan=[{"profile": mood, "music": None}])
                edit._normalize_file(raw, normalized, -30.0, -1.0, 10.0)
                review = edit.music_quality_review(normalized, minimum_phone_band_db=-38.0)
                self.assertTrue(review["ok"], (mood, review))
                self.assertGreaterEqual(review["phone_band_mean_db"], -38.0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "real FFmpeg binary is required")
    def test_bass_heavy_music_warning_never_blocks_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = {"video": {"min_seconds": 1, "max_seconds": 20, "max_footage_reuse": 1},
                      "audio": {"min_phone_band_db": -38.0, "voice_stem_lufs": -18.0,
                                "music_voice_offset_db": 12.0, "target_lufs": -14.0,
                                "true_peak_dbtp": -1.0, "lra": 10.0}}
            duration = 8
            voice_raw, voice_norm = root / "voice.wav", root / "voice_normalized.wav"
            bass_raw, bass_norm = root / "bass.wav", root / "bass_normalized.wav"
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                            f"sine=frequency=70:sample_rate=44100:duration={duration}",
                            str(voice_raw)], check=True, capture_output=True, text=True)
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                            f"sine=frequency=55:sample_rate=44100:duration={duration}",
                            str(bass_raw)], check=True, capture_output=True, text=True)
            edit._normalize_file(voice_raw, voice_norm, -18.0, -1.0, 10.0)
            edit._normalize_file(bass_raw, bass_norm, -30.0, -1.0, 10.0)
            silence = root / "silence.wav"
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                            "-t", str(duration), str(silence)], check=True, capture_output=True, text=True)
            final = root / "mix.wav"
            graph = edit._mix_filter([], duration)
            subprocess.run(["ffmpeg", "-y", "-i", str(voice_norm), "-i", str(bass_norm),
                            "-i", str(silence), "-i", str(silence), "-i", str(silence), "-i", str(silence),
                            "-filter_complex", graph, "-map", "[mix]", "-t", str(duration),
                            "-ar", "48000", str(final)], check=True, capture_output=True, text=True)
            with patch.object(pipeline, "cfg", return_value=config), \
                 patch.object(edit, "cfg", return_value=config), \
                 patch.object(pipeline, "media_problems", return_value=[]), \
                 patch.object(pipeline.quality, "validate_ass", return_value=[]), \
                 patch.object(edit, "audio_quality_review", return_value={"input_i": -14.0, "input_tp": -1.0}), \
                 patch.object(pipeline, "notify") as notify:
                problems = pipeline.gate(final, duration, 0, asset_manifest=[],
                                         music_path=bass_norm, voice_path=voice_norm)
            review = edit.music_quality_review(bass_norm, mixed_path=final, voice_path=voice_norm)
            self.assertFalse(review["ok"])
            self.assertEqual([], problems)
            notify.assert_called_once()
            self.assertIn("warning", notify.call_args.args[0].lower())

    def test_license_failures_remain_publish_blocking_when_music_is_advisory(self):
        with tempfile.TemporaryDirectory() as tmp:
            final = Path(tmp) / "final.mp4"
            final.write_bytes(b"test")
            config = {"video": {"min_seconds": 1, "max_seconds": 20, "max_footage_reuse": 1},
                      "audio": {"target_lufs": -14.0, "true_peak_dbtp": -1.0}}
            assets = [{"asset_id": "unlicensed", "license_status": "review_required",
                       "source_url": "https://example.test/source", "license": "unknown",
                       "match_score": 2, "license_url": ""}]
            with patch.object(pipeline, "cfg", return_value=config), \
                 patch.object(pipeline, "media_problems", return_value=[]), \
                 patch.object(pipeline.quality, "validate_ass", return_value=[]), \
                 patch.object(edit, "audio_quality_review", return_value={"input_i": -14.0, "input_tp": -1.0}), \
                 patch.object(edit, "music_quality_review", return_value={"ok": False, "reason": "quiet"}), \
                 patch.object(pipeline, "notify"):
                problems = pipeline.gate(final, 8, 0, asset_manifest=assets, music_path=final, voice_path=final)
            self.assertIn("asset license needs review: unlicensed", problems)
            self.assertNotIn("music audibility/dialogue-balance review failed", " ".join(problems))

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

    def test_codec_and_pixel_format_failures_use_media_only_retry(self):
        problems = [
            "wrong video codec: av1 (required h264)",
            "wrong pixel format: yuv444p (required yuv420p)",
        ]
        self.assertTrue(pipeline._is_render_media_feedback(problems))

    def test_default_youtube_quota_mode_skips_optional_api_extras(self):
        self.assertFalse(pipeline.youtube_optional_ops_enabled({"youtube": {"quota_mode": "minimal"}}))
        self.assertFalse(pipeline.youtube_optional_ops_enabled({"youtube": {}}))
        self.assertTrue(pipeline.youtube_optional_ops_enabled({"youtube": {"quota_mode": "extended"}}))

    def test_unverified_footage_does_not_enter_render_only_retry_loop(self):
        self.assertFalse(pipeline._is_render_media_feedback(["footage relevance is unverified: asset-1"]))


if __name__ == "__main__":
    unittest.main()

