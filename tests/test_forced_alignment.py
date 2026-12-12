import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from src import voice


class ForcedAlignmentTests(unittest.TestCase):
    def tearDown(self):
        voice._WHISPERX_ALIGNERS.clear()

    def test_whisperx_aligns_supplied_transcript_and_caches_word_times(self):
        fake = types.ModuleType("whisperx")
        fake.load_align_model = lambda language_code, device: ("align-model", {"language": language_code})
        fake.load_audio = lambda path: [0.0] * 32000
        fake.align = lambda segments, model, metadata, audio, device, return_char_alignments=False: {
            "segments": [{"words": [
                {"word": "Hello", "start": 0.1, "end": 0.4},
                {"word": "world.", "start": 0.5, "end": 0.9},
            ]}]
        }
        with tempfile.TemporaryDirectory() as root:
            audio = Path(root) / "voice.wav"
            audio.write_bytes(b"fake audio")
            cache = Path(root) / "words.json"
            with patch.dict(os.environ, {"YT_AUTO24_FORCED_ALIGNMENT": "1",
                                         "YT_AUTO24_FORCED_ALIGNMENT_LANGUAGE": "en"}):
                with patch.dict(sys.modules, {"whisperx": fake}):
                    rows = voice._forced_align_boundaries(audio, "Hello world.", cache)
            self.assertEqual(rows, [(0.1, 0.4, "Hello"), (0.5, 0.9, "world.")])
            self.assertEqual(json.loads(cache.read_text()), [list(row) for row in rows])
            # A second call uses the saved alignment and does not need to import the model.
            with patch.dict(os.environ, {"YT_AUTO24_FORCED_ALIGNMENT": "1"}):
                cached = voice._forced_align_boundaries(audio, "Hello world.", cache)
            self.assertEqual(cached, [list(row) for row in rows])

    def test_forced_alignment_is_opt_in(self):
        with patch.dict(os.environ, {"YT_AUTO24_FORCED_ALIGNMENT": "0"}):
            self.assertIsNone(voice._forced_align_boundaries("missing.wav", "hello"))


if __name__ == "__main__":
    unittest.main()
