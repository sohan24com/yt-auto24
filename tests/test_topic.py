import unittest
from unittest.mock import patch

from src import topic


class UniversalTopicTests(unittest.TestCase):
    def test_category_picker_keeps_new_categories_when_analytics_has_legacy_weights(self):
        categories = {"history": 1, "wildlife": 1, "technology": 1}
        with patch.object(topic, "cfg", return_value={"category_mix": categories}), \
             patch.object(topic, "load_insights", return_value={"weights": {"history": 0.2, "mystery": 0.8}}), \
             patch.object(topic.random, "choices", return_value=["wildlife"]) as choices:
            self.assertEqual("wildlife", topic.pick_category())
        self.assertEqual(list(categories), choices.call_args.args[0])
        self.assertEqual(3, len(choices.call_args.args[1]))

    def test_topic_picker_avoids_near_duplicate_and_asks_for_universal_9_to_12_minute_topics(self):
        ideas = {"ideas": [
            {"topic": "Blue whales migration", "angle": "Repeated topic", "search_demand": 10,
             "uniqueness": 10, "evidence_depth": 10},
            {"topic": "Blue whale migration routes", "angle": "Near repeat", "search_demand": 9,
             "uniqueness": 9, "evidence_depth": 9},
            {"topic": "How octopuses solve problems", "angle": "What makes their intelligence unusual?",
             "search_demand": 7, "uniqueness": 8, "evidence_depth": 9},
        ]}
        with patch.object(topic, "cfg", return_value={"channel": {"niche": "universal",
                                                                    "tone": "evidence led"}}), \
             patch.object(topic, "pick_category", return_value="wildlife"), \
             patch.object(topic, "load_videos", return_value=[{"topic": "Blue whales migrating"}]), \
             patch.object(topic, "load_insights", return_value={"lessons": [], "weights": {}}), \
             patch.object(topic, "gemini", return_value=ideas) as provider:
            result = topic.choose_topic()
        self.assertEqual("How octopuses solve problems", result["topic"])
        self.assertEqual("wildlife", result["category"])
        prompt = provider.call_args.args[0]
        self.assertIn("9-12 minute documentary", prompt)
        self.assertIn("Do not default to mystery, history or war", prompt)

    def test_topic_picker_fails_closed_when_every_candidate_repeats(self):
        with patch.object(topic, "cfg", return_value={"channel": {"niche": "universal"}}), \
             patch.object(topic, "pick_category", return_value="space"), \
             patch.object(topic, "load_videos", return_value=[{"topic": "Voyager mission"}]), \
             patch.object(topic, "load_insights", return_value={}), \
             patch.object(topic, "gemini", return_value={"ideas": [
                 {"topic": "Voyager mission", "angle": "A question", "search_demand": 9,
                  "uniqueness": 9, "evidence_depth": 9}
             ]}):
            with self.assertRaisesRegex(RuntimeError, "non-duplicate"):
                topic.choose_topic()


if __name__ == "__main__":
    unittest.main()

