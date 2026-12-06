import unittest
from unittest.mock import patch

from src import footage


class ArchiveSourceTests(unittest.TestCase):
    def test_specific_query_rejects_category_only_asset(self):
        candidate = ("video", "only-ocean", "https://example.test/ocean.mp4", "Pexels", "ocean waves")
        with patch.object(footage, "_download", return_value=True):
            self.assertIsNone(footage._try([candidate], "octopus deep ocean habitat", set(), ".", 1))

    def test_archive_search_runs_before_stock_search(self):
        calls = []
        from tests.hermetic import offline_providers
        with offline_providers(), \
             patch.object(footage, "_archive", side_effect=lambda q: calls.append("archive") or []), \
             patch.object(footage, "_loc_free_to_use", side_effect=lambda q: calls.append("loc") or []), \
             patch.object(footage, "_nasa", return_value=[]), \
             patch.object(footage, "_stock", side_effect=lambda q, photos: calls.append("stock") or []), \
             patch.object(footage, "_context_card", return_value={"source": "generated"}):
            footage.gather_shot("Antikythera mechanism gears", "ancient Greek mechanism", "gear train",
                                 "Antikythera", set(), ".", [], total_shots=1)
        self.assertLess(calls.index("archive"), calls.index("stock"))

    def test_loc_connector_only_returns_topic_matched_records_with_reuse_rights(self):
        records = [
            {"Id": "loc:octopus", "Title": "Octopus deep sea exploration",
             "Description": "An octopus in a deep sea habitat", "Subjects": ["octopus", "ocean"],
             "Set": ["Ocean Life"], "Rights": "No known restrictions.",
             "Preview_url": ["https://tile.loc.gov/octopus.jpg#h=1024&w=800"],
             "Url": "https://www.loc.gov/item/octopus/", "Creators": [{"Name": "A. Photographer"}]},
            {"Id": "loc:unclear", "Title": "Octopus deep sea", "Description": "octopus ocean",
             "Subjects": ["octopus"], "Set": ["Ocean Life"], "Rights": "Copyright status unknown.",
             "Preview_url": ["https://tile.loc.gov/unclear.jpg"],
             "Url": "https://www.loc.gov/item/unclear/"},
            {"Id": "loc:off-topic", "Title": "Historic bridge", "Description": "A bridge",
             "Subjects": ["architecture"], "Set": ["Bridges"], "Rights": "Public domain.",
             "Preview_url": ["https://tile.loc.gov/bridge.jpg"],
             "Url": "https://www.loc.gov/item/bridge/"},
        ]
        response = type("Response", (), {"content": b"catalog", "raise_for_status": lambda self: None,
                                          "json": lambda self: records})()
        with patch.object(footage, "_loc_catalog", None), patch.object(footage, "_loc_cache", {}), \
             patch.object(footage.requests, "get", return_value=response) as get:
            found = footage._loc_free_to_use("octopus deep sea")
        self.assertEqual(1, len(found))
        self.assertEqual("Library of Congress", found[0][3])
        self.assertEqual("https://tile.loc.gov/octopus.jpg", found[0][2])
        self.assertEqual("allowed_attribution", found[0][5]["license_status"])
        self.assertEqual("A. Photographer", found[0][5]["creator"])
        self.assertIn("https://www.loc.gov/free-to-use/", found[0][5]["license_url"])
        self.assertEqual("https://data.labs.loc.gov/free-to-use/metadata.json", get.call_args.args[0])


if __name__ == "__main__":
    unittest.main()

