import os
import unittest
from unittest.mock import patch

from src import pipeline


class ManualTopicInputTests(unittest.TestCase):
    def test_blank_topic_uses_automatic_selection(self):
        with patch.dict(os.environ, {"DOCUMENTARY_TOPIC": "   "}):
            self.assertIsNone(pipeline._requested_topic())

    def test_manual_topic_is_trimmed(self):
        with patch.dict(os.environ, {"DOCUMENTARY_TOPIC": "  The Great Barrier Reef  "}):
            self.assertEqual("The Great Barrier Reef", pipeline._requested_topic())

    def test_topic_over_240_characters_is_rejected(self):
        with patch.dict(os.environ, {"DOCUMENTARY_TOPIC": "x" * 241}):
            with self.assertRaisesRegex(ValueError, "240 characters"):
                pipeline._requested_topic()


if __name__ == "__main__":
    unittest.main()
