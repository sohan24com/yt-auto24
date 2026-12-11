import unittest
from unittest.mock import patch

from src import common


class CloudflareFallbackTests(unittest.TestCase):
    def test_cloudflare_uses_workers_ai_and_parses_json(self):
        response = unittest.mock.Mock()
        response.status_code = 200
        response.json.return_value = {
            "choices": [{"message": {"content": '{"ok": true}'}}]
        }
        env_values = {
            "CLOUDFLARE_API_TOKEN": "test-token",
            "CLOUDFLARE_ACCOUNT_ID": "test-account",
        }
        with patch.object(common, "env", side_effect=lambda name, required=True: env_values.get(name, "")), \
             patch.object(common.requests, "post", return_value=response) as post:
            result = common._cloudflare("Return JSON", json_out=True)
        self.assertEqual(result, {"ok": True})
        args, kwargs = post.call_args
        self.assertIn("/accounts/test-account/ai/v1/chat/completions", args[0])
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-token")
        self.assertEqual(kwargs["json"]["model"], "@cf/google/gemma-4-26b-a4b-it")

    def test_deprecated_cloudflare_model_error_code_is_reported_without_body(self):
        response = unittest.mock.Mock()
        response.status_code = 410
        response.json.return_value = {
            "success": False,
            "errors": [{"code": 5028, "message": "model retired; secret value must not leak"}],
        }
        env_values = {"CLOUDFLARE_API_TOKEN": "test-secret", "CLOUDFLARE_ACCOUNT_ID": "test-account"}
        with patch.object(common, "env", side_effect=lambda name, required=True: env_values.get(name, "")), \
             patch.object(common.requests, "post", return_value=response):
            with self.assertRaisesRegex(common.CloudflareUnavailableError, r"HTTP 410 \(code=5028\)") as error:
                common._cloudflare("Return JSON")
        self.assertNotIn("secret value must not leak", str(error.exception))
        self.assertNotIn("test-secret", str(error.exception))

    def test_cloudflare_is_skipped_without_both_secrets(self):
        with patch.object(common, "env", return_value=""):
            with self.assertRaises(common.CloudflareUnavailableError):
                common._cloudflare("prompt")

    def test_cloudflare_follows_gemini_and_groq_for_ordinary_text(self):
        with patch.object(common, "_gemini", side_effect=common.GeminiUnavailableError("gemini quota")), \
             patch.object(common, "_groq", side_effect=common.GroqUnavailableError("groq quota")), \
             patch.object(common, "_cloudflare", return_value={"script": "ok"}) as cf:
            result = common.gemini("prompt")
        self.assertEqual(result, {"script": "ok"})
        cf.assert_called_once()

    def test_grounded_calls_use_search_but_never_ungrounded_providers(self):
        with patch.object(common, "_gemini", side_effect=common.GeminiUnavailableError("gemini quota")), \
             patch.object(common, "_groq", return_value={"sources": ["search result"]}) as groq, \
             patch.object(common, "_cloudflare") as cf, \
             patch.object(common, "_openrouter") as router:
            result = common.gemini("verify claim", grounding=True)
        self.assertEqual(["search result"], result["sources"])
        self.assertTrue(groq.call_args.kwargs["grounding"])
        cf.assert_not_called()
        router.assert_not_called()

    def test_openrouter_uses_free_router_and_parses_json(self):
        response = unittest.mock.Mock()
        response.status_code = 200
        response.json.return_value = {
            "choices": [{"message": {"content": '{"ok": true}'}}]
        }
        with patch.object(common, "env", return_value="test-openrouter-key"), \
             patch.object(common.requests, "post", return_value=response) as post:
            result = common._openrouter("Return JSON", json_out=True)
        self.assertEqual(result, {"ok": True})
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(kwargs["json"]["model"], "openrouter/free")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-openrouter-key")

    def test_openrouter_follows_unavailable_providers(self):
        with patch.object(common, "_gemini", side_effect=common.GeminiUnavailableError("gemini quota")), \
             patch.object(common, "_groq", side_effect=common.GroqUnavailableError("groq quota")), \
             patch.object(common, "_cloudflare", side_effect=common.CloudflareUnavailableError("cloudflare quota")), \
             patch.object(common, "_openrouter", return_value={"script": "ok"}) as router:
            result = common.gemini("prompt")
        self.assertEqual(result, {"script": "ok"})
        router.assert_called_once()


if __name__ == "__main__":
    unittest.main()


class CloudflareAccountFailoverTests(unittest.TestCase):
    def test_rate_limited_account_uses_next_configured_account(self):
        limited = unittest.mock.Mock()
        limited.status_code = 429
        limited.json.return_value = {"errors": [{"code": 1015}]}
        success = unittest.mock.Mock()
        success.status_code = 200
        success.json.return_value = {"choices": [{"message": {"content": '{"ok": true}'}}]}
        env_values = {
            "CLOUDFLARE_API_TOKEN": "token-one",
            "CLOUDFLARE_ACCOUNT_ID": "account-one",
            "CLOUDFLARE_API_TOKEN_2": "token-two",
            "CLOUDFLARE_ACCOUNT_ID_2": "account-two",
        }
        with patch.object(common, "env", side_effect=lambda name, required=True: env_values.get(name, "")), \\
             patch.object(common.requests, "post", side_effect=[limited, success]) as post:
            result = common._cloudflare("Return JSON")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(post.call_count, 2)
        self.assertIn("/accounts/account-one/", post.call_args_list[0].args[0])
        self.assertIn("/accounts/account-two/", post.call_args_list[1].args[0])
        self.assertEqual(post.call_args_list[1].kwargs["headers"]["Authorization"], "Bearer token-two")

    def test_incomplete_and_duplicate_account_pairs_are_ignored(self):
        success = unittest.mock.Mock()
        success.status_code = 200
        success.json.return_value = {"choices": [{"message": {"content": "plain text"}}]}
        env_values = {
            "CLOUDFLARE_API_TOKEN": "same-token",
            "CLOUDFLARE_ACCOUNT_ID": "same-account",
            "CLOUDFLARE_API_TOKEN_2": "same-token",
            "CLOUDFLARE_ACCOUNT_ID_2": "same-account",
            "CLOUDFLARE_API_TOKEN_3": "orphan-token",
            "CLOUDFLARE_ACCOUNT_ID_3": "",
        }
        with patch.object(common, "env", side_effect=lambda name, required=True: env_values.get(name, "")), \\
             patch.object(common.requests, "post", return_value=success) as post:
            self.assertEqual(common._cloudflare("prompt", json_out=False), "plain text")
        post.assert_called_once()
        self.assertIn("/accounts/same-account/", post.call_args.args[0])

    def test_invalid_request_does_not_repeat_same_bad_model_request(self):
        invalid = unittest.mock.Mock()
        invalid.status_code = 400
        invalid.json.return_value = {"errors": [{"code": 1000}]}
        env_values = {
            "CLOUDFLARE_API_TOKEN": "token-one",
            "CLOUDFLARE_API_TOKEN_2": "token-two",
            "CLOUDFLARE_API_TOKEN_3": "",
            "CLOUDFLARE_API_TOKEN_4": "",
            "CLOUDFLARE_ACCOUNT_ID": "account-one",
            "CLOUDFLARE_ACCOUNT_ID_2": "account-two",
            "CLOUDFLARE_ACCOUNT_ID_3": "",
            "CLOUDFLARE_ACCOUNT_ID_4": "",
        }
        with patch.object(common, "env", side_effect=lambda name, required=True: env_values.get(name, "")), \\
             patch.object(common.requests, "post", return_value=invalid) as post:
            with self.assertRaises(common.CloudflareUnavailableError):
                common._cloudflare("prompt")
        post.assert_called_once()




if __name__ == "__main__":
    unittest.main()
