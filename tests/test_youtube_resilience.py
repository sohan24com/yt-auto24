import unittest
from unittest.mock import Mock, patch

from src import youtube


class YouTubeResilienceTests(unittest.TestCase):
    def test_refresh_builds_new_youtube_service(self):
        stale, fresh = object(), object()
        credentials = object()
        with patch.object(youtube, "_yt", stale), \
             patch.object(youtube, "creds", return_value=credentials), \
             patch.object(youtube, "build", return_value=fresh) as build:
            self.assertIs(fresh, youtube.refresh_yt_client())
        build.assert_called_once_with("youtube", "v3", credentials=credentials, cache_discovery=False)

    def test_readonly_upload_playlist_lookup_rebuilds_client_and_retries_broken_pipe(self):
        stale, fresh = Mock(), Mock()
        stale.channels.return_value.list.return_value.execute.side_effect = BrokenPipeError("stale socket")
        fresh.channels.return_value.list.return_value.execute.return_value = {
            "items": [{"contentDetails": {"relatedPlaylists": {"uploads": "uploads-id"}}}]}
        fresh.playlistItems.return_value.list.return_value.execute.return_value = {"items": []}
        current = {"client": stale}

        def refresh():
            current["client"] = fresh
            return fresh

        with patch.object(youtube, "yt", side_effect=lambda: current["client"]), \
             patch.object(youtube, "refresh_yt_client", side_effect=refresh) as refresh_client, \
             patch.object(youtube.time, "sleep") as sleep:
            self.assertIsNone(youtube.find_upload_by_tag("yt-auto24-id-20261130-slot-1-long"))

        refresh_client.assert_called_once_with()
        sleep.assert_called_once_with(1)
        fresh.channels.return_value.list.return_value.execute.assert_called_once_with()
        fresh.playlistItems.return_value.list.return_value.execute.assert_called_once_with()

    def test_upload_checks_idempotency_tag_after_connection_error_before_retry(self):
        tag = "yt-auto24-id-20261130-slot-1-long"
        events = []
        request = Mock()

        def fail_upload():
            events.append("upload attempt")
            raise BrokenPipeError("upload socket")

        request.next_chunk.side_effect = fail_upload
        service = Mock()
        service.videos.return_value.insert.return_value = request

        def find(tag_value):
            events.append("tag lookup")
            return "already-uploaded-video"

        with patch.object(youtube, "cfg", return_value={"youtube": {
                 "privacy": "private", "category_id": "27", "synthetic_disclosure": False}}), \
             patch.object(youtube, "yt", return_value=service), \
             patch.object(youtube, "find_upload_by_tag", side_effect=find) as lookup, \
             patch.object(youtube, "MediaFileUpload", return_value=object()), \
             patch.object(youtube.time, "sleep") as sleep:
            result = youtube.upload("video.mp4", "Title", "Description", [], idempotency_tag=tag)

        self.assertEqual("already-uploaded-video", result)
        self.assertEqual(["upload attempt", "tag lookup"], events)
        self.assertEqual(1, request.next_chunk.call_count)
        lookup.assert_called_once_with(tag)
        sleep.assert_not_called()

    def test_upload_retries_only_after_idempotency_tag_was_checked(self):
        tag = "yt-auto24-id-20261130-slot-1-long"
        events = []
        request = Mock()

        def next_chunk():
            events.append("upload attempt")
            if len([event for event in events if event == "upload attempt"]) == 1:
                raise BrokenPipeError("temporary upload socket")
            return None, {"id": "video-after-retry"}

        request.next_chunk.side_effect = next_chunk
        service = Mock()
        service.videos.return_value.insert.return_value = request

        def find(tag_value):
            events.append("tag lookup")
            return None

        with patch.object(youtube, "cfg", return_value={"youtube": {
                 "privacy": "private", "category_id": "27", "synthetic_disclosure": False}}), \
             patch.object(youtube, "yt", return_value=service), \
             patch.object(youtube, "find_upload_by_tag", side_effect=find), \
             patch.object(youtube, "MediaFileUpload", return_value=object()), \
             patch.object(youtube.time, "sleep", side_effect=lambda _delay: events.append("backoff")):
            result = youtube.upload("video.mp4", "Title", "Description", [], idempotency_tag=tag)

        self.assertEqual("video-after-retry", result)
        self.assertEqual(["upload attempt", "tag lookup", "backoff", "upload attempt"], events)
        self.assertEqual(2, request.next_chunk.call_count)


if __name__ == "__main__":
    unittest.main()

