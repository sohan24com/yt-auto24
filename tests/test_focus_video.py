import unittest

from src import focus


class FocusVideoTests(unittest.TestCase):
    def test_selected_real_video_can_receive_subject_focus(self):
        flat = [{"kind": "image", "path": "a.jpg"},
                {"kind": "image", "path": "b.jpg"},
                {"kind": "image", "path": "c.jpg"},
                {"kind": "video", "path": "d.mp4", "is_illustration": False,
                 "is_context_fallback": False, "reused": False},
                {"kind": "image", "path": "e.jpg"}]
        self.assertIn(3, focus.choose(flat, 10))


if __name__ == "__main__":
    unittest.main()
