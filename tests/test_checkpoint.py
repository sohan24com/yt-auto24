import os
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src import common, edit, footage, pipeline


class CheckpointAndSafetyTests(unittest.TestCase):
    def test_none_setting_in_saved_checkpoint_is_safe_for_context_card_and_attach(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            saved_script = {"scenes": [], "setting": None, "wiki_terms": None, "hook_text": None}
            pipeline._save_state(root, {"version": pipeline.CHECKPOINT_VERSION,
                                        "script": saved_script})
            resumed = pipeline._load_state(root)["script"]

            # Exercise the crash path directly with the unmodified checkpoint value.
            direct_card = footage._context_card("ancient device", "A gear turns.", resumed["setting"], root)
            self.assertTrue(direct_card["path"].is_file())

            checked = pipeline._fact_check_and_attach(resumed, enabled=False)
            self.assertEqual("", checked["setting"])
            self.assertEqual([], checked["wiki_terms"])
            self.assertEqual("", checked["hook_text"])
            attached_card = footage._context_card("ancient device", "A gear turns.",
                                                  checked["setting"], root)
            self.assertTrue(attached_card["path"].is_file())

    def test_render_media_feedback_is_classified_without_script_repair(self):
        self.assertTrue(pipeline._is_render_media_feedback([
            "long black section at 402.5s (5.1s)",
            "audio peak is at or above -0.05 dBFS (clipping risk)",
        ]))
        self.assertFalse(pipeline._is_render_media_feedback([
            "retention: actual scene 17 progression interval is 16.96s, outside 20-45s",
        ]))

    def test_black_section_timestamp_maps_to_flattened_shot(self):
        targets = pipeline._shots_for_media_feedback(
            ["long black section at 12.5s (5.1s)"], [[5.0, 10.0], [8.0]])
        self.assertEqual({1: [12.5]}, targets)

    def test_video_brightness_averages_ffmpeg_signalstats_samples(self):
        result = SimpleNamespace(returncode=0, stderr=(
            "lavfi.signalstats.YAVG=20.0\nframe:1\nlavfi.signalstats.YAVG=60.0\n"))
        with patch("src.footage.subprocess.run", return_value=result) as run:
            self.assertEqual(40.0, footage._video_yavg("clip.mp4"))
        self.assertIn("signalstats", run.call_args.args[0][run.call_args.args[0].index("-vf") + 1])

    def test_underlength_script_retry_asks_to_expand_instead_of_compress(self):
        draft = {"scenes": [{"narration": "word " * 48}]}
        feedback = pipeline._narration_budget_feedback(draft, {"words_min": 1150, "words_max": 1400})
        self.assertIn("current 48", feedback)
        self.assertIn("Add at least", feedback)
        self.assertIn("Do not compress", feedback)
        self.assertNotIn("Remove repeated exposition", feedback)

    def test_overlength_script_retry_asks_for_evidence_preserving_compression(self):
        draft = {"scenes": [{"narration": "word " * 1600}]}
        feedback = pipeline._narration_budget_feedback(draft, {"words_min": 1150, "words_max": 1400})
        self.assertIn("current 1600", feedback)
        self.assertIn("Remove repeated exposition", feedback)
        self.assertIn("preserving evidence", feedback)

    def test_retry_feedback_uses_validator_word_count_for_incomplete_draft(self):
        feedback = pipeline._narration_budget_feedback({},
            {"words_min": 1150, "words_max": 1400}, reported_count=872)
        self.assertIn("current 872", feedback)
        self.assertIn("Add at least 163", feedback)
        self.assertIn("Do not compress", feedback)

    def test_interrupted_script_retry_persists_invalid_draft_and_feedback(self):
        draft = {"title_promise": "A documented mystery", "scenes": [{"narration": "draft text"}]}
        with tempfile.TemporaryDirectory() as tmp, \
             patch("src.pipeline.cfg", return_value={"video": {"words_min": 1150, "words_max": 1400}}), \
             patch("src.pipeline.F.reset"), \
             patch("src.pipeline.T.choose_topic", return_value={"topic": "A topic", "angle": "A question"}), \
             patch("src.pipeline.S.write_script", side_effect=[draft, RuntimeError("free quota exhausted")]) as write, \
             patch("src.pipeline.S.valid", return_value=["word count 872"]):
            with self.assertRaisesRegex(RuntimeError, "free quota exhausted"):
                pipeline.build_once(tmp)
            saved = pipeline._load_state(tmp)
            self.assertEqual(draft, saved.get("script_draft"), saved)
            self.assertTrue(any("Add at least 163" in item for item in saved["script_feedback"]))
            self.assertEqual(draft, write.call_args_list[1].kwargs["previous_draft"])

    def test_checkpoint_round_trip_and_atomic_replace(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = {"version": pipeline.CHECKPOINT_VERSION, "stage": "voice", "durations": [3.2]}
            pipeline._save_state(tmp, state)
            self.assertEqual(state, pipeline._load_state(tmp))
            self.assertFalse((Path(tmp) / "checkpoint.tmp").exists())

    def test_resume_retries_unverified_fact_check_without_regenerating_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = {"scenes": [{"title": "The clue", "narration": "An unresolved claim."}],
                      "_fact_check": {"status": "not_verified", "claims": []}}
            state = {"version": pipeline.CHECKPOINT_VERSION,
                     "topic": {"topic": "A topic", "angle": "A question"}, "script": script}
            pipeline._save_state(tmp, state)
            verified = {**script, "_fact_check": {"status": "search_linked", "claims": []}}
            with patch("src.pipeline.cfg", return_value={
                    "publishing": {"require_search_linked_fact_check": True}}), \
                 patch("src.pipeline.F.reset"), \
                 patch("src.pipeline.S.valid", return_value=[]) as validate_script, \
                 patch("src.pipeline.S.write_script") as write_script, \
                 patch("src.pipeline._fact_check_and_attach", return_value=verified) as fact_check, \
                 patch("src.pipeline.STORY.validate_blueprint",
                       side_effect=RuntimeError("reached story validation")):
                with self.assertRaisesRegex(RuntimeError, "reached story validation"):
                    pipeline.build_once(tmp)
            fact_check.assert_called_once_with(script)
            validate_script.assert_called_once_with(script)
            write_script.assert_not_called()
            self.assertEqual("search_linked", pipeline._load_state(tmp)["script"]["_fact_check"]["status"])

    def test_resume_reuses_search_linked_fact_check_without_repeating_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = {"scenes": [{"title": "The clue", "narration": "A sourced claim."}],
                      "_fact_check": {"status": "search_linked", "claims": [{"scene": 1}]}}
            pipeline._save_state(tmp, {"version": pipeline.CHECKPOINT_VERSION,
                                       "topic": {"topic": "A topic", "angle": "A question"},
                                       "script": script})
            with patch("src.pipeline.cfg", return_value={
                    "publishing": {"require_search_linked_fact_check": True}}), \
                 patch("src.pipeline.F.reset"), \
                 patch("src.pipeline.S.valid", return_value=[]), \
                 patch("src.pipeline._fact_check_and_attach") as fact_check, \
                 patch("src.pipeline.STORY.validate_blueprint",
                       side_effect=RuntimeError("reached story validation")):
                with self.assertRaisesRegex(RuntimeError, "reached story validation"):
                    pipeline.build_once(tmp)
            fact_check.assert_not_called()

    def test_incompatible_checkpoint_version_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "checkpoint.json").write_text('{"version": 999}', encoding="utf-8")
            self.assertEqual({"version": pipeline.CHECKPOINT_VERSION}, pipeline._load_state(tmp))

    def test_config_fingerprint_changes_with_production_inputs(self):
        today = __import__("datetime").date(2026, 11, 27)
        cfg = {"channel": {"tone": "calm"}, "video": {"voice": "A"}, "category_mix": {"history": 1}}
        original = pipeline._state_fingerprint(cfg, today)
        cfg["video"]["voice"] = "B"
        self.assertNotEqual(original, pipeline._state_fingerprint(cfg, today))

    def test_zero_day_limit_keeps_scheduled_run_open(self):
        date = __import__("datetime").date(2035, 1, 1)
        self.assertFalse(pipeline.run_window_expired(date, "2026-11-30", 0))
        self.assertTrue(pipeline.run_window_expired(date, "2026-11-30", 30))

    def test_short_retries_are_persisted_then_abandoned_without_reuploading_long_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = Path(tmp)
            job = {
                "job_id": "20261130-slot-1", "state": "short_failed",
                "short_attempts": 2, "shorts_enabled": True, "short_seconds": 50,
                "drive_video_id": "drive-long", "metadata": {"title": "Long documentary", "tags": []},
                "record": {"video_id": "existing-long-id", "url": "https://youtu.be/existing-long-id",
                           "job_id": "20261130-slot-1", "scenes": []},
            }
            job_path = jobs / f"{job['job_id']}.json"
            job_path.write_text(json.dumps(job), encoding="utf-8")

            def download(_drive_id, target):
                Path(target).write_bytes(b"existing long video")

            with patch("src.pipeline._job_dir", return_value=jobs), \
                 patch("src.pipeline.D.download", side_effect=download), \
                 patch("src.pipeline._publish_short", side_effect=RuntimeError("Short render failed")), \
                 patch("src.pipeline.Y.upload") as upload, \
                 patch("src.pipeline.save_video") as save_video, \
                 patch("src.pipeline.notify") as notify:
                pending = pipeline._pending_job()
                self.assertEqual("20261130-slot-1", pending["job_id"])
                pipeline._resume_pending_job(pending)

                saved = json.loads(job_path.read_text(encoding="utf-8"))
                self.assertEqual(3, saved["short_attempts"])
                self.assertEqual("complete", saved["state"])
                self.assertEqual("abandoned", saved["short_status"])
                self.assertEqual("abandoned", saved["record"]["short_status"])
                self.assertEqual(100, saved["progress"]["percent"])
                self.assertEqual("existing-long-id", saved["record"]["video_id"])
                upload.assert_not_called()
                save_video.assert_called_once()
                self.assertIsNone(pipeline._pending_job())
                notify.assert_called_once()

    def test_delivery_queue_orders_by_priority_then_oldest_creation(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = Path(tmp)
            rows = [
                {"job_id": "later-low", "state": "upload_pending", "priority": 0,
                 "created": "2026-12-12T10:00:00+00:00"},
                {"job_id": "later-high", "state": "short_failed", "priority": 5,
                 "created": "2026-12-12T11:00:00+00:00", "short_attempts": 1},
                {"job_id": "older-high", "state": "long_uploaded", "priority": 5,
                 "created": "2026-12-12T09:00:00+00:00"},
            ]
            for row in rows:
                (jobs / f"{row['job_id']}.json").write_text(json.dumps(row), encoding="utf-8")
            with patch("src.pipeline._job_dir", return_value=jobs):
                queued = pipeline._queued_jobs()
                pending = pipeline._pending_job()
            self.assertEqual(["older-high", "later-high", "later-low"],
                             [row["job_id"] for row in queued])
            self.assertEqual("older-high", pending["job_id"])

    def test_job_state_writes_delivery_progress_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = Path(tmp)
            payload = {"job_id": "progress-test", "state": "long_uploaded"}
            with patch("src.pipeline._job_dir", return_value=jobs), \
                 patch("src.pipeline.now", return_value=__import__("datetime").datetime(
                     2026, 12, 12, 12, 0, 0, tzinfo=__import__("datetime").timezone.utc)):
                pipeline._write_job_state(payload)
            saved = json.loads((jobs / "progress-test.json").read_text(encoding="utf-8"))
            self.assertEqual("delivery", saved["progress"]["scope"])
            self.assertEqual("long_uploaded", saved["progress"]["stage"])
            self.assertEqual(90, saved["progress"]["percent"])
            self.assertFalse((jobs / "progress-test.tmp").exists())

    def test_short_pending_at_retry_limit_is_abandoned_on_resume_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = Path(tmp)
            job = {"job_id": "job-3", "state": "short_pending", "short_attempts": 3,
                   "record": {"video_id": "long-id"}}
            (jobs / "job-3.json").write_text(json.dumps(job), encoding="utf-8")
            with patch("src.pipeline._job_dir", return_value=jobs), \
                 patch("src.pipeline.save_video"), \
                 patch("src.pipeline.notify") as notify:
                self.assertIsNone(pipeline._pending_job())
            saved = json.loads((jobs / "job-3.json").read_text(encoding="utf-8"))
            self.assertEqual("complete", saved["state"])
            self.assertEqual("abandoned", saved["record"]["short_status"])
            notify.assert_called_once()

    def test_diagnostics_redact_configured_secrets_and_url_keys(self):
        with patch.dict(os.environ, {"EXAMPLE_API_KEY": "super-secret-value"}, clear=False):
            message = common.redact_secrets(
                "secret=super-secret-value https://api.test/?key=other-secret")
        self.assertNotIn("super-secret-value", message)
        self.assertNotIn("other-secret", message)
        self.assertIn("[REDACTED]", message)

    def test_scene_grade_tracks_emotion_without_paid_dependencies(self):
        suspense = edit.grade_for("hushed, suspenseful")
        wonder = edit.grade_for("awe and discovery")
        self.assertIn("saturation=0.88", suspense)
        self.assertIn("saturation=1.16", wonder)
        self.assertNotEqual(suspense, wonder)

    def test_story_shot_plan_is_deterministic_and_duration_exact(self):
        scene = {"role": "hook", "emotion": "urgent", "narration": "But why? The clue was hidden."}
        first = edit.plan_shots(13.7, fast=8, scene=scene, scene_index=0, scene_count=8)
        self.assertEqual(first, edit.plan_shots(13.7, fast=8, scene=scene,
                                                scene_index=0, scene_count=8))
        self.assertAlmostEqual(13.7, sum(first), places=2)
        self.assertGreater(len(first), 2)

    def test_caption_schedule_wraps_phrases_and_stays_within_scene(self):
        cues = edit.caption_schedule("First clause. Second clause follows, with more detail.", 5.0, 12.0)
        self.assertGreaterEqual(len(cues), 1)
        self.assertAlmostEqual(12.0, cues[0][1])
        self.assertLessEqual(cues[-1][2], 17.0)
        self.assertTrue(all(end > start for _, start, end in cues))
        self.assertTrue(all(len(edit._caption_lines(text).split("\\N")) <= 2
                            for text, _, _ in cues))

    def test_audio_mix_uses_one_program_voice_and_sidechain_copy(self):
        graph = edit._mix_filter([8.0], 30.0)
        self.assertIn("asplit=3[voice_main][voice_sc_music][voice_sc_amb]", graph)
        self.assertIn("[voice_main][music][ambience][impact][opening_riser][s0]amix=inputs=6", graph)
        self.assertEqual(2, graph.count("[voice_main]"))  # split output plus one program-mix input
        self.assertIn("acompressor=threshold=0.12", graph)
        self.assertIn("sidechaincompress=threshold=0.035:ratio=6", graph)

    def test_optional_denoising_is_bounded_and_opt_in(self):
        with patch("src.edit.cfg", return_value={"audio": {"voice_noise_reduction_db": 16}}):
            graph = edit._mix_filter([], 30)
        self.assertIn("afftdn=nr=16:nf=-50:tn=1", graph)

    def test_ffmpeg_loudness_json_is_parsed_from_diagnostic_output(self):
        report = '{"input_i":"-15.2", "input_tp":"-1.4", "input_lra":"6.1", "input_thresh":"-25.0", "target_offset":"0.0"}'
        with patch("src.edit.subprocess.run", return_value=__import__("types").SimpleNamespace(
                returncode=0, stderr="noise\n" + report + "\n")):
            measured = edit._loudnorm_report("mix.wav")
        self.assertAlmostEqual(-15.2, float(measured["input_i"]))
        self.assertAlmostEqual(-1.4, float(measured["input_tp"]))

    def test_mastering_retries_dynamic_normalization_when_linear_pass_misses(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp) / "premix.wav", Path(tmp) / "master.wav"
            source.write_bytes(b"premix")
            measurements = [
                {"input_i": "-20", "input_tp": "-2", "input_lra": "5", "input_thresh": "-30", "target_offset": "0"},
                {"input_i": "-16", "input_tp": "-0.5", "input_lra": "5", "input_thresh": "-25", "target_offset": "0"},
                {"input_i": "-18", "input_tp": "-1.2", "input_lra": "5", "input_thresh": "-27", "target_offset": "0"},
            ]
            def render(command):
                Path(command[-1]).write_bytes(b"rendered")
            with patch("src.edit._loudnorm_report", side_effect=measurements), \
                 patch("src.edit.run", side_effect=render) as run:
                result = edit._normalize_file(source, output, -18, -1, 10)
            self.assertEqual(2, run.call_count)
            self.assertIn("linear=false", " ".join(run.call_args.args[0]))
            self.assertTrue(output.is_file())
            self.assertEqual("-18", result["input_i"])

    def test_story_roles_and_sound_cues_follow_act_changes(self):
        scenes = [{"emotion": "curious", "role": "hook"},
                  {"emotion": "quiet", "role": "setup"},
                  {"emotion": "urgent", "role": "reveal"},
                  {"emotion": "reflective", "role": "resolution"}]
        self.assertEqual("hook", __import__("src.director", fromlist=["scene_role"]).scene_role(0, 4))
        cues = __import__("src.director", fromlist=["sound_cues"]).sound_cues(
            scenes, [0, 10, 30, 50], maximum=2)
        self.assertLessEqual(len(cues), 2)

    def test_visual_hash_detects_matching_image_and_rejects_bad_frame_size(self):
        frame = bytes([i % 256 for i in range(72)])
        self.assertEqual(edit._dhash(frame), edit._dhash(frame))
        with self.assertRaises(ValueError):
            edit._dhash(b"short")

    def test_build_resumes_validated_assets_and_voice_without_regenerating(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            voice = root / "voice.wav"
            voice.write_bytes(b"checkpoint voice")
            asset_path = root / "pexels-p1.jpg"
            asset_path.write_bytes(b"asset")
            asset = {"path": asset_path, "kind": "image", "reused": False,
                     "source": "Pexels", "match_words": {"ancient", "gear"},
                     "match_score": 2, "content_hash": "hash-1"}
            script = {"scenes": [{"title": "A clue", "narration": "Words."}],
                      "hook_text": "THE LOST CLUE", "setting": "Greece",
                      "wiki_terms": [], "sources": []}
            state = {
                "version": pipeline.CHECKPOINT_VERSION,
                "topic": {"topic": "Old gears", "angle": "How they worked", "category": "history"},
                "script": script, "voice": {"durations": [5.0], "engine": "edge"},
                "geometry": {"plans": [[5.0]], "beats": [["A bronze gear turns."]],
                             "queries": [[{"q": "ancient bronze gears", "alt": "old mechanism",
                                           "framing": "detail", "movement": "push_in",
                                           "transition": "cut"}]]},
                "assets": [pipeline._asset_to_json(asset)],
            }
            (root / "audio_report.json").write_text("{}", encoding="utf-8")
            (root / "final.mp4").write_bytes(b"validated render checkpoint")
            pipeline._save_state(root, state)
            with patch("src.pipeline.cfg", return_value={"video": {"min_seconds": 1, "max_seconds": 10,
                                                                       "max_footage_reuse": 1},
                                                          "publishing": {"require_search_linked_fact_check": False}}), \
                 patch("src.pipeline.F.reset"), \
                 patch("src.pipeline.STORY.validate_blueprint", return_value=[]), \
                 patch("src.pipeline.STORY.quality_score", return_value={}), \
                 patch("src.pipeline.F.wiki_pool", return_value=[]), \
                 patch("src.pipeline.S.valid", return_value=[]), \
                 patch("src.pipeline.T.choose_topic") as choose_topic, \
                 patch("src.pipeline.V.build_voice") as build_voice, \
                 patch("src.pipeline.E.assemble") as assemble, \
                 patch("src.pipeline.media_problems", return_value=[]), \
                 patch("src.pipeline.gate", return_value=[]):
                result = pipeline.build_once(root)
            self.assertEqual("Old gears", result[0]["topic"])
            self.assertEqual(5.0, result[6])
            choose_topic.assert_not_called()
            build_voice.assert_not_called()
            assemble.assert_not_called()

    def test_render_retry_reuses_script_and_voice_and_replaces_only_failed_shot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            voice = root / "voice.wav"
            voice.write_bytes(b"checkpoint voice")
            old_path = root / "old-shot.mp4"
            old_path.write_bytes(b"dark shot")
            new_path = root / "replacement.mp4"
            scene = {"title": "A clue", "narration": "Words.", "emotion": "curious"}
            script = {"scenes": [scene], "hook_text": "THE LOST CLUE", "setting": "Greece",
                      "wiki_terms": [], "sources": []}
            old_asset = {"path": old_path, "kind": "video", "reused": False,
                         "source": "Pexels", "asset_id": "old-shot", "match_words": {"clue"},
                         "match_score": 1, "content_hash": "dark-hash"}
            replacement = {"path": new_path, "kind": "video", "reused": False,
                           "source": "Pexels", "asset_id": "replacement", "match_words": {"clue"},
                           "match_score": 1, "content_hash": "new-hash"}
            state = {
                "version": pipeline.CHECKPOINT_VERSION,
                "topic": {"topic": "Old gears", "angle": "How they worked", "category": "history"},
                "script": script,
                "voice": {"durations": [5.0], "engine": "edge"},
                "geometry": {"plans": [[5.0]], "beats": [["A bronze gear turns."]],
                             "queries": [[("bronze gear", "old mechanism")]]},
                "assets": [pipeline._asset_to_json(old_asset)],
            }
            pipeline._save_state(root, state)
            with patch("src.pipeline.cfg", return_value={
                    "video": {"min_seconds": 1, "max_seconds": 10, "max_footage_reuse": 1},
                    "publishing": {"require_search_linked_fact_check": False}}), \
                 patch("src.pipeline.F.reset"), \
                 patch("src.pipeline.F.wiki_pool", return_value=[]), \
                 patch("src.pipeline.F.gather_shot", return_value=replacement) as gather, \
                 patch("src.pipeline.S.write_script") as write_script, \
                 patch("src.pipeline.S.valid") as validate_script, \
                 patch("src.pipeline.V.build_voice") as build_voice, \
                 patch("src.pipeline.STORY.validate_blueprint", return_value=[]), \
                 patch("src.pipeline.STORY.quality_score", return_value={}), \
                 patch("src.pipeline.STORY.validate_timing", return_value=[]), \
                 patch("src.pipeline.E.assemble", return_value=[0.0]) as assemble, \
                 patch("src.pipeline.media_problems", return_value=[]), \
                 patch("src.pipeline.gate", return_value=[]):
                result = pipeline.build_once(root, ["long black section at 2.0s (3.0s)"])
            self.assertEqual("Old gears", result[0]["topic"])
            write_script.assert_not_called()
            validate_script.assert_not_called()
            build_voice.assert_not_called()
            gather.assert_called_once()
            self.assertIn("old-shot", gather.call_args.kwargs["rejected"])
            self.assertTrue(assemble.called)
            self.assertEqual("replacement", pipeline._load_state(root)["assets"][0]["asset_id"])

    def test_near_black_video_candidate_is_discarded_before_accepting_the_next_clip(self):
        footage.reset()
        candidates = [
            ("video", "dark-clip", "https://example.test/dark.mp4", "Pexels", "Titanic ship black water"),
            ("video", "bright-clip", "https://example.test/bright.mp4", "Pexels", "Titanic ship deck"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            used = set()
            def download(url, dest, headers=None):
                Path(dest).write_bytes(url.encode())
                return True
            with patch("src.footage._download", side_effect=download), \
                 patch("src.footage._video_yavg", side_effect=[3.0, 72.0]):
                asset = footage._try(candidates, "Titanic ship black", used, tmp, 1)
            self.assertEqual("bright-clip", asset["asset_id"])
            self.assertFalse((Path(tmp) / "dark-clip.mp4").exists())

    def test_dim_video_candidate_is_brightened_and_accepted(self):
        footage.reset()
        candidates = [("video", "dim-clip", "https://example.test/dim.mp4", "Pexels", "Titanic ship black water")]
        with tempfile.TemporaryDirectory() as tmp:
            def download(url, dest, headers=None):
                Path(dest).write_bytes(url.encode())
                return True
            with patch("src.footage._download", side_effect=download), \
                 patch("src.footage._video_yavg", return_value=12.0), \
                 patch("src.footage._brighten", return_value=True) as bright:
                asset = footage._try(candidates, "Titanic ship black", set(), tmp, 1)
            self.assertEqual("dim-clip", asset["asset_id"])
            bright.assert_called_once()

    def test_invalid_script_retries_with_explicit_word_budget(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch("src.pipeline.cfg", return_value={"video": {"words_min": 1150, "words_max": 1400}}), \
             patch("src.pipeline.F.reset"), \
             patch("src.pipeline.T.choose_topic", return_value={"topic": "A topic", "angle": "A question"}), \
             patch("src.pipeline.S.write_script", return_value={}) as write_script, \
             patch("src.pipeline.S.valid", return_value=["word count 1795"]):
            with self.assertRaisesRegex(RuntimeError, "word count 1795"):
                pipeline.build_once(tmp)
        feedback = write_script.call_args_list[1].kwargs["validation_feedback"]
        self.assertTrue(any("current 1795" in issue and "target 1275" in issue
                            and "hard maximum 1400" in issue
                            for issue in feedback))

    def test_identical_provider_download_is_not_counted_as_distinct_footage(self):
        footage.reset()
        with tempfile.TemporaryDirectory() as tmp:
            used = set()
            first = ("image", "pexels-p1", "https://example.test/a.jpg", "Pexels", "ancient bronze gear")
            second = ("image", "pixabay-p2", "https://example.test/b.jpg", "Pixabay", "ancient bronze gear")

            def download(_url, dest, headers=None):
                Path(dest).write_bytes(b"same exact media bytes")
                return True

            with patch("src.footage._download", side_effect=download):
                result = footage._try([first], "ancient bronze gear", used, tmp, 1)
                duplicate = footage._try([second], "ancient bronze gear", used, tmp, 1)
            self.assertIsNotNone(result)
            self.assertIsNone(duplicate)
            self.assertEqual({"pexels-p1", "pixabay-p2"}, used)
            self.assertFalse((Path(tmp) / "pixabay-p2.jpg").exists())


if __name__ == "__main__":
    unittest.main()


