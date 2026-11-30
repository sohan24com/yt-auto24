import tempfile
import unittest
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src import common, voice


class GroundedFallbackTests(unittest.TestCase):
    def test_gemini_grounding_urls_are_attached_from_search_metadata(self):
        response = unittest.mock.Mock()
        response.status_code = 200
        response.json.return_value = {"candidates": [{
            "content": {"parts": [{"text": '{"claims":[]}'}]},
            "groundingMetadata": {"groundingChunks": [
                {"web": {"uri": "https://search-returned.example/article"}}]},
        }]}
        with patch.object(common, "env", side_effect=lambda name, required=True:
                          "test-gemini-key" if name == "GEMINI_API_KEY" else ""), \
             patch.object(common, "_model_list", return_value=["test-grounding-search-model"]), \
             patch.object(common.requests, "post", return_value=response):
            result = common._gemini("Check claims", grounding=True)
        self.assertEqual(["https://search-returned.example/article"], result["_search_urls"])

    def test_groq_browser_search_fallback_is_used_after_gemini(self):
        with patch.object(common, "_gemini", side_effect=common.GeminiUnavailableError("Gemini quota")), \
             patch.object(common, "_groq", return_value={"scenes": [], "sources": ["source"]}) as groq, \
             patch.object(common, "_cloudflare") as cloudflare, \
             patch.object(common, "_openrouter") as openrouter:
            result = common.gemini("verify claims", grounding=True)
        self.assertEqual(result["sources"], ["source"])
        self.assertTrue(groq.call_args.kwargs["grounding"])
        cloudflare.assert_not_called()
        openrouter.assert_not_called()

    def test_groq_grounded_request_uses_responses_browser_search(self):
        response = unittest.mock.Mock()
        response.status_code = 200
        response.json.return_value = {
            "output_text": '{"scenes": [], "sources": ["https://model-invented.example"]}',
            "output": [{"type": "browser_search_call", "results": [
                {"url": "https://search-returned.example/article"}]}],
        }
        env_values = {"GROQ_API_KEY": "test-key", "GROQ_API_KEY_2": ""}
        with patch.object(common, "env", side_effect=lambda name, required=True: env_values.get(name, "")), \
             patch.object(common.requests, "post", return_value=response) as post:
            result = common._groq("Return JSON", grounding=True, max_completion_tokens=1600)
        self.assertEqual(result["sources"], ["https://model-invented.example"])
        self.assertEqual(result["_search_urls"], ["https://search-returned.example/article"])
        self.assertTrue(post.call_args.args[0].endswith("/responses"))
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], "openai/gpt-oss-20b")
        self.assertEqual(payload["tools"], [{"type": "browser_search"}])
        self.assertEqual(payload["tool_choice"], "required")
        self.assertEqual(payload["max_output_tokens"], 1600)
        self.assertEqual(payload["input"], "Return JSON")
        self.assertNotIn("response_format", payload)


class OfflineVoiceFallbackTests(unittest.TestCase):
    def test_edge_tts_retries_transient_failures_without_logging_exception_text(self):
        class Communicate:
            def __init__(self, *args, **kwargs):
                pass

            async def save(self, path):
                Path(path).write_bytes(b"x" * 3000)

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "edge.mp3"
            config = {"video": {"voice": "en-US-AriaNeural", "rate": "+0"}}
            attempts = []

            def run_attempt(coro):
                attempts.append(1)
                if len(attempts) < 3:
                    coro.close()
                    raise RuntimeError("secret-token")
                try:
                    coro.send(None)
                except StopIteration:
                    return None

            with patch.dict(sys.modules, {"edge_tts": SimpleNamespace(Communicate=Communicate)}), \
                 patch.object(voice, "cfg", return_value=config), \
                 patch.object(voice.asyncio, "run", side_effect=run_attempt) as run, \
                 patch.object(voice.time, "sleep") as sleep, \
                 patch("builtins.print") as log:
                voice._edge("A short narration", output, "calm")
            self.assertEqual(3, run.call_count)
            self.assertEqual(2, sleep.call_count)
            self.assertNotIn("secret-token", " ".join(str(call) for call in log.call_args_list))

    def test_natural_voice_unavailable_fails_without_espeak_fallback(self):
        scenes = [{"narration": "A short narration.", "emotion": "calm"}]
        cfg = {"video": {"gemini_tts": True, "rate": "+0"}}
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(voice, "cfg", return_value=cfg), \
                 patch.object(voice, "env", side_effect=lambda name, required=False: "test-key" if name == "GEMINI_API_KEY" else ""), \
                 patch.object(voice, "_gemini", return_value=False), \
                 patch.object(voice, "_edge", side_effect=RuntimeError("network unavailable")), \
                 patch.object(voice, "_espeak") as espeak, \
                 patch.object(voice, "_to_wav"), \
                 patch.object(voice, "probe", return_value=1.25), \
                 patch.object(voice.subprocess, "run") as ffmpeg:
                with self.assertRaisesRegex(RuntimeError, "no voice engine worked"):
                    voice.build_voice(scenes, tmp)
        espeak.assert_not_called()
        ffmpeg.assert_not_called()


if __name__ == "__main__":
    unittest.main()

