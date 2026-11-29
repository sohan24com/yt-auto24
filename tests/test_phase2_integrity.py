import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from src import evidence, pipeline, quality, script, story, youtube


class EvidenceTests(unittest.TestCase):
    def test_claim_evidence_requires_https_and_links_each_story_section(self):
        claims = [
            {"scene": i, "claim": f"Documented event detail number {i}",
             "evidence": f"A source explains the documented event detail for scene {i}.",
             "source": "Public archive", "source_url": f"https://example.org/source/{i}",
             "confidence": "medium"}
            for i in range(1, 9)
        ]
        search_urls = [claim["source_url"] for claim in claims]
        rows, error = evidence.normalize_evidence({"claims": claims}, 8, search_urls=search_urls)
        self.assertIsNone(error)
        self.assertEqual(8, len(rows))

    def test_model_source_urls_are_rejected_without_search_result_urls(self):
        claims = [
            {"scene": i, "claim": f"Documented event detail number {i}",
             "evidence": f"A source explains the documented event detail for scene {i}.",
             "source": "Public archive", "source_url": f"https://example.org/source/{i}"}
            for i in range(1, 9)
        ]
        rows, error = evidence.normalize_evidence({"claims": claims}, 8)
        self.assertEqual([], rows)
        self.assertTrue(error)

    def test_model_cannot_link_claim_to_unreturned_search_url(self):
        claims = [
            {"scene": i, "claim": f"Documented event detail number {i}",
             "evidence": f"A source explains the documented event detail for scene {i}.",
             "source": "Public archive", "source_url": f"https://invented.example/source/{i}"}
            for i in range(1, 9)
        ]
        returned = [f"https://archive.example/record/{i}" for i in range(1, 9)]
        with patch.object(evidence, "_resolve_search_redirect", return_value=None):
            rows, error = evidence.normalize_evidence({"claims": claims}, 8, search_urls=returned)
        self.assertEqual([], rows)
        self.assertTrue(error)

    def test_search_redirect_wrapper_matches_its_direct_destination(self):
        target = "https://archive.example/record/1"
        wrapped = "https://www.google.com/url?q=https%3A%2F%2Farchive.example%2Frecord%2F1&sa=U"
        claim = {"scene": 1, "claim": "A sufficiently specific factual claim.",
                 "evidence": "A returned search result provides supporting source detail.",
                 "source": "Archive", "source_url": target}
        rows, error = evidence.normalize_evidence({"claims": [claim]}, 1, search_urls=[wrapped])
        self.assertIsNone(error)
        self.assertEqual(target, rows[0]["source_url"])

    def test_http_redirect_from_search_result_is_followed_for_matching(self):
        target = "https://archive.example/record/1"
        claim = {"scene": 1, "claim": "A sufficiently specific factual claim.",
                 "evidence": "A returned search result provides supporting source detail.",
                 "source": "Archive", "source_url": target}
        with patch.object(evidence, "_resolve_search_redirect", return_value=target) as resolve:
            rows, error = evidence.normalize_evidence(
                {"claims": [claim]}, 1, search_urls=["https://example.org/redirect/1"])
        self.assertIsNone(error)
        self.assertEqual(target, rows[0]["source_url"])
        resolve.assert_called_once_with("https://example.org/redirect/1")

    def test_gemini_search_urls_come_only_from_grounding_metadata(self):
        payload = {"candidates": [{
            "content": {"parts": [{"text": '{"source_url":"https://model-invented.example"}'}]},
            "groundingMetadata": {"groundingChunks": [
                {"web": {"uri": "https://archive.example/search-result"}},
                {"web": {"uri": "javascript:alert(1)"}},
            ]},
        }]}
        self.assertEqual(["https://archive.example/search-result"],
                         evidence.gemini_search_urls(payload))

    def test_groq_search_urls_come_only_from_provider_search_or_citation_fields(self):
        payload = {
            "output_text": '{"source_url":"https://model-invented.example"}',
            "output": [
                {"type": "browser_search_call", "results": [
                    {"url": "https://archive.example/search-result"}]},
                {"type": "message", "content": [{"type": "output_text", "text": "answer",
                    "annotations": [{"type": "url_citation", "url_citation": {
                        "url": "https://news.example/article"}}]}]},
            ],
        }
        self.assertEqual(["https://archive.example/search-result", "https://news.example/article"],
                         evidence.groq_search_urls(payload))

    def test_missing_source_links_are_not_verified(self):
        rows, error = evidence.normalize_evidence(
            {"claims": [{"scene": 1, "claim": "This is a material claim",
                         "evidence": "Some supporting explanation is present here.",
                         "source": "Unknown", "source_url": "http://example.org"}]}, 8)
        self.assertEqual([], rows)
        self.assertTrue(error)
        self.assertEqual("not_verified", evidence.evidence_record(rows, error)["status"])

    def test_fact_check_fallback_does_not_claim_success(self):
        scenes = [{"title": f"Scene {i}", "narration": f"Some factual narration {i}"} for i in range(8)]
        with patch.object(script, "gemini", side_effect=RuntimeError("provider unavailable")):
            result = script.fact_check({"scenes": scenes, "sources": []})
        self.assertEqual("not_verified", result["_fact_check"]["status"])
        self.assertIn("not search-verified", script._fact_check_note(result["_fact_check"]))

    def test_fact_check_accepts_structured_linked_evidence(self):
        scenes = [{"title": f"Scene {i}", "narration": f"Some factual narration {i}"} for i in range(8)]
        claims = [
            {"scene": i, "claim": f"Documented event detail number {i}",
             "evidence": f"A source explains the documented event detail for scene {i}.",
             "source": "Public archive", "source_url": f"https://example.org/source/{i}",
             "confidence": "high"}
            for i in range(1, 9)
        ]
        result = {"scenes": scenes, "claims": claims, "changes": [],
                  "_search_urls": [claim["source_url"] for claim in claims]}
        with patch.object(script, "gemini", return_value=result):
            checked = script.fact_check({"scenes": scenes, "sources": []})
        self.assertEqual("search_linked", checked["_fact_check"]["status"])
        self.assertEqual(8, len(checked["_fact_check"]["claims"]))

    def test_fact_check_sends_compact_narration_and_bounds_grounded_output(self):
        scenes = [{"title": f"Scene {i}", "narration": f"Documented narration {i}",
                   "visual_plan": {"description": "x" * 20000}} for i in range(1, 9)]
        claims = [
            {"scene": i, "claim": f"Documented event detail number {i}",
             "evidence": f"A source explains the documented event detail for scene {i}.",
             "source": "Public archive", "source_url": f"https://example.org/source/{i}",
             "confidence": "medium"}
            for i in range(1, 9)
        ]
        with patch.object(script, "gemini", return_value={
                "claims": claims, "changes": [],
                "_search_urls": [claim["source_url"] for claim in claims]}) as provider:
            checked = script.fact_check({"scenes": scenes, "sources": []})
        prompt = provider.call_args.args[0]
        self.assertNotIn("visual_plan", prompt)
        self.assertIn('"narration":"Documented narration 1"', prompt)
        self.assertEqual(4096, provider.call_args.kwargs["max_output_tokens"])
        self.assertEqual(1600, provider.call_args.kwargs["max_completion_tokens"])
        self.assertEqual("search_linked", checked["_fact_check"]["status"])


class QualityTests(unittest.TestCase):
    def test_voice_retry_can_reuse_audio_when_scene_narration_is_unchanged(self):
        previous = {"scenes": [{"narration": "Same words."}, {"narration": "Same outro."}]}
        revised = {"scenes": [{"narration": "Same words."}, {"narration": "Same outro."}]}
        changed = {"scenes": [{"narration": "Revised words."}, {"narration": "Same outro."}]}
        self.assertTrue(pipeline._same_scene_narration(previous, revised))
        self.assertFalse(pipeline._same_scene_narration(previous, changed))

    def test_fact_check_fallback_outro_timing_accepts_twelve_seconds(self):
        blueprint = {"scenes": [{"opens_loop": ["L1"]}, {"opens_loop": []}]}
        self.assertEqual([], story.validate_timing(blueprint, [4.0, 12.09], min_outro=5))

    def test_ass_subtitles_reject_out_of_range_timestamps(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "subs.ass"
            path.write_text("Dialogue: 0,0:00:00.00,0:00:03.00,Main,,0,0,0,,Hello\n" * 8,
                            encoding="utf-8")
            self.assertIn("subtitle event outside video duration", quality.validate_ass(path, 1.5))

    def test_thumbnail_dimensions_are_checked(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "thumb.jpg"
            Image.new("RGB", (1280, 720), "navy").save(path, quality=90)
            self.assertEqual([], quality.validate_thumbnail(path, min_bytes=0))
            Image.new("RGB", (640, 360), "navy").save(path, quality=90)
            self.assertIn("wrong thumbnail dimensions: 640x360", quality.validate_thumbnail(path, min_bytes=0))

    def test_asset_manifest_keeps_license_fields(self):
        rows = evidence.manifest_rows([{"asset_id": "a1", "source": "Pexels",
                                        "source_url": "https://pexels.com/video/1",
                                        "license": "Pexels License",
                                        "license_url": "https://www.pexels.com/license/",
                                        "license_status": "provider_terms"}])
        self.assertEqual("provider_terms", rows[0]["license_status"])
        self.assertEqual("https://www.pexels.com/license/", rows[0]["license_url"])


class UploadIdempotencyTests(unittest.TestCase):
    def test_existing_upload_is_found_by_private_tag(self):
        tag = "yt-auto24-id-20261125-slot-1-long"
        service = Mock()
        service.channels.return_value.list.return_value.execute.return_value = {
            "items": [{"contentDetails": {"relatedPlaylists": {"uploads": "uploads-id"}}}]}
        service.playlistItems.return_value.list.return_value.execute.return_value = {
            "items": [{"snippet": {"publishedAt": "2026-11-25T12:00:00Z"},
                       "contentDetails": {"videoId": "video-123"}}]}
        service.videos.return_value.list.return_value.execute.return_value = {
            "items": [{"id": "video-123", "snippet": {"tags": [tag]}}]}
        with patch.object(youtube, "yt", return_value=service):
            self.assertEqual("video-123", youtube.find_upload_by_tag(tag))

    def test_upload_appends_idempotency_tag_to_metadata(self):
        tag = "yt-auto24-id-20261125-slot-1-long"
        request = Mock()
        request.next_chunk.return_value = (None, {"id": "video-new"})
        service = Mock()
        service.videos.return_value.insert.return_value = request
        with patch.object(youtube, "cfg", return_value={"youtube": {
                 "privacy": "private", "category_id": "27", "synthetic_disclosure": False}}), \
             patch.object(youtube, "yt", return_value=service), \
             patch.object(youtube, "MediaFileUpload", return_value=object()):
            self.assertEqual("video-new", youtube.upload("video.mp4", "Title", "Description",
                                                          ["documentary"], idempotency_tag=tag))
        payload = service.videos.return_value.insert.call_args.kwargs["body"]
        self.assertIn(tag, payload["snippet"]["tags"])


class FfmpegIntegrationTests(unittest.TestCase):
    def test_full_decode_probe_and_audio_scan_accept_valid_render(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("FFmpeg and FFprobe required")
        with tempfile.TemporaryDirectory() as td:
            video = Path(td) / "valid.mp4"
            subprocess.run([
                "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=30",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
                "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", str(video),
            ], check=True, capture_output=True)
            self.assertEqual([], quality.validate_video(video, expected_duration=2,
                                                         min_bytes=0, expected_fps=30, deep=True))


if __name__ == "__main__":
    unittest.main()

