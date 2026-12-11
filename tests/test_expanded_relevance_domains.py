import unittest

from src import relevance


class ExpandedRelevanceDomainTests(unittest.TestCase):
    def test_unmentioned_industrial_subject_is_vetoed(self):
        self.assertEqual(
            relevance.vetoed("nuclear fuel containers and reactor equipment", "Boston molasses flood"),
            {"industrial"},
        )

    def test_unmentioned_courtroom_is_vetoed(self):
        self.assertEqual(
            relevance.vetoed("courtroom judge and jury", "historic city flood"),
            {"legal"},
        )

    def test_relevant_vehicle_context_is_not_vetoed(self):
        self.assertEqual(
            relevance.vetoed("steam train locomotive", "railway train locomotive history"),
            set(),
        )

    def test_relevant_industrial_context_is_not_vetoed(self):
        self.assertEqual(
            relevance.vetoed("factory steel furnace", "industrial factory steel furnace history"),
            set(),
        )


if __name__ == "__main__":
    unittest.main()
