import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from src import topic


class UniversalTopicTests(unittest.TestCase):
    def test_category_picker_excludes_categories_used_by_prior_attempts(self):
        categories = {"history": 1, "science": 1}
        with patch.object(topic, "cfg", return_value={"category_mix": categories}), \
             patch.object(topic, "load_insights", return_value={"weights": {}}), \
             patch.object(topic.random, "choices", side_effect=lambda choices, _weights: [choices[0]]):
            self.assertEqual("history", topic.pick_category())
            self.assertEqual("science", topic.pick_category(exclude=("history",)))
            with self.assertRaisesRegex(RuntimeError, "no positive finite"):
                topic.pick_category(exclude=("history", "science"))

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


    def test_topic_picker_retries_with_new_category_and_passes_rejection_feedback(self):
        valid = {"topic": "How Europa's ocean may work", "angle": "What could exist beneath the ice?",
                 "search_demand": 7, "uniqueness": 8, "evidence_depth": 9}
        with patch.object(topic, "cfg", return_value={"channel": {"niche": "universal"}}), \
             patch.object(topic, "pick_category", side_effect=["history", "space"]) as category, \
             patch.object(topic, "load_videos", return_value=[{"topic": "Voyager mission"}]), \
             patch.object(topic, "load_insights", return_value={}), \
             patch.object(topic, "gemini", side_effect=[
                 {"ideas": [{"topic": "Voyager mission", "angle": "Repeat", "search_demand": 10,
                             "uniqueness": 10, "evidence_depth": 10}]},
                 [valid],
             ]) as provider:
            result = topic.choose_topic()

        self.assertEqual("How Europa's ocean may work", result["topic"])
        self.assertEqual("space", result["category"])
        self.assertEqual([(), ("history",)], [call.kwargs["exclude"] for call in category.call_args_list])
        second_prompt = provider.call_args_list[1].args[0]
        self.assertIn("duplicate_count=1", second_prompt)
        self.assertIn("Address this issue", second_prompt)

    def test_topic_picker_logs_rejection_counts_and_retries_after_bad_shape_and_low_score(self):
        low = {"topic": "A weakly sourced subject", "angle": "A question?", "search_demand": 1,
               "uniqueness": 1, "evidence_depth": 1}
        duplicate = {"topic": "Voyager mission", "angle": "A repeated angle?", "search_demand": 10,
                     "uniqueness": 10, "evidence_depth": 10}
        valid = [{"topic": "The engineering of lunar landers", "angle": "How did they touch down?",
                  "search_demand": 8, "uniqueness": 8, "evidence_depth": 8}]
        output = StringIO()
        with patch.object(topic, "cfg", return_value={"channel": {"niche": "universal"}}), \
             patch.object(topic, "pick_category", side_effect=["history", "science", "engineering"]), \
             patch.object(topic, "load_videos", return_value=[{"topic": "Voyager mission"}]), \
             patch.object(topic, "load_insights", return_value={}), \
             patch.object(topic, "gemini", side_effect=[
                 {"ideas": "not a list"}, {"ideas": [duplicate, low]}, valid,
             ]) as provider, redirect_stdout(output):
            result = topic.choose_topic()

        logs = output.getvalue()
        self.assertEqual("engineering", result["category"])
        self.assertIn("response_shape=object_missing_ideas_list; idea_count=0", logs)
        self.assertIn("idea_count=2; duplicate_count=1; low_score_count=1", logs)
        self.assertNotIn("Voyager mission", logs)
        self.assertIn("low_score_count=1", provider.call_args_list[2].args[0])

    def test_topic_picker_stops_after_four_categories_and_keeps_failure_safe(self):
        rejection = {"ideas": [{"topic": "Voyager mission", "angle": "Repeated", "search_demand": 10,
                                "uniqueness": 10, "evidence_depth": 10}]}
        output = StringIO()
        with patch.object(topic, "cfg", return_value={"channel": {"niche": "universal"}}), \
             patch.object(topic, "pick_category", side_effect=["history", "science", "space", "nature"]) as category, \
             patch.object(topic, "load_videos", return_value=[{"topic": "Voyager mission"}]), \
             patch.object(topic, "load_insights", return_value={}), \
             patch.object(topic, "gemini", side_effect=[rejection] * 4) as provider, \
             redirect_stdout(output):
            with self.assertRaisesRegex(RuntimeError, "after 4 attempts"):
                topic.choose_topic()

        self.assertEqual(4, provider.call_count)
        self.assertEqual(4, category.call_count)
        self.assertIn("topic attempt 4/4 rejected", output.getvalue())


if __name__ == "__main__":
    unittest.main()
