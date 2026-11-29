import datetime as dt
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from src import pipeline


class PipelineRegressionTests(unittest.TestCase):
    def test_normal_run_reaches_youtube_upload_and_sets_day_before_recording(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkpoint = Path(tmp)
            final = checkpoint / "documentary.mp4"
            thumb = checkpoint / "thumbnail.jpg"
            final.write_bytes(b"validated video")
            thumb.write_bytes(b"validated thumbnail")
            topic = {"topic": "A tested topic", "angle": "A real question", "category": "science"}
            scene = {"title": "The discovery", "narration": "A discovered fact changes the story."}
            script = {"scenes": [scene], "_asset_manifest": [], "_fact_check": {}, "sources": []}
            metadata = {"title": "A Documentary", "title_b": "Another Title",
                        "description": "Description", "tags": ["documentary"]}
            config = {
                "start_date": "2026-11-30", "days": 0, "videos_per_day": 2,
                "shorts": {"enabled": False, "seconds": 50},
                "localization": {"enabled": False},
            }
            lifecycle = []

            def build_once(wd, validation_feedback=None):
                Path(wd).mkdir(parents=True, exist_ok=True)
                (Path(wd) / "shot000.mp4").write_bytes(b"clean shot")
                lifecycle.append("render_complete")
                return topic, script, [scene], [600.0], [0.0], final, 600.0, []

            def find_upload(tag):
                lifecycle.append(("lookup", tag))
                return None

            def grab_frame(_shot, _at, target):
                Path(target).write_bytes(b"frame")

            with ExitStack() as stack:
                stack.enter_context(patch.dict(
                    "os.environ", {"CHECKPOINT_DIR": str(checkpoint), "FORCE": ""}, clear=False))
                stack.enter_context(patch("src.pipeline.TC.detect_media_tools", return_value={"ready": True}))
                stack.enter_context(patch("src.pipeline.TC.software_inventory", return_value=[]))
                stack.enter_context(patch("src.pipeline.cfg", return_value=config))
                stack.enter_context(patch("src.pipeline.now", return_value=dt.datetime(2026, 11, 30, 12, 0, 0)))
                stack.enter_context(patch("src.pipeline._pending_job", return_value=None))
                stack.enter_context(patch("src.pipeline.load_videos", return_value=[]))
                stack.enter_context(patch("src.pipeline._load_state", return_value={"geometry": {"plans": [[600.0]]}}))
                stack.enter_context(patch("src.pipeline._save_state"))
                stack.enter_context(patch("src.pipeline.build_once", side_effect=build_once))
                stack.enter_context(patch("src.pipeline.Y.refresh_yt_client",
                                          side_effect=lambda: lifecycle.append("fresh_youtube_client")))
                stack.enter_context(patch("src.pipeline.S.make_metadata", return_value=metadata))
                stack.enter_context(patch("src.pipeline.STORY.validate_packaging", return_value=[]))
                stack.enter_context(patch("src.pipeline.F.credit_line", return_value=""))
                stack.enter_context(patch("src.pipeline.TH.grab_frame", side_effect=grab_frame))
                stack.enter_context(patch("src.pipeline.TH.generate_thumbnail_package", return_value={
                    "exports": [thumb], "report": {"candidates": [], "selected": []}}))
                stack.enter_context(patch("src.pipeline.quality.validate_thumbnail", return_value=[]))
                stack.enter_context(patch("src.pipeline.D.upload", side_effect=[
                    "drive-video", "drive-manifest", "drive-story", "drive-thumb"]))
                stack.enter_context(patch("src.pipeline._write_job_state"))
                stack.enter_context(patch("src.pipeline.Y.find_upload_by_tag", side_effect=find_upload))
                upload = stack.enter_context(patch("src.pipeline.Y.upload", return_value="youtube-video-id"))
                save_video = stack.enter_context(patch("src.pipeline.save_video"))
                stack.enter_context(patch("src.pipeline.notify"))
                pipeline.main()

            upload.assert_called_once()
            saved_record = save_video.call_args.args[0]
            self.assertEqual("youtube-video-id", saved_record["video_id"])
            self.assertEqual(1, saved_record["day"])
            refreshed = lifecycle.index("fresh_youtube_client")
            lookups = [index for index, event in enumerate(lifecycle)
                       if isinstance(event, tuple) and event[0] == "lookup"]
            self.assertLess(lifecycle.index("render_complete"), refreshed)
            self.assertLess(refreshed, lookups[-1])


if __name__ == "__main__":
    unittest.main()
