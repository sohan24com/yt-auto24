import unittest
from unittest.mock import patch

from src import script as S, wiki_evidence as W
from src.evidence import normalize_evidence

ARTICLE = ("The Halifax Explosion occurred on the morning of 6 December 1917 in Halifax, Nova Scotia. "
           "The French cargo ship SS Mont-Blanc, laden with high explosives, collided with the Norwegian vessel SS Imo in the harbour. "
           "About 2,000 people were killed by the blast, debris, fires, or collapsed buildings. "
           "Around 9,000 others were injured.")


class FakeResp:
    def __init__(self, data):
        self._d = data
    def raise_for_status(self):
        pass
    def json(self):
        return self._d


def fake_get(url, params=None, headers=None, timeout=None):
    if params.get("list") == "search":
        return FakeResp({"query": {"search": [{"title": "Halifax Explosion"}]}})
    return FakeResp({"query": {"pages": [{"title": "Halifax Explosion", "extract": ARTICLE}]}})


def script(narr_by_scene):
    return {"title": "The Halifax Explosion", "wiki_terms": [], "scenes": [{"narration": n} for n in narr_by_scene]}


class MatchTests(unittest.TestCase):
    def test_agreeing_sentence_matches(self):
        m = W.match("About 2,000 people were killed by the blast and collapsed buildings in Halifax.", W._sentences(ARTICLE))
        self.assertIsNotNone(m)
        self.assertIn("2,000", m[1])

    def test_wrong_number_is_rejected(self):
        self.assertIsNone(W.match("About 5,000 people were killed by the blast, debris, fires, or collapsed buildings.", W._sentences(ARTICLE)))

    def test_unrelated_sentence_is_rejected(self):
        self.assertIsNone(W.match("The captain loved sailing across the warm Pacific every single summer.", W._sentences(ARTICLE)))


class CollectTests(unittest.TestCase):
    NARR = ["The French cargo ship Mont-Blanc, laden with high explosives, collided with the Norwegian vessel Imo in the harbour.",
            "About 2,000 people were killed by the blast, debris, fires, or collapsed buildings.",
            "Around 9,000 others were injured in the city that morning."]

    def test_rows_pass_the_real_evidence_validator(self):
        with patch("src.wiki_evidence.requests.get", side_effect=fake_get):
            found = W.collect(script(self.NARR), ["The Halifax Explosion"])
        self.assertEqual({r["scene"] for r in found["claims"]}, {1, 2, 3})
        rows, reason = normalize_evidence(found, 3, search_urls=found["_search_urls"])
        self.assertEqual(len(rows), 3, reason)
        self.assertTrue(all(r["source_url"].startswith("https://en.wikipedia.org/wiki/") for r in rows))

    def test_nothing_is_invented_when_search_finds_nothing(self):
        def empty(url, params=None, headers=None, timeout=None):
            return FakeResp({"query": {"search": []}})
        with patch("src.wiki_evidence.requests.get", side_effect=empty):
            found = W.collect(script(self.NARR), ["x"])
        self.assertEqual(found["claims"], [])

    def test_network_errors_are_swallowed(self):
        with patch("src.wiki_evidence.requests.get", side_effect=OSError("down")):
            self.assertEqual(W.collect(script(self.NARR), ["x"])["claims"], [])


class FactCheckFallbackTests(unittest.TestCase):
    def test_quota_failure_falls_back_to_wikipedia_and_passes_the_gate(self):
        narr = [f"{CollectTests.NARR[i % 3]}" for i in range(8)]
        sc = script(narr)
        with patch("src.script.gemini", side_effect=RuntimeError("quota")), \
             patch("src.wiki_evidence.requests.get", side_effect=fake_get):
            out = S.fact_check(sc)
        self.assertEqual(out["_fact_check"]["status"], "search_linked")
        self.assertTrue(out["sources"])

    def test_still_held_when_wikipedia_covers_too_few_scenes(self):
        sc = script(["Totally unrelated words about gardening and tulips in the spring season."] * 8)
        with patch("src.script.gemini", side_effect=RuntimeError("quota")), \
             patch("src.wiki_evidence.requests.get", side_effect=fake_get):
            out = S.fact_check(sc)
        self.assertEqual(out["_fact_check"]["status"], "not_verified")

    def test_wikipedia_fallback_reuses_short_verified_claim_for_missing_opening(self):
        sc = script(["An unsupported dramatic hook."] + [CollectTests.NARR[0]] * 8)
        sc["title_promise"] = "The harbor historical mystery"
        url = "https://en.wikipedia.org/wiki/Halifax_Explosion"
        claims = [{"scene": 2, "claim": "The collision caused a huge explosion.",
                   "evidence": "The source records the collision and resulting explosion.",
                   "source": "Wikipedia: Halifax Explosion", "source_url": url,
                   "confidence": "high"}]
        claims.extend({"scene": n, "claim": f"The record describes an important documented event {n}.",
                       "evidence": "The source records this historical event.",
                       "source": "Wikipedia: Halifax Explosion", "source_url": url,
                       "confidence": "high"} for n in range(3, 10))
        with patch("src.script.gemini", side_effect=RuntimeError("quota")), \
             patch("src.wiki_evidence.collect", return_value={
                 "claims": claims, "_search_urls": [url]}):
            out = S.fact_check(sc)
        self.assertEqual(out["_fact_check"]["status"], "search_linked")
        self.assertEqual(1, out["_fact_check"]["claims"][-1]["scene"])
        self.assertEqual(claims[0]["claim"], out["scenes"][0]["narration"])
        self.assertEqual(claims[0]["claim"], out["title_promise"])



if __name__ == "__main__":
    unittest.main()


class CoverageTests(unittest.TestCase):
    def test_names_match_dramatic_paraphrase_and_scene_search_adds_articles(self):
        imo = ("SS Imo was a Norwegian steamship that collided with the French munitions ship SS Mont-Blanc in Halifax harbour. "
               "Imo had been chartered to carry relief supplies for Belgium.")
        def get(url, params=None, headers=None, timeout=None):
            q = params.get("srsearch", "") + params.get("titles", "")
            if params.get("list") == "search":
                return FakeResp({"query": {"search": [{"title": "SS Imo" if "Imo" in q else "Halifax Explosion"}]}})
            title = params["titles"]
            return FakeResp({"query": {"pages": [{"title": title, "extract": imo if title == "SS Imo" else ARTICLE}]}})
        sc = script(["The Norwegian steamship Imo rammed the French ship Mont-Blanc inside the crowded harbour that morning.",
                     "About 2,000 people were killed by the blast, debris, fires, or collapsed buildings."])
        with patch("src.wiki_evidence.requests.get", side_effect=get):
            found = W.collect(sc, ["The Halifax Explosion"])
        self.assertEqual({r["scene"] for r in found["claims"]}, {1, 2})

    def test_small_numbers_may_be_written_differently_but_years_may_not(self):
        src = W._sentences("The Halifax Explosion occurred on the morning of 6 December 1917 in Halifax, Nova Scotia.")
        self.assertIsNotNone(W.match("On December 6 1917 the Halifax Explosion occurred on that morning in Nova Scotia.", src))
        self.assertIsNone(W.match("On December 6 1927 the Halifax Explosion occurred on that morning in Nova Scotia.", src))


REAL = ("On the morning of 6 December 1917, the French cargo ship SS Mont-Blanc, laden with high explosives, collided with the "
        "Norwegian vessel SS Imo in the Narrows of Halifax Harbour. "
        "Mont-Blanc was carrying 2,300 tonnes of picric acid, 200 tonnes of TNT, 10 tonnes of guncotton and 35 tonnes of benzol. "
        "A fire on board Mont-Blanc ignited the cargo and the ship exploded about twenty minutes later at 9:04 am. "
        "The blast was the largest human-made explosion before the atomic bomb. "
        "A tsunami wave rose about 18 metres above the high-water mark on the Halifax shore. "
        "Vince Coleman, a railway dispatcher, sent a telegraph warning to stop incoming trains and died at his post. "
        "Halifax was a major port and Halifax grew during the war. The harbour of Halifax served convoys. "
        "Halifax received relief from Boston, and Halifax rebuilt the Richmond district. Halifax is the capital of Nova Scotia.")


class DramaticNarrationTests(unittest.TestCase):
    def _m(self, claim):
        s = W._sentences(REAL)
        return W.match(claim, s, W.common_words(s))

    def test_dramatic_paraphrases_match(self):
        for claim in (
                "Smoke poured from the Mont-Blanc, its holds packed with picric acid, TNT and benzol, as the crew fled the burning ship.",
                "Railway dispatcher Vince Coleman stayed at his telegraph key and warned the incoming trains before the blast killed him.",
                "At 9:04 that morning the Mont-Blanc finally exploded, twenty minutes after the fire began.",
                "A towering tsunami wave surged across the shore, rising eighteen metres above the high-water mark."):
            self.assertIsNotNone(self._m(claim), claim)

    def test_topic_words_alone_do_not_count(self):
        self.assertIsNone(self._m("Halifax was a bustling port city whose harbour welcomed convoys and relief from Boston."))
        self.assertIsNone(self._m("Nobody in Halifax suspected the quiet morning harbour would change everything forever."))

    def test_wrong_year_or_count_still_rejected(self):
        self.assertIsNone(self._m("The Mont-Blanc carried 9,900 tonnes of picric acid, TNT and benzol into the harbour."))
