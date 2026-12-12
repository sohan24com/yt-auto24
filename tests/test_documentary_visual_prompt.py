import unittest
from unittest.mock import patch

from src.script import shot_queries


class DocumentaryVisualPromptTests(unittest.TestCase):
    def test_shot_prompt_does_not_request_character_identity_continuity(self):
        response = {"shots": [{
            "i": 0, "q": "ancient harbor", "alt": "old ships", "real": "",
            "draw": "A wide view of an ancient harbor.",
            "character": "A recurring fictional sailor with a red coat",
        }]}
        scenes = [{"title": "The Harbor", "visuals": ["ancient harbor"], "visual_plan": {}}]
        with patch("src.script.gemini", return_value=response) as model:
            rows = shot_queries({"topic": "Ancient trade"}, {"setting": "Mediterranean"}, scenes,
                                [["Ships enter the harbor"]])
        prompt = model.call_args.args[0]
        self.assertNotIn('"character"', prompt)
        self.assertNotIn("stable appearance sheet", prompt)
        self.assertEqual(rows[0][0][3], "A wide view of an ancient harbor.")


if __name__ == "__main__":
    unittest.main()
