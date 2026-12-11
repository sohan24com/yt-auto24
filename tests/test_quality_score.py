import unittest

from src.quality_score import score_documentary


class DocumentaryQualityScoreTests(unittest.TestCase):
    def test_missing_evidence_scores_zero_and_is_blocker(self):
        report = score_documentary(script={"scenes": [{"narration": "A fact."}]})
        self.assertEqual(0, report["dimensions"]["evidence"])
        self.assertTrue(any("evidence" in item for item in report["hard_blockers"]))
        self.assertFalse(report["publishable_by_score_alone"])

    def test_good_evidence_and_assets_raise_relevant_dimensions(self):
        script = {
            "_fact_check": {"status": "search_linked", "source_count": 4,
                            "claims": [{"claim": "A sourced claim"}]},
            "scenes": [{"narration": "Scene one."} for _ in range(12)],
            "open_loops": [{"id": "L1"}],
        }
        assets = [{
            "license_status": "allowed_public_domain", "source_url": "https://example.org/photo",
            "license": "Public domain", "match_score": 3,
        }]
        report = score_documentary(
            script=script, asset_manifest=assets, reuse=0.1, duration=600,
            duration_range=(540, 720), audio_review={"input_i": -14.0, "input_tp": -1.0},
            captions_ok=True,
        )
        self.assertEqual(100, report["dimensions"]["evidence"])
        self.assertEqual(100, report["dimensions"]["visuals_and_rights"])
        self.assertGreater(report["score"], 80)

    def test_unlicensed_or_unmatched_asset_is_a_hard_blocker(self):
        report = score_documentary(
            script={"_fact_check": {"status": "search_linked", "source_count": 3,
                                    "claims": [{"claim": "Sourced claim"}]}},
            asset_manifest=[{"asset_id": "bad", "license_status": "unknown",
                             "source_url": "", "match_score": 0}],
        )
        self.assertTrue(any("assets" in item for item in report["hard_blockers"]))


if __name__ == "__main__":
    unittest.main()
