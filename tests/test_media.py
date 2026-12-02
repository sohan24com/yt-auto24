import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src import common, edit, footage, google_auth, pipeline, shorts


class PipelineTests(unittest.TestCase):
    def setUp(self):
        # CI jobs can inherit repository secrets. Keep the full unit suite offline
        # unless a test explicitly supplies a dummy key and mocks the request.
        provider_secret_names = (
            [f"GEMINI_API_KEY{suffix}" for suffix in ("", "_2", "_3", "_4", "_5")]
            + [f"GROQ_API_KEY{suffix}" for suffix in ("", "_2")]
            + ["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "OPENROUTER_API_KEY",
               "COHERE_API_KEY"]
        )
        self._provider_env = patch.dict(
            os.environ, {name: "" for name in provider_secret_names}, clear=False
        )
        self._provider_env.start()
        self.addCleanup(self._provider_env.stop)

        # Gemini quota/circuit-breaker state is process-wide in production. Reset
        # it between tests so test order and unrelated failures cannot affect calls.
        common._MODELS = {}
        common._MODEL_CATALOG = None
        common._MODEL_DISCOVERY_FAILED = False
        common._GEMINI_MODEL_COUNTS = {}
        common._GEMINI_MODEL_COUNTS_LOGGED = False
        common._GEMINI_TOTAL_CALLS = 0
        common._GEMINI_LISTMODEL_CALLS = 0
        common._GEMINI_DISABLED_MODELS = set()
        common._GEMINI_DISABLED_PAIRS = set()
        common._GEMINI_429_KEYS_BY_MODEL = {}
        common._GEMINI_KEY_COUNT_LOGGED = False
        common._GEMINI_PAUSED_REASON = ""

        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("FFmpeg and ffprobe are required for media tests")
        self.temp = tempfile.TemporaryDirectory()
        self.wd = Path(self.temp.name)
        self.source = self.wd / "source.mp4"
        subprocess.run([
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=24",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
            "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", str(self.source),
        ], check=True, capture_output=True)

    def tearDown(self):
        self.temp.cleanup()

    def test_assemble_accepts_tuple_shot_decision_and_uses_default_movement(self):
        audio = SimpleNamespace(plan=Mock(return_value=[]), credits=Mock(return_value=[]), diagnostics=[])
        scene = {"emotion": "curious", "visual_plan": {"camera_movement": "pan_left"}}
        with (
            patch("src.edit._shot_is_complete", return_value=False),
            patch("src.edit.render_shot") as render,
            patch("src.edit._source_label", return_value="ILLUSTRATIVE"),
            patch("src.edit.make_ass"),
            patch("src.edit.audio_director.AudioDirector", return_value=audio),
            patch("src.edit.make_music"),
            patch("src.edit.make_ambience"),
            patch("src.edit.make_whoosh"),
            patch("src.edit.make_impact"),
            patch("src.edit.director.sound_cues", return_value=[]),
            patch("src.edit.mix_audio"),
            patch("src.edit.run"),
            patch("src.edit.cfg", return_value={"audio": {}}),
        ):
            edit.assemble(
                [scene], [4.0], [[4.0]], [[{"path": self.source}]],
                self.source, self.wd, self.wd / "final.mp4",
                shot_decisions=[[("search query", "alternate query")]],
            )
        self.assertEqual("push_in", render.call_args.kwargs["movement"])
        self.assertEqual("pan_left", render.call_args.kwargs["camera_movement"])

    def test_ffprobe_accepts_complete_landscape_and_rejects_wrong_duration(self):
        self.assertEqual([], pipeline.media_problems(
            self.source, expected_duration=4.0, min_bytes=0))
        errors = pipeline.media_problems(
            self.source, expected_duration=9.0, min_bytes=0)
        self.assertTrue(any("duration" in error for error in errors))

    @staticmethod
    def _gemini_response(status, payload=None, text=""):
        payload = payload or {}
        return SimpleNamespace(status_code=status, text=text, json=lambda: payload)

    def _gemini_test_env(self):
        stack = ExitStack()
        stack.enter_context(patch.dict(os.environ, {
            "GEMINI_API_KEY": "test-key-1",
            "GEMINI_API_KEY_2": "test-key-2",
            "GEMINI_API_KEY_3": "",
            "GEMINI_API_KEY_4": "",
            "GEMINI_API_KEY_5": "",
        }, clear=False))
        stack.enter_context(patch("src.common._GEMINI_PAUSED_REASON", None))
        return stack

    def test_model_list_only_uses_free_tier_text_models(self):
        common._MODELS = {}
        common._MODEL_CATALOG = None
        common._MODEL_DISCOVERY_FAILED = False
        api_models = {
            "models": [
                {"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-3.1-flash-lite", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-2.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-2.5-pro", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-2-flash", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-2-flash-lite", "supportedGenerationMethods": ["generateContent"]},
            ]
        }
        with (
            patch("src.common.requests.get", return_value=SimpleNamespace(
                json=lambda: api_models, raise_for_status=lambda: None)),
        ):
            models = common._model_list("test-key")
            grounding_models = common._model_list("test-key", grounding=True)
        self.assertEqual([
            "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite"
        ], models)
        self.assertEqual(["gemini-2.5-flash-lite"], grounding_models)
        common._MODELS = {}
        common._MODEL_CATALOG = None
        common._MODEL_DISCOVERY_FAILED = False

    def test_gemini_stops_at_quota_and_falls_back_to_groq(self):
        gemini_quota = self._gemini_response(429, text="quota")
        groq_rejected = self._gemini_response(401, text="invalid key")
        groq_success = SimpleNamespace(
            status_code=200,
            json=lambda: {"choices": [{"message": {"content": '{"ok": true}'}}]},
        )
        with (
            self._gemini_test_env(),
            patch.dict(os.environ, {
                "GROQ_API_KEY": "groq-key-1",
                "GROQ_API_KEY_2": "groq-key-2",
            }, clear=False),
            patch("src.common._model_list", return_value=["gemini-model"]),
            patch("src.common.requests.post", side_effect=[
                gemini_quota, gemini_quota, groq_rejected, groq_success,
            ]) as post,
        ):
            result = common.gemini("test prompt", request_timeout=1, total_timeout=5)
        self.assertEqual({"ok": True}, result)
        self.assertEqual("https://api.groq.com/openai/v1/chat/completions",
                         post.call_args.args[0])
        self.assertEqual("Bearer groq-key-2", post.call_args.kwargs["headers"]["Authorization"])
        self.assertEqual({"type": "json_object"},
                         post.call_args.kwargs["json"]["response_format"])

    def test_groq_429_moves_to_another_model_not_another_same_org_key(self):
        groq_quota = self._gemini_response(429, text="rate limit")
        groq_success = SimpleNamespace(
            status_code=200,
            json=lambda: {"choices": [{"message": {"content": '{"ok": true}'}}]},
        )
        with (
            self._gemini_test_env(),
            patch.dict(os.environ, {
                "GROQ_API_KEY": "groq-key-1",
                "GROQ_API_KEY_2": "groq-key-2",
            }, clear=False),
            patch("src.common._model_list", return_value=["gemini-model"]),
            patch("src.common.requests.post", side_effect=[
                self._gemini_response(429, text="quota"),
                self._gemini_response(429, text="quota"),
                groq_quota, groq_success,
            ]) as post,
        ):
            result = common.gemini("test prompt", request_timeout=1, total_timeout=5)
        self.assertEqual({"ok": True}, result)
        groq_calls = [call for call in post.call_args_list
                      if call.args[0] == "https://api.groq.com/openai/v1/chat/completions"]
        self.assertEqual(2, len(groq_calls))
        self.assertEqual("Bearer groq-key-1", groq_calls[0].kwargs["headers"]["Authorization"])
        self.assertEqual("Bearer groq-key-1", groq_calls[1].kwargs["headers"]["Authorization"])
        self.assertNotEqual(groq_calls[0].kwargs["json"]["model"],
                            groq_calls[1].kwargs["json"]["model"])

    def test_grounded_gemini_failure_uses_groq_browser_search(self):
        with (
            self._gemini_test_env(),
            patch.dict(os.environ, {"GROQ_API_KEY": "groq-key-1"}, clear=False),
            patch("src.common._model_list", return_value=["gemini-model"]),
            patch("src.common.requests.post", return_value=self._gemini_response(400)),
            patch("src.common._groq", return_value={"ok": True}) as groq,
        ):
            result = common.gemini("fact check", grounding=True, request_timeout=1, total_timeout=5)
        self.assertEqual({"ok": True}, result)
        self.assertTrue(groq.call_args.kwargs["grounding"])

    def test_gemini_rotates_to_next_key_on_quota(self):
        with self._gemini_test_env(), \
             patch("src.common._model_list", return_value=["model-a"]), \
             patch("src.common.requests.post", return_value=self._gemini_response(429, text="quota")) as post:
            with self.assertRaises(common.GeminiUnavailableError) as error:
                common.gemini("test prompt", request_timeout=1, total_timeout=5)
        self.assertEqual(2, post.call_count)
        self.assertEqual("test-key-1", post.call_args_list[0].kwargs["params"]["key"])
        self.assertEqual("test-key-2", post.call_args_list[1].kwargs["params"]["key"])
        self.assertIn("HTTP 429 x2", str(error.exception.__cause__))

    def test_gemini_moves_to_next_model_on_capacity_error(self):
        success = {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}
        with self._gemini_test_env(), \
             patch("src.common._model_list", return_value=["model-a", "model-b"]), \
             patch("src.common.requests.post", side_effect=[
                 self._gemini_response(503, text="high demand"),
                 self._gemini_response(503, text="high demand"),
                 self._gemini_response(503, text="high demand"),
                 self._gemini_response(200, success),
             ]) as post, \
             patch("src.common.time.sleep"):
            result = common.gemini("test prompt", request_timeout=1, total_timeout=5)
        self.assertTrue(result["ok"])
        self.assertEqual(4, post.call_count)
        self.assertIn("/model-b:", post.call_args_list[3].args[0])
        self.assertEqual("test-key-1", post.call_args_list[3].kwargs["params"]["key"])

    def test_gemini_exhaustion_is_bounded_and_descriptive(self):
        with self._gemini_test_env(), \
             patch("src.common._model_list", return_value=["model-a", "model-b"]), \
             patch("src.common.requests.post", return_value=self._gemini_response(403, text="free tier unavailable")) as post:
            with self.assertRaises(common.GeminiUnavailableError) as error:
                common.gemini("test prompt", request_timeout=1, total_timeout=5)
        self.assertEqual(1, post.call_count)
        self.assertIn("HTTP 403 x1", str(error.exception.__cause__))
        self.assertIn("project permission or free-tier access", str(error.exception.__cause__))

    def test_footage_candidate_match_metadata_uses_candidate_text(self):
        footage.reset()
        candidate = ("image", "pexels-p123", "https://example.test/a.jpg",
                     "Pexels", "ancient bronze gears")
        def download(_url, dest, headers=None):
            Path(dest).write_bytes(b"sample footage")
            return True
        with patch("src.footage._download", side_effect=download):
            asset = footage._try([candidate], "ancient bronze gears", set(), self.wd, 1)
        self.assertEqual(3, asset["match_score"])
        self.assertTrue({"ancient", "bronze", "gears"}.issubset(asset["match_words"]))

    def test_existing_youtube_token_scopes_remain_compatible(self):
        self.assertNotIn("https://www.googleapis.com/auth/youtube.force-ssl",
                         google_auth.YT_SCOPES)

    def test_script_retry_prompt_includes_validation_feedback(self):
        from src import script
        with patch("src.script.cfg", return_value={
                "video": {"words_min": 100, "words_max": 300},
                "channel": {"tone": "curious"}}), \
             patch("src.script.load_insights", return_value={"lessons": []}), \
             patch("src.script.gemini", return_value={}) as gemini_call:
            script.write_script({"topic": "Test topic", "angle": "A real question"},
                                validation_feedback=["5-second hook too long"])
        prompt = gemini_call.call_args.args[0]
        self.assertIn("5-second hook too long", prompt)
        self.assertIn("target 200 words total", prompt)
        self.assertIn("never exceed 300 words", prompt)
        self.assertIn("Scene 1 must be one standalone sentence of 6-12 words", prompt)

    def test_ffprobe_missing_stream_durations_fall_back_to_container(self):
        output = {
            "format": {"duration": "4.0"},
            "streams": [
                {"codec_type": "video", "width": 1920, "height": 1080, "duration": "N/A"},
                {"codec_type": "audio", "duration": None},
            ],
        }
        with patch("src.pipeline.subprocess.run", return_value=SimpleNamespace(
                returncode=0, stdout=json.dumps(output))):
            self.assertEqual([], pipeline.media_problems(
                self.source, expected_duration=4.0, min_bytes=0))

    def test_short_is_portrait_and_within_duration(self):
        short = self.wd / "short.mp4"
        shorts.make_short(self.source, 0.5, 2.5, short)
        self.assertEqual([], pipeline.media_problems(
            short, expected_duration=2.5, portrait=True, min_bytes=0))

    def test_short_picker_uses_nonfinal_scene(self):
        scenes = [
            {"title": "Opening", "narration": "A quiet setup with enough words to qualify for a short scene."},
            {"title": "The clue", "emotion": "suspenseful",
             "narration": ("But why did the machine stop? The answer hides in a date from 1200 years ago. "
                           "Researchers found a clue that changed what we understood about this ancient device.")},
            {"title": "Final answer", "narration": "The final answer explains everything."},
        ]
        start, duration, index = shorts.choose_moment(scenes, [0, 20, 70], [20, 50, 15], 40)
        self.assertEqual(1, index)
        self.assertGreaterEqual(start, 20)
        self.assertLessEqual(start + duration, 70)

    def test_script_validator_checks_only_the_opening_sentence(self):
        from src import script
        narration = "A clear question appears in the old text today. Why?"
        data = {
            "scenes": [{"narration": narration} for _ in range(9)]
                      + [{"narration": narration + " " + " ".join(["detail"] * 10)}],
            "hook_text": "THE LOST CLUE",
        }
        with patch("src.script.cfg", return_value={"video": {"words_min": 100, "words_max": 300}}):
            self.assertEqual([], script.valid(data))

    def test_script_validator_rejects_scene_1_that_cannot_fit_the_5s_hook(self):
        from src import script
        long_hook = "A clear question appears in the old text today. " + " ".join(["detail"] * 11)
        data = {
            "scenes": [{"narration": long_hook}] + [{"narration": "A clear question appears in the old text today. Why?"} for _ in range(8)]
                      + [{"narration": long_hook}],
            "hook_text": "THE LOST CLUE",
        }
        with patch("src.script.cfg", return_value={"video": {"words_min": 100, "words_max": 300}}):
            self.assertTrue(any(p.startswith("hook narration is") for p in script.valid(data)))

    def test_enforce_budgets_trims_hook_and_long_scenes_deterministically(self):
        from src import script
        sentence = "This sentence has exactly eight words in it."
        data = {"scenes": [{"narration": "Why did this happen? " + sentence * 1},
                           {"narration": " ".join([sentence] * 20)},
                           {"narration": "Short scene stays as is."},
                           {"narration": " ".join([sentence] * 4)}]}
        with patch("src.script.cfg", return_value={"story": {"words_per_second": 2.0,
                   "hook_max_seconds": 5, "max_progression_seconds": 45}}):
            notes = script.enforce_budgets(data)
        self.assertEqual("Why did this happen?", data["scenes"][0]["narration"])
        self.assertLessEqual(len(data["scenes"][1]["narration"].split()), 90)
        self.assertEqual("Short scene stays as is.", data["scenes"][2]["narration"])
        self.assertEqual(4 * 8, len(data["scenes"][3]["narration"].split()))
        self.assertEqual(2, len(notes))

    def test_unmatched_shot_uses_labeled_context_card(self):
        footage.reset()
        with patch("src.footage._stock", return_value=[]), \
             patch("src.footage._nasa", return_value=[]), \
             patch("src.footage._archive", return_value=[]):
            asset = footage.gather_shot(
                "antikythera gears", "ancient bronze mechanism",
                "Researchers examine the damaged bronze fragments.", "Greece ancient period",
                set(), self.wd, [], total_shots=1)
        self.assertTrue(asset["is_context_fallback"])
        self.assertTrue(asset["path"].is_file())
        self.assertEqual("Generated context card", asset["source"])

    def test_timeline_graphic_uses_narrated_dates_and_generated_provenance(self):
        footage.reset()
        beat = "In 1901 the expedition began. By 1912 the archive records its return."
        card = footage._timeline_card(beat, "Polar expedition", self.wd)
        self.assertIsNotNone(card)
        self.assertEqual("original_generated", card["license_status"])
        self.assertTrue(card["path"].is_file())
        self.assertIsNone(footage._timeline_card(
            "An undated discovery changed the debate.", "History", self.wd))

    def test_scene_music_profiles_and_generation(self):
        self.assertEqual("suspense", edit._music_mood("hushed, suspenseful"))
        self.assertEqual("tension", edit._music_mood("urgent danger"))
        out = self.wd / "mood.wav"
        edit.make_music(3.0, out, self.wd,
                        scenes=[{"emotion": "suspenseful"}, {"emotion": "warm and reflective"}],
                        durs=[1.5, 1.5])
        self.assertTrue(out.is_file())
        self.assertGreater(out.stat().st_size, 1000)

    def test_metadata_falls_back_without_gemini_and_keeps_claims_grounded(self):
        from src import script
        topic = {"topic": "The Antikythera Mechanism", "angle": "How ancient gears tracked the stars",
                 "category": "history"}
        scenes = [(0, {"title": "Bronze gears"}), (30, {"title": "The star calendar"})]
        with patch("src.script.gemini", side_effect=RuntimeError("quota exhausted")):
            meta = script.make_metadata(topic, scenes, [], "Generated context cards")
        self.assertEqual(3, len(meta["thumb_texts"]))
        self.assertIn("Antikythera", meta["title"])
        self.assertIn("The Antikythera Mechanism", meta["description"])

    def test_script_validator_rejects_long_hook(self):
        from src import script
        scene = {"narration": " ".join(["word"] * 20)}
        data = {"scenes": [scene] * 10, "hook_text": "THE LOST CLUE"}
        with patch("src.script.cfg", return_value={"video": {"words_min": 100, "words_max": 300}}):
            problems = script.valid(data)
        self.assertTrue(any("hook" in problem for problem in problems))

    def test_subtitle_file_contains_source_labels(self):
        ass = self.wd / "captions.ass"
        scenes = [{"title": "A clue", "narration": "A specific fact changes the story."}]
        edit.make_ass(scenes, [5.0], ass, "THE LOST CLUE",
                      shot_labels=[(0.0, 5.0, "ARCHIVAL CLIP • INTERNET ARCHIVE")])
        text = ass.read_text(encoding="utf-8")
        self.assertIn("THE LOST", text)
        self.assertIn("CLUE", text)
        self.assertIn("ARCHIVAL CLIP", text)


if __name__ == "__main__":
    unittest.main()


