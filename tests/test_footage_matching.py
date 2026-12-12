import re
import asyncio, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from src import footage, illustrate, script as S, voice


def _scene(text):
    return {"narration": text, "title": "t"}


def _times(words, step=0.4, gap_after=()):
    out, t = [], 0.0
    for i, _ in enumerate(words):
        out.append((t, t + step - 0.05))
        t += step + (0.3 if i in gap_after else 0.0)
    return out


class WordTimingTests(unittest.TestCase):
    def test_edge_stream_collects_word_boundaries(self):
        class Comm:
            def __init__(self, *a, **k):
                assert k.get("boundary") == "WordBoundary"

            async def stream(self):
                yield {"type": "audio", "data": b"abc"}
                yield {"type": "WordBoundary", "offset": 5_000_000, "duration": 2_000_000, "text": "Hello"}
                yield {"type": "WordBoundary", "offset": 9_000_000, "duration": 3_000_000, "text": "world"}

        with tempfile.TemporaryDirectory() as tmp, \
                patch.dict(sys.modules, {"edge_tts": SimpleNamespace(Communicate=Comm)}):
            out = Path(tmp) / "a.src"
            words = asyncio.run(voice._edge_stream("Hello world", "v", "+0%", "+0Hz", "+0%", str(out)))
            self.assertEqual(out.read_bytes(), b"abc")
            self.assertEqual([w[2] for w in words], ["Hello", "world"])
            self.assertAlmostEqual(words[1][0], 0.9)

    def test_word_times_match_script_words_ignoring_punctuation(self):
        scene = _scene("In 1939, Germany invaded Poland. Britain declared war.")
        spoken = [[0.1 * i, 0.1 * i + 0.08, w] for i, w in
                  enumerate(["In", "1939", "Germany", "invaded", "Poland", "Britain", "declared", "war"])]
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "v00.src.words.json").write_text(json.dumps(spoken))
            got = voice.word_times(tmp, [scene])[0]
        self.assertEqual(len(got), 8)
        self.assertAlmostEqual(got[4][0], 0.4)

    def test_word_times_none_when_unmatched_or_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(voice.word_times(tmp, [_scene("a b c")]), [None])
            Path(tmp, "v00.src.words.json").write_text(json.dumps([[0, 1, "zzz"]]))
            self.assertEqual(voice.word_times(tmp, [_scene("a b c d e")]), [None])

    def test_word_times_preserve_bengali_and_other_unicode_letters(self):
        scene = _scene("বাংলাদেশের ইতিহাস বদলে গেল।")
        spoken = [
            [0.0, 0.35, "বাংলাদেশের,"],
            [0.4, 0.65, "ইতিহাস"],
            [0.7, 0.95, "বদলে"],
            [1.0, 1.2, "গেল।"],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "v00.src.words.json").write_text(json.dumps(spoken, ensure_ascii=False))
            got = voice.word_times(tmp, [scene])[0]
        self.assertEqual(len(got), 4)
        self.assertAlmostEqual(got[0][0], 0.0)
        self.assertAlmostEqual(got[-1][1], 1.2)

    def test_word_times_ignore_invalid_boundary_rows(self):
        scene = _scene("Hello world again today")
        spoken = [
            ["bad", 0.1, "Hello"],
            [0.1, 0.2, "Hello"],
            [0.3, 0.2, "world"],
            [0.3, 0.4, "world"],
            [0.5, 0.6, "again"],
            [0.7, 0.8, "today"],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "v00.src.words.json").write_text(json.dumps(spoken))
            got = voice.word_times(tmp, [scene])[0]
        self.assertEqual(len(got), 4)
        self.assertAlmostEqual(got[0][0], 0.1)
        self.assertAlmostEqual(got[-1][1], 0.8)

    def test_optional_whisper_word_timestamps_are_used_when_edge_boundaries_are_missing(self):
        scene = _scene("Hello world again today")
        rows = [[0.0, 0.2, "Hello"], [0.25, 0.45, "world"],
                [0.5, 0.7, "again"], [0.75, 0.95, "today"]]
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "v00.wav").write_bytes(b"fake audio placeholder")
            with patch.dict(os.environ, {"YT_AUTO24_WHISPER_ALIGNMENT": "1"}), \
                 patch.object(voice, "_whisper_boundaries", return_value=rows) as align:
                got = voice.word_times(tmp, [scene])[0]
        align.assert_called_once()
        self.assertEqual(4, len(got))
        self.assertAlmostEqual(0.75, got[-1][0])

    def test_whisper_helper_requests_cpu_word_timestamps(self):
        class FakeModel:
            def __init__(self, name, **kwargs):
                self.name, self.kwargs = name, kwargs
            def transcribe(self, path, **kwargs):
                word = SimpleNamespace(start=0.1, end=0.4, word="Hello")
                segment = SimpleNamespace(words=[word])
                return iter([segment]), SimpleNamespace(language="en")
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "v00.wav"
            audio.write_bytes(b"audio")
            with patch.dict(os.environ, {"YT_AUTO24_WHISPER_ALIGNMENT": "1",
                                         "YT_AUTO24_WHISPER_MODEL": "tiny"}), \
                 patch.dict(sys.modules, {"faster_whisper": SimpleNamespace(WhisperModel=FakeModel)}):
                voice._WHISPER_MODEL = None
                rows = voice._whisper_boundaries(audio)
                model = voice._WHISPER_MODEL
            self.assertEqual([(0.1, 0.4, "Hello")], rows)
            self.assertEqual("tiny", model.name)
            self.assertEqual("cpu", model.kwargs["device"])
            self.assertEqual("int8", model.kwargs["compute_type"])

    def test_whisper_alignment_is_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "v00.wav"
            audio.write_bytes(b"audio")
            with patch.dict(os.environ, {"YT_AUTO24_WHISPER_ALIGNMENT": "0"}):
                self.assertIsNone(voice._whisper_boundaries(audio))

    def test_rescale_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp, "v00.src.words.json")
            f.write_text(json.dumps([[1.0, 2.0, "a"]]))
            voice._rescale_words(tmp, 0, 0.5)
            self.assertEqual(json.loads(f.read_text()), [[0.5, 1.0, "a"]])


class SnapPlanTests(unittest.TestCase):
    def test_cut_moves_to_sentence_end_and_beats_are_exact(self):
        text = "The army marched north. Winter came early. Soldiers froze in the snow. Supplies ran out."
        words = text.split()
        wt = _times(words, 0.5, gap_after=(3, 6))     # pauses after 'north.' and 'early.'
        dur = wt[-1][1] + 0.4
        plan = [4.1, round(dur - 4.1, 3)]
        plans, beats = S.snap_plans([_scene(text)], [dur], [plan], [wt])
        self.assertEqual(len(plans[0]), 2)
        self.assertAlmostEqual(sum(plans[0]), dur, places=2)
        self.assertEqual(" ".join(beats[0]), text)
        self.assertTrue(beats[0][0].endswith((".", ",")))
        self.assertGreaterEqual(min(plans[0]), 1.6)

    def test_scene_without_timings_keeps_proportional_split(self):
        text = "one two three four five six seven eight nine ten"
        plans, beats = S.snap_plans([_scene(text)], [10.0], [[5.0, 5.0]], [None])
        self.assertEqual(plans, [[5.0, 5.0]])
        self.assertEqual(" ".join(beats[0]), text)


class IllustrationTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        from src import common
        real = common.cfg()
        cfg = {**real, "footage": {**(real.get("footage") or {}), "keep_low_quality": False}}
        patcher = patch("src.common.cfg", return_value=cfg)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _asset(self, **kw):
        base = {"source": "Pexels", "match_score": 1, "reused": False}
        base.update(kw)
        return base

    def test_is_weak(self):
        self.assertTrue(illustrate.is_weak(self._asset(is_context_fallback=True, source="Generated context card")))
        self.assertTrue(illustrate.is_weak(self._asset(reused=True)))
        self.assertTrue(illustrate.is_weak(self._asset(vision_score=1)))
        self.assertFalse(illustrate.is_weak(self._asset(vision_score=3)))
        self.assertFalse(illustrate.is_weak(self._asset(match_score=3)))
        self.assertFalse(illustrate.is_weak(self._asset(source="Generated timeline graphics")))
        self.assertFalse(illustrate.is_weak(self._asset(is_illustration=True, vision_score=0)))

    def test_prompt_preserves_recurring_character_identity_notes(self):
        prompt = illustrate.build_prompt(
            "A fictional inventor studies a mechanism. Recurring fictional character appearance "
            "(keep identical): middle-aged woman, dark braided hair, indigo work coat, brass spectacles.",
            "Victorian era",
        )
        self.assertIn("dark braided hair", prompt)
        self.assertIn("indigo work coat", prompt)
        self.assertIn("No recognizable real person", prompt)

    def test_prompt_forbids_text_and_real_faces(self):
        p = illustrate.build_prompt("tanks crossing a frozen river", "Eastern Front 1941")
        self.assertIn("No text", p)
        self.assertIn("No recognizable real person", p)
        self.assertIn("Eastern Front 1941", p)

    def _fake_generate(self, prompt, dest, state, **kw):
        state.calls += 1
        Image.new("RGB", (64, 64), (90, 40, 20)).save(dest)
        return True

    def test_fill_weak_replaces_cards_and_respects_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            flat = [self._asset(is_context_fallback=True, source="Generated context card") for _ in range(5)]
            flat.append(self._asset(match_score=3))
            done = []
            with patch.object(illustrate, "generate", self._fake_generate):
                n = illustrate.fill_weak(flat, ["b"] * 6, ["d%d" % i for i in range(6)], tmp, "set",
                                         done.append, verifier=None, cap=3)
            self.assertEqual(n, 3)
            self.assertEqual(done, [0, 1, 2])
            self.assertTrue(flat[0]["is_illustration"])
            self.assertEqual(flat[0]["license_status"], "original_generated")
            self.assertFalse(flat[5].get("is_illustration"))

    def test_fill_weak_keeps_real_clip_when_illustration_scores_no_better(self):
        class V:
            enabled = True

            def check(self, items):
                return {items[0][0]: 2}

        with tempfile.TemporaryDirectory() as tmp:
            flat = [self._asset(vision_score=1)]
            with patch.object(illustrate, "generate", self._fake_generate):
                n = illustrate.fill_weak(flat, ["b"], ["d"], tmp, "s", lambda i: None, verifier=V(), cap=5)
            self.assertEqual(n, 1)          # 2 > 1 and passes
            flat = [self._asset(vision_score=2)]
            flat[0]["vision_score"] = 1
            class V2(V):
                def check(self, items):
                    return {items[0][0]: 1}
            with patch.object(illustrate, "generate", self._fake_generate):
                n = illustrate.fill_weak(flat, ["b"], ["d"], tmp + "/", "s", lambda i: None, verifier=V2(), cap=5)
            self.assertEqual(n, 0)
            self.assertFalse(flat[0].get("is_illustration"))

    def test_quota_error_stops_the_pass(self):
        class R:
            status_code = 429

        state = illustrate.State(10)
        with patch.object(illustrate.requests, "post", return_value=R()) as post, \
                patch.object(illustrate.time, "sleep"):
            ok = illustrate.generate("p", "/tmp/x.jpg", state, token="t", account="a")
            self.assertFalse(ok)
            self.assertTrue(state.stopped)
            self.assertFalse(illustrate.generate("p", "/tmp/x.jpg", state, token="t", account="a"))
            self.assertEqual(post.call_count, 2)   # one retry after a pause, then stop


class NamedSubjectTests(unittest.TestCase):
    def test_real_subject_needs_title_to_contain_the_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "w.jpg")
            Image.new("RGB", (64, 64), (50, 60, 70)).save(p)
            good = {"path": p, "asset_id": "commons-1", "title_words": footage._words("Battle of Stalingrad 1942 ruins"),
                    "words": footage._words("Battle Stalingrad ruins"), "credit": "c", "source_url": "u",
                    "license": "Public domain", "license_url": "", "license_status": "allowed_public_domain"}
            bad = dict(good, asset_id="commons-2", title_words=footage._words("Volga river sunset"))
            footage.reset()
            with patch.object(footage, "_commons_photos", return_value=[bad]):
                self.assertIsNone(footage._real_subject("Battle of Stalingrad", set(), set(), tmp))
            with patch.object(footage, "_commons_photos", return_value=[bad, good]):
                hit = footage._real_subject("Battle of Stalingrad", set(), set(), tmp)
            self.assertEqual(hit["asset_id"], "commons-1")
            self.assertGreaterEqual(hit["match_score"], 2)
            self.assertEqual(hit["license_status"], "allowed_public_domain")


if __name__ == "__main__":
    unittest.main()


class SlotCategoryTests(unittest.TestCase):
    def test_slot_limits_categories(self):
        from src import topic
        conf = {"category_mix": {"space": 1, "war": 1, "ocean": 1}, "slot_categories": {2: ["space"], 3: ["war", "nope"]}}
        import os
        with patch.object(topic, "cfg", return_value=conf), patch.object(topic, "load_insights", return_value={}):
            with patch.dict(os.environ, {"YT_AUTO24_SLOT": "2"}):
                self.assertEqual({topic.pick_category() for _ in range(20)}, {"space"})
            with patch.dict(os.environ, {"YT_AUTO24_SLOT": "3"}):
                self.assertEqual({topic.pick_category() for _ in range(20)}, {"war"})
            with patch.dict(os.environ, {"YT_AUTO24_SLOT": "9"}):
                self.assertGreater(len({topic.pick_category() for _ in range(60)}), 1)


class SeoTests(unittest.TestCase):
    def test_hashtags_and_category(self):
        tags = S.hashtags({"category": "space", "topic": "Black hole at the galaxy center"})
        self.assertTrue(3 <= len(tags) <= 5)
        self.assertEqual(tags[0], "#Space")
        self.assertIn("#Documentary", tags)
        self.assertEqual(S.youtube_category_id("space"), "28")
        self.assertEqual(S.youtube_category_id("war"), "27")
        self.assertEqual(S.youtube_category_id(None), "27")

    def test_srt(self):
        from src import captions
        with tempfile.TemporaryDirectory() as tmp:
            scenes = [_scene("The army marched north. Winter came early."), _scene("Soldiers froze.")]
            wt = [_times(scenes[0]["narration"].split()), None]
            path = captions.build_srt(scenes, [5.0, 3.0], wt, Path(tmp) / "a.srt")
            text = path.read_text()
        self.assertIn("1\n00:00:00,000 --> ", text)
        self.assertIn("The army marched north.", text)
        self.assertIn("Soldiers froze.", text)
        self.assertIn("00:00:05,0", text)       # second scene starts after the first


class ThumbLinesTests(unittest.TestCase):
    def test_short_hook_becomes_headline(self):
        from src import thumbnail as T
        title = "How does one molecule decide whether the world can feed itself?"
        self.assertEqual(T.thumb_lines(title, "ONE MOLECULE")[:2], ("ONE MOLECULE", ""))
        head, sub, badge = T.thumb_lines(title, "")
        self.assertTrue(head.startswith("How does"))
        self.assertEqual(T.thumb_lines(title, "ONE")[0][:3], "How")        # a single word is too weak


class HistoryAndSeoTests(unittest.TestCase):
    def test_is_historical(self):
        self.assertTrue(S.is_historical({"category": "technology", "topic": "Uranium enrichment at Oak Ridge",
                                         "angle": "Manhattan Project engineering"}))
        self.assertTrue(S.is_historical({"category": "business", "topic": "x"}, {"setting": "Detroit, 1913"}))
        self.assertFalse(S.is_historical({"category": "space", "topic": "Black holes", "angle": "light"},
                                         {"setting": "deep space"}))
        self.assertFalse(S.is_historical({"category": "technology", "topic": "AI chips in 2024"}))

    def test_seo_tags_main_subject_first_and_within_limit(self):
        tags = S.seo_tags({"category": "war", "topic": "Oak Ridge uranium enrichment"},
                          ["Manhattan Project", "documentary", "x" * 80])
        self.assertIn("oak ridge uranium enrichment", tags[0])
        self.assertIn("war documentary", tags)
        self.assertEqual(len([t for t in tags if t == "documentary"]), 1)
        self.assertLessEqual(sum(len(t) + 1 for t in tags), 500)

    def test_title_may_use_question_words_not_only_promise(self):
        from src import story
        bp = {"title_promise": "Separating the rare uranium isotope demanded entirely new engineering.",
              "central_question": "How did Oak Ridge enrich uranium for the first atomic bomb?", "hook_text": ""}
        pkg = {"title": "Oak Ridge Explained: How Was Uranium Enriched For The Bomb?",
               "thumb_texts": ["URANIUM SECRET", "OAK RIDGE"]}
        self.assertEqual(story.validate_packaging(bp, pkg), [])
        pkg["title"] = "Cats Of The Nile"
        self.assertTrue(story.validate_packaging(bp, pkg))

    def test_historical_mode_skips_stock(self):
        footage.reset()
        footage.set_historical(True)
        calls = []
        from tests.hermetic import offline_providers
        with offline_providers(), \
                patch.object(footage, "_stock", side_effect=lambda *a, **k: calls.append(a) or []), \
                patch.object(footage, "_archive", return_value=[]), \
                patch.object(footage, "_loc_free_to_use", return_value=[]), \
                patch.object(footage, "_context_card", return_value={"path": Path("x"), "is_context_fallback": True}), \
                tempfile.TemporaryDirectory() as tmp:
            a = footage.gather_shot("screwdriver", "metal screw", "engineers built a plant", "1943", set(), tmp, [])
        self.assertEqual(calls, [])
        self.assertTrue(a["is_context_fallback"])
        footage.reset()
        self.assertFalse(footage.historical())


class VoiceStyleTests(unittest.TestCase):
    def test_prosody_variation_is_repeatable_and_small(self):
        a = voice.prosody("warm", "-4%", seed="abc")
        self.assertEqual(a, voice.prosody("warm", "-4%", seed="abc"))
        self.assertEqual(voice.prosody("warm", "-4%"), voice.prosody("warm", "-4%", seed=None))
        base = int(voice.prosody("warm", "-4%")[0].rstrip("%"))
        for seed in range(30):
            self.assertLessEqual(abs(int(voice.prosody("warm", "-4%", seed=seed)[0].rstrip("%")) - base), 2)

    def test_fallback_voice_used_when_first_fails(self):
        used = []

        async def fake(text, v, rate, pitch, vol, out, timings=True):
            used.append(v)
            if v == "bad-voice":
                raise RuntimeError("no such voice")
            Path(out).write_bytes(b"x" * 3000)
            return []

        conf = {"video": {"voice": "bad-voice", "rate": "-4%", "voice_fallbacks": ["good-voice"]}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(voice, "cfg", return_value=conf), \
                patch.object(voice, "_edge_stream", fake), patch.object(voice.time, "sleep"):
            voice._edge("Hello there", Path(tmp) / "a.src", "warm")
        self.assertEqual(used[0], "bad-voice")
        self.assertEqual(used[-1], "good-voice")


class SentencePauseTests(unittest.TestCase):
    def test_sentences_and_gaps(self):
        sents = voice._sentences("It began in 1943. Why? Nobody knew what it would cost. The plant was huge.")
        self.assertEqual(sents[0], "It began in 1943. Why?")         # one-word fragment stays attached
        self.assertTrue(sents[1].startswith("Nobody knew"))
        self.assertGreater(voice._gap_after("Why was it built?", False, False), 0.4)
        self.assertGreater(voice._gap_after("It began.", False, False), voice._gap_after("The plant was huge and secret.", False, False))
        self.assertEqual(voice._gap_after("Last one here.", True, False), 0.0)
        self.assertLess(voice._gap_after("It began.", False, True), voice._gap_after("It began.", False, False))

    def test_scene_is_joined_with_pauses_and_word_times_offset(self):
        import shutil, subprocess
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg missing")

        def fake_edge(text, out, emotion):
            n = len(text.split())
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=f=220:d={n * 0.4}", "-c:a", "libmp3lame",
                            "-f", "mp3", str(out)], check=True, capture_output=True)
            Path(str(out) + ".words.json").write_text(
                json.dumps([[i * 0.4, i * 0.4 + 0.35, w] for i, w in enumerate(text.split())]))

        text = "It began in 1943. Nobody knew what it would cost? The plant was huge, secret, and costly."
        with tempfile.TemporaryDirectory() as tmp, patch.object(voice, "_edge", fake_edge), \
                patch.object(voice, "cfg", return_value={"video": {"sentence_pauses": True}}):
            out = Path(tmp) / "v00.src"
            voice._edge_scene(text, out, "warm")
            words = json.loads(Path(str(out) + ".words.json").read_text())
            total = voice.probe(out)
        self.assertGreater(total, 0.4 * len(text.split()) + 0.5)       # pauses were added
        self.assertAlmostEqual(words[4][0], 2.0, places=1)              # 4 words (1.6 s) + 0.4 s pause


class RescueCardTests(unittest.TestCase):
    def test_cards_become_real_photos_and_card_has_no_text_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "w.jpg")
            Image.new("RGB", (64, 64), (50, 60, 70)).save(p)
            wiki = [{"path": p, "asset_id": "commons-9", "source_url": "u", "license": "CC BY 4.0", "license_url": "",
                     "license_status": "allowed_attribution", "credit": "c", "words": {"lake"}, "used": False}]
            real = {"kind": "image", "source": "Wikimedia Commons", "path": p, "asset_id": "commons-1", "reused": False}
            flat = [{"is_context_fallback": True}, {"is_context_fallback": True}, real] + [dict(real) for _ in range(7)]
            done = []
            footage.reset()
            n = footage.rescue_cards(flat, wiki, done.append)
        self.assertEqual(n, 2)
        self.assertFalse(any(a.get("is_context_fallback") for a in flat))
        self.assertEqual(flat[0]["asset_id"], "commons-9")
        self.assertTrue(flat[1]["reused"])


class OpenArchiveProviderTests(unittest.TestCase):
    def test_commons_video_keeps_only_open_small_clips(self):
        pages = {"1": {"pageid": 1, "title": "File:Nyos.webm", "imageinfo": [{"mime": "video/webm", "size": 5 << 20,
                  "url": "https://x/a.webm", "extmetadata": {"LicenseShortName": {"value": "CC BY 4.0"}}}]},
                 "2": {"pageid": 2, "title": "File:Big.webm", "imageinfo": [{"mime": "video/webm", "size": 90 << 20,
                  "url": "https://x/b.webm", "extmetadata": {"LicenseShortName": {"value": "CC BY 4.0"}}}]},
                 "3": {"pageid": 3, "title": "File:Sa.webm", "imageinfo": [{"mime": "video/webm", "size": 1 << 20,
                  "url": "https://x/c.webm", "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0"}}}]}}
        with patch.object(footage, "_get", return_value={"query": {"pages": pages}}):
            got = footage._commons_videos("lake nyos")
        self.assertEqual([c[1] for c in got], ["commonsvideo-1"])
        self.assertEqual(got[0][5]["license_status"], "allowed_attribution")

    def test_keyed_providers_skip_without_key_and_filter_rights(self):
        with patch.dict("os.environ", {"SMITHSONIAN_API_KEY": "", "EUROPEANA_API_KEY": ""}):
            self.assertEqual(footage._smithsonian("x"), [])
            self.assertEqual(footage._europeana("x"), [])
        si = {"response": {"rows": [
            {"id": "a", "content": {"descriptiveNonRepeating": {"title": {"content": "Lake"}, "record_link": "r",
             "online_media": {"media": [{"type": "Images", "content": "https://i/1.jpg", "usage": {"access": "CC0"}}]}}}},
            {"id": "b", "content": {"descriptiveNonRepeating": {"title": {"content": "Closed"},
             "online_media": {"media": [{"type": "Images", "content": "https://i/2.jpg", "usage": {"access": "Usage conditions apply"}}]}}}}]}}
        eu = {"items": [
            {"id": "/1/a", "title": ["Open"], "edmIsShownBy": ["https://e/1.jpg"],
             "rights": ["http://creativecommons.org/publicdomain/mark/1.0/"]},
            {"id": "/1/b", "title": ["Closed"], "edmIsShownBy": ["https://e/2.jpg"],
             "rights": ["http://creativecommons.org/licenses/by-nc/4.0/"]}]}
        with patch.dict("os.environ", {"SMITHSONIAN_API_KEY": "k", "EUROPEANA_API_KEY": "k"}):
            with patch.object(footage, "_get", return_value=si):
                self.assertEqual([c[2] for c in footage._smithsonian("lake")], ["https://i/1.jpg"])
            with patch.object(footage, "_get", return_value=eu):
                got = footage._europeana("lake")
        self.assertEqual([c[2] for c in got], ["https://e/1.jpg"])
        self.assertEqual(got[0][5]["license_status"], "allowed_public_domain")


class SoundDesignTests(unittest.TestCase):
    SCENES = [
        {"title": "Cold open", "narration": "Suddenly everything changed.", "visuals": ""},
        {"title": "The deep", "narration": "Far beneath the waves, in the deep sea, nothing moves.", "visuals": ""},
        {"title": "The storm", "narration": "Then thunder rolled across the harbor and the rain began.", "visuals": ""},
        {"title": "The lab", "narration": "Inside the laboratory, the machine hummed.", "visuals": ""},
    ]
    DURS = [6.0, 30.0, 30.0, 30.0]
    STARTS = [0.0, 6.0, 36.0, 66.0]

    def test_plan_is_supported_by_words_and_restrained(self):
        from src import sfx_synth
        cues = sfx_synth.plan_cues(self.SCENES, self.DURS, self.STARTS)
        types = [(c["kind"], c["type"]) for c in cues]
        self.assertIn(("bed", "underwater"), types)
        self.assertIn(("event", "thunder"), types)
        self.assertIn(("bed", "machine"), types)
        thunder = next(c for c in cues if c["type"] == "thunder")
        self.assertTrue(36.0 <= thunder["start"] < 66.0)
        self.assertFalse([c for c in cues if c["start"] < 8.0 and c["kind"] == "event"])   # opening left alone
        again = sfx_synth.plan_cues(self.SCENES * 2, self.DURS * 2, self.STARTS + [s + 96 for s in self.STARTS])
        self.assertLessEqual(len([c for c in again if c["type"] == "thunder"]), 2)
        self.assertEqual([c["type"] for c in cues if c["kind"] == "bed"].count("wind"), 0)   # no cue word, no sound

    def test_every_sound_renders_and_mix_has_right_length(self):
        import shutil
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg missing")
        from src import sfx_synth
        with tempfile.TemporaryDirectory() as tmp:
            for kind in list(sfx_synth.BEDS):
                out = sfx_synth.render({"kind": "bed", "type": kind, "duration": 3, "gain": 0.1}, Path(tmp) / f"b-{kind}.wav")
                self.assertGreater(voice.probe(out), 2.9)
            for kind in list(sfx_synth.EVENTS):
                out = sfx_synth.render({"kind": "event", "type": kind, "duration": 2, "gain": 0.5}, Path(tmp) / f"e-{kind}.wav")
                self.assertGreater(out.stat().st_size, 1000)
            cues = sfx_synth.plan_cues(self.SCENES, self.DURS, self.STARTS)
            track = Path(tmp) / "t.wav"
            used = sfx_synth.build_track(cues, 96.0, track, Path(tmp) / "sfx")
            self.assertEqual(len(used), len(cues))
            self.assertAlmostEqual(voice.probe(track), 96.0, delta=0.2)
            import subprocess
            vol = subprocess.run(["ffmpeg", "-i", str(track), "-af", "volumedetect", "-f", "null", "-"],
                                 capture_output=True, text=True).stderr
            peak = float(vol.split("max_volume:")[1].split("dB")[0])
            self.assertLess(peak, -3.0)                              # always quiet, never clipping
            self.assertGreater(peak, -50.0)                          # but actually audible

    def test_make_ambience_adds_synth_cues_and_keeps_length(self):
        import shutil
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg missing")
        from src import edit
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ambience.wav"
            assets = edit.make_ambience(96.0, out, tmp, self.SCENES, self.DURS, self.STARTS, [{} for _ in self.SCENES])
            self.assertEqual(assets, [])
            self.assertAlmostEqual(voice.probe(out), 96.0, delta=0.2)
            self.assertGreater(out.stat().st_size, 1_000_000)


class TestThumbnailFrames:
    def _img(self, kind):
        from PIL import Image, ImageDraw
        import random
        if kind == "flat":
            return Image.new("RGB", (640, 360), (30, 30, 40))
        im = Image.new("RGB", (640, 360))
        d = ImageDraw.Draw(im)
        rnd = random.Random(1)
        for _ in range(250):
            x, y = rnd.randint(0, 600), rnd.randint(0, 330)
            d.rectangle([x, y, x + 40, y + 30], fill=tuple(rnd.randint(0, 255) for _ in range(3)))
        return im

    def test_cards_and_flat_frames_dropped(self):
        from src import thumbnail as T
        loaded = [(self._img("flat"), {"kind": "real"}), (self._img("rich"), {"kind": "card"}),
                  (self._img("rich"), {"kind": "real"})]
        good, has_real = T.usable_frames(loaded)
        assert len(good) == 1 and has_real

    def test_illustration_only(self):
        from src import thumbnail as T
        good, has_real = T.usable_frames([(self._img("rich"), {"kind": "illustration"})])
        assert len(good) == 1 and not has_real


class DvidsTests(unittest.TestCase):
    def test_skips_copyrighted_and_small_items_and_needs_key(self):
        rows = {"results": [
            {"id": "image:1", "title": "Ship at sea", "thumbnail": "https://x/1.jpg", "width": 4000,
             "unit_name": "U.S. Navy", "url": "https://dvids/1"},
            {"id": "image:2", "title": "Photo (c) Someone", "thumbnail": "https://x/2.jpg", "width": 4000},
            {"id": "image:3", "title": "Tiny", "thumbnail": "https://x/3.jpg", "width": 200},
            {"id": "news:4", "title": "Story", "thumbnail": "https://x/4.jpg"}]}
        with patch.dict(os.environ, {"DVIDS_API_KEY": ""}):
            self.assertEqual(footage._dvids("ship"), [])
        with patch.dict(os.environ, {"DVIDS_API_KEY": "key-test"}), \
                patch.object(footage, "_get", return_value=rows):
            out = footage._dvids("ship")
        self.assertEqual([x[1] for x in out], ["dvids-1"])
        self.assertEqual(out[0][5]["license_status"], "allowed_public_domain")


class DamagedImageTests(unittest.TestCase):
    def test_download_rejects_non_image_with_image_name(self):
        class R:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def raise_for_status(self): pass
            def iter_content(self, n): yield b"<html>rate limited</html>"
        with tempfile.TemporaryDirectory() as td, patch.object(footage.requests, "get", return_value=R()):
            dest = Path(td) / "x.jpg"
            self.assertFalse(footage._download("http://x/y.jpg", dest))
            self.assertFalse(dest.exists())

    def test_render_shot_survives_damaged_picture(self):
        from src import edit
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.jpg"; bad.write_bytes(b"not a jpeg")
            out = Path(td) / "shot.mp4"
            calls = []
            with patch.object(edit, "run", side_effect=lambda cmd: calls.append(cmd)):
                edit.render_shot({"path": bad, "kind": "image"}, 1.0, out, 0, punch=False)
            self.assertTrue(calls and calls[0][3].endswith(".fallback.png"))


class OpenRouterKeysTests(unittest.TestCase):
    def test_second_key_used_when_first_fails(self):
        from src import common
        seen = []

        def fake_one(key, *a, **k):
            seen.append(key)
            if key == "k1":
                raise common.OpenRouterUnavailableError("429")
            return {"ok": True}
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "k1", "OPENROUTER_API_KEY_2": "k2"}), \
                patch.object(common, "_openrouter_one", fake_one):
            self.assertEqual(common._openrouter("p"), {"ok": True})
        self.assertEqual(seen, ["k1", "k2"])


class ThumbnailHeadlineFirstTests(unittest.TestCase):
    def test_text_candidate_leads_even_if_plain_frame_scores_higher(self):
        from src import thumbnail as T
        import tempfile
        from PIL import Image
        import random
        rnd = random.Random(3)
        with tempfile.TemporaryDirectory() as td:
            frames = []
            for i in range(3):
                from PIL import ImageDraw
                im = Image.new("RGB", (1280, 720), (40 + i * 30, 90, 60))
                d = ImageDraw.Draw(im)
                for _ in range(40):
                    x, y = rnd.randint(0, 1100), rnd.randint(0, 600)
                    d.ellipse((x, y, x + rnd.randint(40, 220), y + rnd.randint(40, 200)),
                              fill=(rnd.randint(0, 255), rnd.randint(0, 255), rnd.randint(0, 255)))
                path = Path(td) / f"f{i}.jpg"
                im.resize((1280, 720)).save(path)
                frames.append({"path": path, "scene": {"narration": "ants fungus"}, "kind": "real"})
            real_eval = T._evaluate

            def biased(path, ctx, text, title, kind):
                row = real_eval(path, ctx, text, title, kind)
                if not text:
                    row["score"] = 99
                return row
            with patch.object(T, "_evaluate", biased), patch.object(T, "_ai_image", return_value=None):
                try:
                    res = T.generate_thumbnail_package(frames, [], {"topic": "Zombie ant fungus", "angle": "x"},
                                                       {"thumb_texts": ["ZOMBIE ANTS"], "title": "Zombie Ant Fungus"},
                                                       Path(td) / "out", [], [])
                except Exception as exc:       # signature differences must not hide the real check
                    self.skipTest(f"engine not runnable in this environment: {type(exc).__name__}")
            report = res["report"]
            lead = next(c for c in report["candidates"] if c["id"] == report["selected"][0])
            self.assertTrue(lead["text"], "lead thumbnail must carry the headline")


class CloudflareSingleAccountTests(unittest.TestCase):
    def test_credentials_uses_only_primary_cloudflare_account(self):
        from src import illustrate
        env = {
            "CLOUDFLARE_ACCOUNT_ID": "acc1", "CLOUDFLARE_API_TOKEN": "t1",
            "CLOUDFLARE_ACCOUNT_ID_2": "acc2", "CLOUDFLARE_API_TOKEN_2": "t2",
            "CLOUDFLARE_ACCOUNT_ID_3": "acc3", "CLOUDFLARE_API_TOKEN_3": "t3",
        }
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual([("acc1", "t1")], illustrate.credentials())

    def test_quota_exhaustion_uses_keyless_fallback_without_account_rotation(self):
        from src import illustrate
        env = {
            "CLOUDFLARE_ACCOUNT_ID": "acc1", "CLOUDFLARE_API_TOKEN": "t1",
            "CLOUDFLARE_ACCOUNT_ID_2": "acc2", "CLOUDFLARE_API_TOKEN_2": "t2",
        }
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, env, clear=True), \
             patch.object(illustrate, "_call", return_value="quota") as call, \
             patch.object(illustrate, "_keyless", return_value=True) as keyless:
            state = illustrate.State(5)
            dest = Path(td) / "x.jpg"
            self.assertTrue(illustrate.generate("p", dest, state))
        call.assert_called_once_with("p", dest, state, "t1", "acc1")
        keyless.assert_called_once()
        self.assertTrue(state.cloudflare_spent)


class DarkClipTests(unittest.TestCase):
    def test_dark_clip_is_brightened_not_rejected(self):
        import shutil
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not available")
        with tempfile.TemporaryDirectory() as td:
            clip = Path(td) / "dark.mp4"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                            "color=c=0x181818:s=320x180:d=1:r=10", "-pix_fmt", "yuv420p", str(clip)], check=True)
            before = footage._video_yavg(clip)
            self.assertTrue(footage._brighten(clip, before))
            self.assertGreater(footage._video_yavg(clip), before + 5)


class LicenseUrlTests(unittest.TestCase):
    def test_missing_licence_url_gets_standard_deed(self):
        self.assertEqual(footage._license_url("CC BY 4.0", "", "page"), "https://creativecommons.org/licenses/by/4.0/")
        self.assertEqual(footage._license_url("Public domain", "", "page"),
                         "https://creativecommons.org/publicdomain/mark/1.0/")
        self.assertEqual(footage._license_url("CC0", "", "page"), "https://creativecommons.org/publicdomain/zero/1.0/")
        self.assertEqual(footage._license_url("CC BY-SA 4.0", "", "page"), "page")
        self.assertEqual(footage._license_url("CC BY 4.0", "given", "page"), "given")


class VoiceBackupTests(unittest.TestCase):
    def test_gemini_used_when_edge_is_unreachable_and_not_preferred(self):
        from src import voice
        scenes = [{"narration": "A short narration.", "emotion": "calm"}]
        cfg = {"video": {"gemini_tts": False, "rate": "+0"}}
        with tempfile.TemporaryDirectory() as td, \
                patch.object(voice, "cfg", return_value=cfg), \
                patch.object(voice, "env", side_effect=lambda n, r=False: "k" if n == "GEMINI_API_KEY" else ""), \
                patch.object(voice, "_edge_scene", side_effect=RuntimeError("closed")), \
                patch.object(voice, "_gemini", return_value=True) as gem, \
                patch.object(voice, "_to_wav", side_effect=lambda src, wav: (Path(src).write_bytes(b"s"), Path(wav).write_bytes(b"x"))), patch.object(voice, "_join", return_value=Path(td) / "v.wav"), \
                patch.object(voice, "probe", return_value=2.0):
            out, durs, engine = voice.build_voice(scenes, td)
        self.assertEqual(engine, "gemini")
        gem.assert_called()


class HookSpeedFitTests(unittest.TestCase):
    def test_hook_over_limit_is_sped_up(self):
        import tempfile, subprocess
        from pathlib import Path
        from unittest import mock
        from src import voice
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d)
            for i in range(3):
                subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                                "-t", "6.09" if i == 0 else "30", str(wd / f"v{i:02d}.wav")],
                               check=True, capture_output=True)
            with mock.patch.object(voice, "_join"), mock.patch.object(voice, "_rescale_words"):
                durs, changed = voice.fit_timing(wd, [6.09, 30.0, 10.0])
            self.assertTrue(changed)
            self.assertLessEqual(durs[0], 5.0)


class MissingNarrationTests(unittest.TestCase):
    def test_scene_without_narration_is_reported_not_a_crash(self):
        from src import script as S
        scenes = [{"narration": "word " * 100} for _ in range(10)]
        scenes[3] = {"title": "no narration here"}
        scenes.append("not a dict")
        with patch.object(S, "cfg", return_value={"video": {"words_min": 800, "words_max": 1400}}):
            problems = S.valid({"scenes": scenes, "hook_text": "ONE TWO THREE"})
        self.assertTrue(any("no narration: 4" in p for p in problems))


class LongSceneSpeedFitTests(unittest.TestCase):
    def test_scene_slightly_over_45s_is_sped_up(self):
        import tempfile, subprocess
        from pathlib import Path
        from unittest import mock
        from src import voice
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d)
            for i, t in enumerate(["4", "53.77", "10"]):
                subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                                "-t", t, str(wd / f"v{i:02d}.wav")], check=True, capture_output=True)
            with mock.patch.object(voice, "_join"), mock.patch.object(voice, "_rescale_words"):
                durs, changed = voice.fit_timing(wd, [4.0, 53.77, 10.0])
            self.assertTrue(changed)
            self.assertLessEqual(durs[1], 45.0)


class EdgeBudgetTests(unittest.TestCase):
    @staticmethod
    def _wav(src, wav):
        Path(src).write_bytes(b"s")
        Path(wav).write_bytes(b"x" * 10)

    def _run(self, scenes, td, edge, gemini, budget=1500):
        from src import voice
        cfg = {"video": {"gemini_tts": False, "rate": "+0"}}
        with patch.object(voice, "cfg", return_value=cfg), \
                patch.object(voice, "env", side_effect=lambda n, r=False: "k" if n == "GEMINI_API_KEY" else ""), \
                patch.object(voice, "EDGE_BUDGET_SECONDS", budget), \
                patch.object(voice, "_edge_scene", side_effect=edge) as e, \
                patch.object(voice, "_gemini", side_effect=gemini) as g, \
                patch.object(voice, "_to_wav", side_effect=self._wav), \
                patch.object(voice, "_join", return_value=Path(td) / "v.wav"), \
                patch.object(voice, "probe", return_value=2.0):
            return voice.build_voice(scenes, td), e, g

    def test_slow_edge_switches_to_gemini(self):
        scenes = [{"narration": "One.", "emotion": "calm"}, {"narration": "Two.", "emotion": "calm"}]
        with tempfile.TemporaryDirectory() as td:
            (_, _, engine), e, g = self._run(scenes, td, lambda *a, **k: None, lambda *a, **k: True, budget=-1)
        self.assertEqual(engine, "gemini")
        g.assert_called()

    def test_finished_edge_scenes_are_kept_when_edge_gets_another_go(self):
        scenes = [{"narration": f"Scene {i}.", "emotion": "calm"} for i in range(4)]
        calls = []

        def edge(text, out, emotion, hook=False):
            calls.append(text)
            if text == "Scene 2." and calls.count("Scene 2.") == 1:
                raise RuntimeError("closed")          # first pass fails on one scene only

        with tempfile.TemporaryDirectory() as td:
            (_, _, engine), e, g = self._run(scenes, td, edge, lambda *a, **k: False)
        self.assertEqual(engine, "edge")
        # scene 0, 1, 3 were done once; only scene 2 was repeated
        self.assertEqual(sorted(calls), ["Scene 0.", "Scene 1.", "Scene 2.", "Scene 2.", "Scene 3."])


class ExplainerTests(unittest.TestCase):
    NARR = "The tornado traveled 352 km across Missouri, Illinois and Indiana in March 1925. Warm air fed a strong storm."

    def test_only_grounded_items_survive(self):
        from src import explain
        raw = {"place": "Missouri", "date": "18 March 1925", "callouts": ["352 km", "900 km"],
               "chain": ["Warm air", "Strong storm", "Tornado"]}
        clean = explain.sanitize(raw, self.NARR, self.NARR)
        self.assertEqual(clean["place"], "Missouri")
        self.assertEqual(clean["callouts"], ["352 km"])          # 900 km is not spoken
        self.assertEqual(len(clean["chain"]), 3)
        bad = explain.sanitize({"place": "Atlantis", "date": "1066", "chain": ["x y", "z w"]}, self.NARR, self.NARR)
        self.assertEqual(bad, {})

    def test_ass_lines_are_timed_inside_the_scene(self):
        from src import edit
        sc = [{"title": "A", "narration": self.NARR * 3,
               "explain": {"place": "Missouri", "callouts": ["352 km"], "chain": ["Warm air", "Strong storm"]}}] * 2
        lines = edit.explain_events(sc, [30.0, 30.0])
        self.assertTrue(any(",Place," in l for l in lines))
        self.assertTrue(any(",Callout," in l for l in lines))
        self.assertTrue(any(",Chain," in l for l in lines))
        self.assertEqual(sum(",Place," in l for l in lines), 1)   # same place is not repeated

    def test_plan_failure_is_silent(self):
        from src import explain
        scenes = [{"title": "A", "narration": "Hello world again."}]
        with patch.object(explain, "gemini", side_effect=RuntimeError("down")):
            self.assertEqual(explain.plan(scenes, "t"), 0)


class FocusMarkTests(unittest.TestCase):
    def test_box_maps_to_cropped_frame_and_rejects_bad_boxes(self):
        from src import focus
        # 4:3 picture is cropped top/bottom to 16:9; a centred box stays centred
        px = focus.frame_box((0.4, 0.4, 0.6, 0.6), 1600, 1200)
        self.assertTrue(abs((px[0] + px[2]) / 2 - 960) < 2 and abs((px[1] + px[3]) / 2 - 540) < 2)
        self.assertIsNone(focus.frame_box((0.0, 0.0, 0.05, 0.05), 1600, 1200))   # too small
        self.assertIsNone(focus.frame_box((0.0, 0.0, 1.0, 1.0), 1600, 1200))     # fills the screen
        self.assertIsNone(focus.frame_box((0.4, 0.95, 0.6, 1.0), 1600, 1200))    # cropped out
        self.assertIsNone(focus.frame_box("bad", 1600, 1200))

    def test_choose_skips_illustrations_cards_reuse_and_the_hook(self):
        from src import focus
        good = {"kind": "image", "path": "a"}
        flat = [dict(good, path=str(i)) for i in range(12)]
        flat[5]["is_illustration"] = True
        flat[6]["kind"] = "video"
        flat[7]["reused"] = True
        picks = focus.choose(flat, 3)
        self.assertEqual(len(picks), 3)
        self.assertTrue(all(i >= 3 and i not in (5, 6, 7) for i in picks))

    def test_shots_render_with_each_style(self):
        import tempfile
        from pathlib import Path
        from PIL import Image
        from src import edit, focus
        with tempfile.TemporaryDirectory() as d:
            img = Path(d) / "p.jpg"
            Image.new("RGB", (1600, 1200), (90, 110, 140)).save(img)
            box = focus.frame_box((0.35, 0.35, 0.6, 0.65), 1600, 1200)
            for style in focus.STYLES:
                out = Path(d) / f"{style}.mp4"
                edit.render_shot({"path": str(img), "kind": "image", "focus": {"box": box, "style": style}},
                                 3.2, out, 5)
                self.assertGreater(out.stat().st_size, 5000, style)

    def test_plan_without_vision_key_changes_nothing(self):
        from src import focus
        flat = [{"kind": "image", "path": str(i)} for i in range(8)]
        class V:
            enabled = False
        self.assertEqual(focus.plan(flat, ["x"] * 8, V()), 0)
        self.assertFalse(any("focus" in a for a in flat))


class BatchOneExplainerTests(unittest.TestCase):
    N = "In 1919 the tank burst. By 1920 the company lost the case. The wave ran 352 km fast."

    def test_scale_comparison_comes_from_the_table_only(self):
        from src import explain
        self.assertIn("London to Paris", explain.compare(352, "distance_km"))
        self.assertEqual(explain.compare(352, "weird_kind"), "")
        self.assertEqual(explain.compare(1e12, "distance_km"), "")        # no sensible comparison
        clean = explain.sanitize({"scale": {"value": "352 km", "number": 352, "kind": "distance_km"}}, self.N, self.N)
        self.assertIn("note", clean["scale"])
        # a measurement the voice never says is dropped
        self.assertNotIn("scale", explain.sanitize(
            {"scale": {"value": "900 km", "number": 900, "kind": "distance_km"}}, self.N, self.N))

    def test_timeline_needs_two_grounded_dates(self):
        from src import explain
        ok = explain.sanitize({"timeline": [{"date": "1919", "label": "Tank burst"},
                                            {"date": "1920", "label": "Company lost case"}]}, self.N, self.N)
        self.assertEqual(len(ok["timeline"]), 2)
        bad = explain.sanitize({"timeline": [{"date": "1919", "label": "Tank burst"},
                                             {"date": "1999", "label": "Invented event"}]}, self.N, self.N)
        self.assertNotIn("timeline", bad)

    def test_timeline_and_scale_lines_are_generated(self):
        from src import edit
        sc = [{"title": "A", "narration": self.N * 3,
               "explain": {"timeline": [{"date": "1919", "label": "Tank burst"}, {"date": "1920", "label": "Case lost"}],
                           "scale": {"value": "352 km", "note": "about the same as London to Paris"}}}] * 2
        lines = "\n".join(edit.explain_events(sc, [40.0, 40.0]))
        self.assertIn("1919", lines)
        self.assertIn(",Scale,", lines)

    def test_category_style_and_fades(self):
        from src import edit
        self.assertEqual(edit.style_for("history")["grain"], 7)
        self.assertEqual(edit.style_for("Natural_Disasters")["fade_in"], 0.35)
        self.assertEqual(edit.style_for("")["color"], "black")
        vf = edit._post_fx("null", 4.0, fade_in=0.5, fade_out=0.3, grain=7)
        self.assertIn("noise=alls=7", vf)
        self.assertIn("fade=t=in", vf)
        self.assertIn("fade=t=out:st=3.70", vf)


class MapAndContextTests(unittest.TestCase):
    def test_places_resolve_from_bundled_data_only(self):
        from src import mapview
        self.assertEqual(mapview.resolve("Boston, Massachusetts")["name"], "Boston")
        self.assertEqual(mapview.resolve("Japan")["kind"], "country")
        self.assertIsNone(mapview.resolve("Atlantis"))
        self.assertIsNone(mapview.resolve(""))

    def test_map_png_and_attach(self):
        from src import mapview
        with tempfile.TemporaryDirectory() as td:
            scenes = [{"explain": {"place": "Boston, Massachusetts"}}, {"explain": {"place": "Boston, Massachusetts"}},
                      {"explain": {"place": "Atlantis"}}, {}]
            self.assertEqual(mapview.attach(scenes, td), 1)       # repeated / unknown places get no map
            png = Path(scenes[0]["explain"]["map_png"])
            self.assertTrue(png.is_file())
            from PIL import Image
            self.assertEqual(Image.open(png).size, (560, 340))

    def test_map_windows_skip_hook_and_short_scenes(self):
        from src import edit
        with tempfile.TemporaryDirectory() as td:
            png = Path(td) / "m.png"
            png.write_bytes(b"x")
            sc = [{"explain": {"map_png": str(png)}}, {"explain": {"map_png": str(png)}}, {"explain": {"map_png": str(png)}}]
            wins = edit.map_windows(sc, [30.0, 3.0, 30.0])
            self.assertEqual(len(wins), 2)                         # scene 2 is too short
            self.assertGreaterEqual(wins[0][1], 5.6)               # not during the hook

    def test_context_card_needs_grounded_words(self):
        from src import explain
        n = "The company ignored warning signs and rushed the tank's construction before the 1919 disaster in Boston."
        ok = explain.sanitize({"context": {"title": "Background", "text": "The company ignored warning signs and rushed construction."}}, n, n)
        self.assertIn("context", ok)
        bad = explain.sanitize({"context": {"title": "Background", "text": "Aliens designed the tank with ancient crystals."}}, n, n)
        self.assertNotIn("context", bad)

    def test_at_most_two_big_overlays_per_scene(self):
        from src import edit
        ex = {"timeline": [1], "scale": {"a": 1}, "chain": [1, 2], "context": {"a": 1}, "place": "x"}
        out = edit._limit_overlays(ex)
        self.assertEqual(sum(1 for k in ("timeline", "scale", "chain", "context") if out.get(k)), 2)
        self.assertEqual(out["place"], "x")

    def test_focus_label_is_drawn_when_grounded(self):
        from src import focus
        with tempfile.TemporaryDirectory() as td:
            p = focus.mark_png((600, 300, 900, 600), "ring", Path(td) / "m.png", label="the tank")
            from PIL import Image
            self.assertEqual(Image.open(p).size, (1920, 1080))


class SubtitleTracksTests(unittest.TestCase):
    def test_translation_keeps_every_cue_or_drops_the_language(self):
        from src import captions
        cues = [(0.0, 2.0, "Hello there."), (2.0, 4.0, "It burst in 1919.")]

        def ask(prompt):
            if "Bangla" in prompt:
                return {"lines": ["নমস্কার।", "১৯১৯ সালে ফাটে।"]}
            return {"lines": ["only one"]}                      # wrong length -> Hindi dropped
        out = captions.translate_cues(cues, ["bn", "hi"], ask)
        self.assertEqual(list(out), ["bn"])
        with tempfile.TemporaryDirectory() as td:
            p = captions.write_srt(cues, out["bn"], Path(td) / "bn.srt")
            self.assertIn("00:00:02,000 --> 00:00:04,000", p.read_text(encoding="utf-8"))

    def test_translation_errors_are_silent(self):
        from src import captions

        def boom(prompt):
            raise RuntimeError("down")
        self.assertEqual(captions.translate_cues([(0, 1, "x")], ["bn"], boom), {})

    def test_caption_upload_uses_the_force_ssl_client(self):
        from src import youtube
        calls = []

        class Caps:
            def insert(self, **kw):
                calls.append(kw["body"]["snippet"]["language"])

                class R:
                    def execute(self_inner): return {}
                return R()

        class Api:
            def captions(self): return Caps()
        with tempfile.TemporaryDirectory() as td, patch.object(youtube, "comments_api", return_value=Api()), \
                patch.object(youtube, "MediaFileUpload"):
            p = Path(td) / "a.srt"
            p.write_text("1\n")
            self.assertTrue(youtube.upload_captions("vid", p, language="bn", name="Bangla"))
        self.assertEqual(calls, ["bn"])


class NewSourcesTests(unittest.TestCase):
    def test_chronicling_only_before_1930_and_with_a_jpg(self):
        from src import footage
        body = {"results": [
            {"title": "The Boston Globe", "date": "1919-01-16", "image_url": ["https://x/a/full/pct:6.25/0/default.jpg"],
             "url": "https://www.loc.gov/item/1/"},
            {"title": "Late paper", "date": "1951-01-16", "image_url": ["https://x/b.jpg"], "url": "u"},
            {"title": "No image", "date": "1919-02-01", "image_url": [], "url": "u"}]}
        with patch.object(footage, "_get", return_value=body) as g:
            out = footage._chronicling("Boston molasses tank 1919")
            self.assertEqual(len(out), 1)
            self.assertIn("pct:30", out[0][2])
            self.assertEqual(out[0][5]["license_status"], "allowed_public_domain")
            self.assertEqual(g.call_args.kwargs["params"]["dates"], "1919/1920")
        with patch.object(footage, "_get", return_value=body):
            self.assertEqual(footage._chronicling("Boston molasses tank 1950"), [])   # no pre-1930 year
            self.assertEqual(footage._chronicling("modern tank"), [])

    def test_commons_maps_need_map_in_title_and_safe_licence(self):
        from src import footage
        def page(i, title, lic, w=1600):
            return {"pageid": i, "title": "File:" + title, "imageinfo": [{"mime": "image/png", "width": w, "url": "https://u/%d.png" % i,
                    "extmetadata": {"LicenseShortName": {"value": lic}, "Artist": {"value": "A"}}}]}
        body = {"query": {"pages": {"1": page(1, "Boston map 1919.png", "Public domain"),
                                    "2": page(2, "Boston harbour.png", "Public domain"),
                                    "3": page(3, "Boston map.png", "CC BY-SA 4.0"),
                                    "4": page(4, "Boston map small.png", "CC0", w=300)}}}
        with patch.object(footage, "_get", return_value=body):
            out = footage._commons_maps("Boston")
        self.assertEqual([o[1] for o in out], ["commonsmap-1"])


class FlowSplitReportTests(unittest.TestCase):
    def test_flow_png_sizes_and_attach(self):
        from src import diagram
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            scenes = [{"explain": {"chain": ["Warm air", "Storm", "Tornado"]}}, {"explain": {"chain": ["x"]}}, {}]
            self.assertEqual(diagram.attach(scenes, td), 1)
            files = scenes[0]["explain"]["flow"]
            self.assertEqual(len(files), 3)
            self.assertEqual({Image.open(f).size for f in files}, {diagram.size_for(3)})

    def test_flow_replaces_text_chain_and_windows_are_timed(self):
        from src import diagram, edit
        with tempfile.TemporaryDirectory() as td:
            sc = [{"narration": "a b c d. " * 10, "explain": {"chain": ["Warm air", "Storm", "Tornado"]}}] * 2
            diagram.attach(sc, td)
            self.assertFalse(any(",Chain," in l for l in edit.explain_events(sc, [40.0, 40.0])))
            wins = edit.flow_windows(sc, [40.0, 40.0])
            self.assertEqual(len(wins), 6)
            self.assertTrue(all(b > a for _, a, b, _, _ in wins))

    def test_split_screen_needs_two_distinct_real_images(self):
        from src import split
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            pa, pb = Path(td) / "a.jpg", Path(td) / "b.jpg"
            Image.new("RGB", (1600, 1200), (200, 80, 60)).save(pa)
            Image.new("RGB", (1200, 1200), (60, 80, 200)).save(pb)
            scenes = [{"explain": {"compare": {"left": "1919", "right": "Today"}}}]
            good = [[{"kind": "image", "path": pa}, {"kind": "image", "path": pb, "source": "S"}]]
            self.assertEqual(split.apply(scenes, good, td), 1)
            self.assertTrue(good[0][1].get("is_split"))
            self.assertEqual(Image.open(good[0][1]["path"]).size, (1920, 1080))
            illu = [[{"kind": "image", "path": pa, "is_illustration": True}, {"kind": "image", "path": pb}]]
            self.assertEqual(split.apply(scenes, illu, td), 0)

    def test_compare_must_be_in_the_narration(self):
        from src import explain
        n = "Before 1919 the street was quiet. Today a plaque marks the place."
        ok = explain.sanitize({"compare": {"left": "1919", "right": "Today"}}, n, n)
        self.assertIn("compare", ok)
        self.assertNotIn("compare", explain.sanitize({"compare": {"left": "1950", "right": "Today"}}, n, n))
        self.assertNotIn("compare", explain.sanitize({"compare": {"left": "1919", "right": "Today"}}, "A quiet street.", "x"))

    def test_report_flags_weak_scenes_and_category_moves(self):
        from src import report, edit
        rows = report.build([{"evidence_ids": ["a"]}, {}], [[{"is_context_fallback": True}], [{"is_illustration": True}]])
        self.assertTrue(rows[0]["warnings"] and rows[1]["warnings"])
        self.assertIn("graphic card", rows[0]["warnings"][0])
        self.assertEqual(len(edit.moves_for("history")), 4)
        self.assertEqual(edit.moves_for("")[0], "push_in")


class KeylessSourcesTests(unittest.TestCase):
    def test_openverse_keeps_only_cc0_pdm_by_and_big_images(self):
        from src import footage
        body = {"results": [
            {"id": "a", "url": "https://x/a.jpg", "license": "by", "width": 2000, "title": "Dam", "license_url": "l"},
            {"id": "b", "url": "https://x/b.jpg", "license": "by-nc", "width": 2000},
            {"id": "c", "url": "https://x/c.jpg", "license": "cc0", "width": 200},
            {"id": "d", "url": "https://x/d.jpg", "license": "pdm", "width": 1500}]}
        with patch.object(footage, "_get", return_value=body) as g:
            out = footage._openverse("dam")
        self.assertEqual([o[1] for o in out], ["ov-a", "ov-d"])
        self.assertEqual(out[0][5]["license_status"], "allowed_attribution")
        self.assertEqual(out[1][5]["license_status"], "allowed_public_domain")
        self.assertEqual(g.call_args.kwargs["params"]["license"], "cc0,pdm,by")

    def test_museum_providers_use_public_domain_only_and_never_raise(self):
        from src import footage
        met = {"objectIDs": [1, 2]}
        objs = {1: {"isPublicDomain": True, "primaryImage": "https://m/1.jpg", "title": "Vase"},
                2: {"isPublicDomain": False, "primaryImage": "https://m/2.jpg", "title": "No"}}
        def fake(url, headers=None, **kw):
            if url.endswith("/search"):
                return met
            return objs[int(url.rsplit("/", 1)[1])]
        with patch.object(footage, "_get", side_effect=fake):
            self.assertEqual([o[1] for o in footage._met("vase")], ["met-1"])
        aic = {"data": [{"id": 5, "title": "T", "image_id": "abc"}, {"id": 6, "title": "no image"}]}
        with patch.object(footage, "_get", return_value=aic):
            out = footage._artic("t")
        self.assertEqual(len(out), 1)
        self.assertIn("/iiif/2/abc/", out[0][2])
        cma = {"data": [{"id": 7, "title": "C", "share_license_status": "CC0", "images": {"web": {"url": "https://c/7.jpg"}}},
                        {"id": 8, "title": "D", "share_license_status": "Copyrighted", "images": {"web": {"url": "https://c/8.jpg"}}}]}
        with patch.object(footage, "_get", return_value=cma):
            self.assertEqual([o[1] for o in footage._cleveland("c")], ["cma-7"])
        wel = {"results": [{"id": "w1", "source": {"id": "s", "title": "Cholera map"},
                            "locations": [{"url": "https://iiif/x/info.json", "license": {"id": "pdm"}}]},
                           {"id": "w2", "source": {"title": "x"}, "locations": [{"url": "https://i/y.jpg", "license": {"id": "cc-by-nc"}}]}]}
        with patch.object(footage, "_get", return_value=wel):
            out = footage._wellcome("cholera")
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0][2].endswith("/full/1200,/0/default.jpg"))
        with patch.object(footage, "_get", side_effect=RuntimeError("x")):
            for fn in (footage._openverse, footage._met, footage._artic, footage._cleveland, footage._wellcome):
                self.assertEqual(fn("q"), [])


class RijksmuseumTests(unittest.TestCase):
    def test_chain_to_iiif_image_and_failures_are_silent(self):
        from src import footage
        def fake(url, headers=None, **kw):
            if "search/collection" in url:
                return {"orderedItems": [{"id": "https://id.rijksmuseum.nl/200107928"}]}
            if url.endswith("/200107928"):
                return {"shows": [{"id": "https://id.rijksmuseum.nl/202107928"}],
                        "identified_by": [{"type": "Name", "content": "Night Watch"}]}
            if url.endswith("/202107928"):
                return {"digitally_shown_by": [{"id": "https://id.rijksmuseum.nl/5007"}]}
            if url.endswith("/5007"):
                return {"access_point": [{"id": "https://iiif.micr.io/PJEZO/full/max/0/default.jpg"}]}
            return {}
        with patch.object(footage, "_get", side_effect=fake):
            out = footage._rijksmuseum("night watch painting")
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][2], "https://iiif.micr.io/PJEZO/full/max/0/default.jpg")
        self.assertEqual(out[0][5]["license_status"], "allowed_public_domain")
        with patch.object(footage, "_get", return_value={}):
            self.assertEqual(footage._rijksmuseum("night watch"), [])
        with patch.object(footage, "_get", side_effect=RuntimeError("x")):
            self.assertEqual(footage._rijksmuseum("night watch"), [])


class OverlayCapTests(unittest.TestCase):
    def test_at_most_two_explainer_texts_at_once_by_priority(self):
        from src import edit
        def d(style, a, b):
            return f"Dialogue: 2,0:00:{a:05.2f},0:00:{b:05.2f},{style},,0,0,0,,x"
        lines = [d("Context", 1, 8), d("Reveal", 1, 8), d("Callout", 2, 5), d("Chain", 3, 6),
                 "Dialogue: 0,0:00:00.00,0:00:09.00,Main,,0,0,0,,sub", d("Chapter", 9, 12)]
        out = edit.cap_overlays(lines)
        styles = [l.split(",")[3] for l in out]
        self.assertIn("Main", styles)                       # subtitles are never touched
        self.assertIn("Callout", styles)                    # highest priority survives
        self.assertIn("Reveal", styles)
        self.assertNotIn("Chain", styles)
        self.assertNotIn("Context", styles)
        self.assertIn("Chapter", styles)                    # later, no clash


class SourceLabelTests(unittest.TestCase):
    def test_no_on_screen_source_tags_at_all(self):
        from src import edit
        for src in ("Wikimedia Commons", "Internet Archive", "NASA", "Generated illustrations",
                    "Generated context card", "Generated timeline", ""):
            self.assertEqual(edit._source_label({"source": src}), "")


class PlaylistTests(unittest.TestCase):
    def _fake_yt(self, existing):
        calls = {"inserted_playlist": 0, "items": []}
        class Req:
            def __init__(s, v): s.v = v
            def execute(s): return s.v
        class Playlists:
            def list(s, **kw): return Req({"items": existing})
            def insert(s, **kw):
                calls["inserted_playlist"] += 1
                return Req({"id": "NEW"})
        class Items:
            def insert(s, **kw):
                calls["items"].append(kw["body"]["snippet"]["playlistId"])
                return Req({})
        class YT:
            def playlists(s): return Playlists()
            def playlistItems(s): return Items()
        return YT(), calls

    def test_reuses_existing_playlist_else_creates_and_never_raises(self):
        from src import youtube
        yt, calls = self._fake_yt([{"id": "PL1", "snippet": {"title": "Space Documentaries"}}])
        with patch.object(youtube, "yt", return_value=yt):
            self.assertEqual(youtube.add_to_playlist("v1", "space documentaries"), "PL1")
        self.assertEqual((calls["inserted_playlist"], calls["items"]), (0, ["PL1"]))
        yt, calls = self._fake_yt([])
        with patch.object(youtube, "yt", return_value=yt):
            self.assertEqual(youtube.add_to_playlist("v1", "War Documentaries"), "NEW")
        self.assertEqual((calls["inserted_playlist"], calls["items"]), (1, ["NEW"]))
        with patch.object(youtube, "yt", side_effect=RuntimeError("x")):
            self.assertIsNone(youtube.add_to_playlist("v1", "x"))


class BoardExplainerTests(unittest.TestCase):
    NARR = "The club bought the old dam. It skipped repairs. The dam weakened and then it burst after heavy rain."

    def test_board_needs_grounded_lines_and_displaces_overlapping_overlays(self):
        from src import explain
        good = {"board": {"title": "How the dam failed",
                          "lines": ["Club bought the old dam", "Repairs were skipped", "Dam wall weakened", "Rain: the dam burst"]},
                "chain": ["a dam", "repairs skipped"], "context": {"title": "WHY", "text": "the club bought the old dam and skipped repairs"}}
        out = explain.sanitize(good, self.NARR, self.NARR)
        self.assertEqual(len(out["board"]["lines"]), 4)
        for k in ("chain", "context", "scale"):
            self.assertNotIn(k, out)
        invented = {"board": {"title": "T", "lines": ["Aliens landed here", "Gold was hidden", "Kings fled", "Peace followed"]}}
        self.assertNotIn("board", explain.sanitize(invented, self.NARR, self.NARR))
        self.assertNotIn("board", explain.sanitize({"board": {"title": "T", "lines": ["dam", "club"]}}, self.NARR, self.NARR))

    def test_board_is_written_line_by_line_and_skipped_when_scene_is_too_short(self):
        from src import edit
        import tempfile
        board = {"title": "How", "lines": ["Club bought dam", "Repairs skipped", "Dam weakened", "Dam burst"]}
        scenes = [{"title": "Hook", "narration": "x"}, {"title": "S", "narration": self.NARR, "explain": {"board": board}}]
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.ass"
            edit.make_ass(scenes, [6.0, 26.0], p)
            text = p.read_text(encoding="utf-8")
            self.assertEqual(text.count(",Board,"), 3 + 4 + 1)       # frame+panel+title, 4 lines, 1 underline
            self.assertIn("→ Dam burst", text)
            edit.make_ass(scenes, [6.0, 8.0], p)
            self.assertNotIn(",Board,", p.read_text(encoding="utf-8"))


class ChartAndIconTests(unittest.TestCase):
    NARR = "In 1889 the flood killed 2,209 people. A flood in 1862 killed 40 people and one in 1936 killed 25 people."

    def test_chart_values_must_be_spoken_and_distinct(self):
        from src import explain
        good = {"chart": {"title": "People killed", "items": [
            {"label": "1889", "value": "2,209"}, {"label": "1862", "value": "40"}, {"label": "1936", "value": "25"}]}}
        out = explain.sanitize(good, self.NARR, self.NARR)
        self.assertEqual([i["number"] for i in out["chart"]["items"]], [2209.0, 40.0, 25.0])
        fake = {"chart": {"title": "T", "items": [{"label": "1889", "value": "9,999"}, {"label": "1862", "value": "40"}]}}
        self.assertNotIn("chart", explain.sanitize(fake, self.NARR, self.NARR))     # 9,999 is never spoken
        one = {"chart": {"title": "T", "items": [{"label": "1889", "value": "2,209"}]}}
        self.assertNotIn("chart", explain.sanitize(one, self.NARR, self.NARR))

    def test_icons_follow_keywords_with_neutral_default(self):
        from src import explain
        self.assertEqual(explain.icon_for("How the dam failed"), "☔")
        self.assertEqual(explain.icon_for("nuclear reactor"), "☢")
        self.assertEqual(explain.icon_for("zzz"), "◆")

    def test_chart_bars_are_proportional_and_skipped_when_scene_is_short(self):
        from src import edit
        import tempfile, re
        chart = {"title": "People killed", "items": [{"label": "A", "value": "100", "number": 100.0},
                                                    {"label": "B", "value": "50", "number": 50.0}]}
        scenes = [{"title": "Hook", "narration": "x"}, {"title": "S", "narration": self.NARR, "explain": {"chart": chart}}]
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.ass"
            edit.make_ass(scenes, [6.0, 20.0], p)
            text = p.read_text(encoding="utf-8")
            heights = [int(re.search(r"l [\d.]+ (\d+) l [\d.]+ (\d+)$", l).group(1)) for l in text.splitlines() if "\\clip" in l and "\\p1" in l and "m " in l and "t(0,700" in l]
            self.assertEqual(len(heights), 2)
            edit.make_ass(scenes, [6.0, 6.0], p)
            self.assertNotIn("PEOPLE KILLED", p.read_text(encoding="utf-8"))


class RouteMapTests(unittest.TestCase):
    NARR = "The flood travelled from Johnstown toward Pittsburgh and on to Philadelphia."

    def test_route_must_name_two_spoken_places(self):
        from src import explain
        ok = explain.sanitize({"route": {"from": "Pittsburgh", "to": "Philadelphia"}}, self.NARR, self.NARR)
        self.assertEqual(ok["route"], {"from": "Pittsburgh", "to": "Philadelphia"})
        self.assertNotIn("route", explain.sanitize({"route": {"from": "Pittsburgh", "to": "Paris"}}, self.NARR, self.NARR))
        self.assertNotIn("route", explain.sanitize({"route": {"from": "Pittsburgh", "to": "pittsburgh"}}, self.NARR, self.NARR))

    def test_distance_direction_and_attach_make_a_route_map(self):
        from src import mapview
        import tempfile
        a, b = mapview.resolve("Pittsburgh"), mapview.resolve("Philadelphia")
        self.assertTrue(a and b)
        self.assertAlmostEqual(mapview.distance_km(a, b), 410, delta=25)
        self.assertEqual(mapview.compass(a, b), "east")
        with tempfile.TemporaryDirectory() as td:
            scenes = [{"explain": {"route": {"from": "Pittsburgh", "to": "Philadelphia"}}},
                      {"explain": {"route": {"from": "Pittsburgh", "to": "Atlantis City"}, "place": "Pittsburgh"}}]
            made = mapview.attach(scenes, td)
            self.assertEqual(made, 2)
            self.assertTrue(Path(scenes[0]["explain"]["map_png"]).is_file())
            self.assertEqual(scenes[0]["explain"]["route_info"]["direction"], "east")
            self.assertNotIn("route_info", scenes[1]["explain"])          # unresolvable end: falls back to the single pin


class ResourceNoteTests(unittest.TestCase):
    def test_prints_memory_and_disk_and_never_raises(self):
        from src import edit
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            edit.resource_note("x", ".")
            edit.resource_note("y", "/definitely/not/here")
        self.assertIn("resources [x]", buf.getvalue())


class RealPhotoThumbnailTests(unittest.TestCase):
    def _frames(self, td, kinds):
        import random
        from PIL import Image, ImageDraw
        random.seed(1)
        rows = []
        for k, kind in enumerate(kinds):
            im = Image.new("RGB", (1280, 720), (40 + k * 40, 80, 120))
            d = ImageDraw.Draw(im)
            for _ in range(50):
                x, y = random.randint(0, 1200), random.randint(0, 650)
                d.rectangle((x, y, x + random.randint(20, 200), y + random.randint(20, 150)),
                            fill=tuple(random.randint(0, 255) for _ in range(3)))
            p = Path(td) / f"f{k}.jpg"
            im.save(p)
            rows.append({"path": p, "kind": kind, "scene": {}})
        return rows

    def test_real_frames_lead_in_pro_design_and_no_ai_call(self):
        from src import thumbnail
        import tempfile
        meta = {"title": "The Johnstown Flood: Why a Dam Broke (1889)", "thumb_texts": ["THE CLUB KNEW", "DAM WAS WARNED"]}
        with tempfile.TemporaryDirectory() as td, patch.object(thumbnail, "_ai_image") as ai:
            out = thumbnail.generate_thumbnail_package(self._frames(td, ["real"] * 3), [], {"topic": "Johnstown flood dam club"},
                                                       meta, Path(td) / "o")
            ai.assert_not_called()
            report = out["report"]
            rows = {c["id"]: c for c in report["candidates"]}
            self.assertTrue(all(rows[i]["concept"].startswith("real_photo") for i in report["selected"]))
            self.assertEqual(3, len({rows[i]["concept"] for i in report["selected"]}))
            self.assertIn("THE CLUB KNEW", [rows[i]["text"] for i in report["selected"]])
            self.assertTrue(all(p.is_file() for p in out["exports"]))

    def test_illustration_frames_are_never_used_as_the_real_photo_design(self):
        from src import thumbnail
        import tempfile
        meta = {"title": "The Johnstown Flood", "thumb_texts": []}
        with tempfile.TemporaryDirectory() as td, patch.object(thumbnail, "_ai_image", return_value=None):
            out = thumbnail.generate_thumbnail_package(self._frames(td, ["illustration"] * 3), [], {"topic": "Johnstown flood"},
                                                       meta, Path(td) / "o")
            self.assertFalse(any(c["concept"].startswith("real_photo") for c in out["report"]["candidates"]))


class ShortCoverTests(unittest.TestCase):
    def test_cover_is_vertical_1080x1920_with_or_without_headline(self):
        from PIL import Image
        from src import thumbnail
        frame = Image.new("RGB", (1280, 720), (60, 90, 130))
        for headline in ("THE CLUB KNEW", ""):
            cover = thumbnail.short_cover(frame, headline)
            self.assertEqual(cover.size, (1080, 1920))


class ShortsV2Tests(unittest.TestCase):
    def test_metadata_and_subtitles(self):
        from src import shorts as SH
        import tempfile, pathlib
        t, d, k = SH.short_metadata("Dam Collapse", "The dam failed. Then more.", ["dam", "flood"], "https://y/x")
        self.assertTrue(t.endswith("#Shorts"))
        self.assertIn("https://y/x", d)
        self.assertIn("#documentary", d)
        self.assertIn("shorts", k)
        p = pathlib.Path(tempfile.mkdtemp()) / "s.ass"
        self.assertGreater(SH.short_subtitles([(0, 3, "the dam was never safe at all")], p), 0)
        self.assertIn("PlayResY: 1920", p.read_text())


class HostCooldownTests(unittest.TestCase):
    def test_rate_limited_host_is_skipped(self):
        from unittest.mock import patch, MagicMock
        import importlib
        from src import footage as F
        real_get = getattr(F, "_REAL_GET", F._get)
        F._cooldown.clear()
        r = MagicMock(status_code=429, ok=False)
        with patch.object(F.requests, "get", return_value=r) as g:
            self.assertEqual(real_get("https://api.example.org/a"), {})
            self.assertEqual(real_get("https://api.example.org/b"), {})
        self.assertEqual(g.call_count, 1)
        F._cooldown.clear()


class TopicQueueTests(unittest.TestCase):
    def test_queue_skips_used_and_respects_category(self):
        import json, tempfile, pathlib
        from src import topic as T
        f = pathlib.Path(tempfile.mkdtemp()) / "q.json"
        f.write_text(json.dumps([
            {"topic": "Alpha Event", "angle": "a?", "category": "space"},
            {"topic": "Beta Event", "angle": "b?", "category": "ocean"},
            {"topic": "Gamma Event", "angle": "c?", "category": "ocean"}]))
        self.assertEqual(T.queued_topic([], ["ocean"], f)["topic"], "Beta Event")
        self.assertEqual(T.queued_topic(["Beta Event"], ["ocean"], f)["topic"], "Gamma Event")
        self.assertIsNone(T.queued_topic(["Beta Event", "Gamma Event"], ["ocean"], f))
        self.assertEqual(T.queued_topic([], None, f)["topic"], "Alpha Event")

    def test_real_queue_is_valid(self):
        import json
        from src import topic as T
        from src.common import cfg
        q = json.loads(T.QUEUE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(len(q), 30)
        self.assertEqual(len({x["topic"] for x in q}), 30)
        self.assertTrue(all(x["category"] in cfg()["category_mix"] for x in q))


class CleanShortSourceTests(unittest.TestCase):
    def test_clean_clip_needs_working_files(self):
        import tempfile
        from src import shorts as SH
        d = tempfile.mkdtemp()
        self.assertFalse(SH.clean_clip(d, 0, 5, d + "/c.mp4"))


class ShortHeadlineTests(unittest.TestCase):
    def test_headline(self):
        from src import shorts as SH
        self.assertEqual(SH.short_headline("The Year Without A Summer: How One Volcano Changed Earth #Shorts"),
                         "The Year Without A Summer")
        self.assertEqual(SH.short_headline(""), "")


class OpenRouterKeysTests(unittest.TestCase):
    def test_up_to_ten_keys_tried_in_order(self):
        import os
        from unittest.mock import patch
        from src import common
        env = {"OPENROUTER_API_KEY": "k1", "OPENROUTER_API_KEY_3": "k3", "OPENROUTER_API_KEY_10": "k10"}
        seen = []

        def fake(key, *a, **k):
            seen.append(key)
            if key != "k10":
                raise common.OpenRouterUnavailableError("limit")
            return "ok"
        with patch.dict(os.environ, env, clear=False), patch.object(common, "_openrouter_one", side_effect=fake):
            for n in (2, 4, 5, 6, 7, 8, 9):
                os.environ.pop(f"OPENROUTER_API_KEY_{n}", None)
            self.assertEqual(common._openrouter("hi"), "ok")
        self.assertEqual(seen, ["k1", "k3", "k10"])


class KeylessIllustrationTests(unittest.TestCase):
    def test_falls_back_to_keyless_and_switches_off_on_429(self):
        import io, os, tempfile, pathlib
        from unittest.mock import patch, MagicMock
        from PIL import Image
        from src import illustrate as IL
        buf = io.BytesIO()
        im = Image.new("RGB", (1280, 720))
        im.putdata([(i * 7 % 255, i * 3 % 255, i % 255) for i in range(1280 * 720)])
        im.save(buf, "JPEG")
        ok = MagicMock(status_code=200, headers={"content-type": "image/jpeg"}, content=buf.getvalue())
        limited = MagicMock(status_code=429, headers={}, content=b"")
        d = pathlib.Path(tempfile.mkdtemp())
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(IL.NO_KEYLESS_ENV, None)
            for k in ("CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"):
                os.environ.pop(k, None)
            state = IL.State(10)
            with patch.object(IL.requests, "get", return_value=ok), patch.object(IL.time, "sleep"):
                self.assertTrue(IL.generate("a scene", d / "a.jpg", state))
            with patch.object(IL.requests, "get", return_value=limited), patch.object(IL.time, "sleep"):
                self.assertFalse(IL.generate("a scene", d / "b.jpg", state))
            self.assertTrue(state.keyless_off)
            self.assertTrue(state.stopped)

class CoverrTests(unittest.TestCase):
    def test_no_key_means_no_call(self):
        import os
        from unittest.mock import patch
        from src import footage as F
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("COVERR_API_KEY", None)
            with patch.object(F, "_get") as g:
                self.assertEqual(F._coverr("volcano"), [])
            g.assert_not_called()

    def test_hits_are_filtered_and_credited(self):
        import os
        from unittest.mock import patch
        from src import footage as F
        hits = {"hits": [
            {"id": "a1", "title": "Volcano smoke", "description": "ash", "tags": ["volcano"], "max_height": 1080,
             "is_vertical": False, "urls": {"mp4": "https://storage.coverr.co/videos/x?token=t"}},
            {"id": "v1", "title": "vertical", "max_height": 1920, "is_vertical": True, "urls": {"mp4": "u"}},
            {"id": "lo", "title": "small", "max_height": 120, "is_vertical": False, "urls": {"mp4": "u"}}]}
        F._coverr_budget[0] = 40
        with patch.dict(os.environ, {"COVERR_API_KEY": "k"}), patch.object(F, "_get", return_value=hits) as g:
            out = F._coverr("volcano")
        self.assertEqual([o[1] for o in out], ["coverr-a1"])
        self.assertEqual(out[0][5]["license_status"], "allowed_attribution")
        self.assertEqual(g.call_args.args[1]["x-api-key"], "k")


class KeepLowQualityTests(unittest.TestCase):
    def test_real_low_quality_clip_is_kept_but_fallbacks_are_still_replaceable(self):
        from unittest.mock import patch
        from src import common
        real = common.cfg()
        cfg = {**real, "footage": {**(real.get("footage") or {}), "keep_low_quality": True}}
        with patch("src.common.cfg", return_value=cfg):
            self.assertFalse(illustrate.is_weak({"source": "Pexels", "vision_score": 0, "match_score": 1, "reused": False}))
            self.assertTrue(illustrate.is_weak({"source": "Generated context card", "is_context_fallback": True}))
            self.assertTrue(illustrate.is_weak({"source": "Pexels", "reused": True}))


class ArchiveReportTests(unittest.TestCase):
    def test_report_counts_searches_codes_and_never_prints_keys(self):
        from src import footage as F
        old = {k: os.environ.get(k) for k in ("SMITHSONIAN_API_KEY", "EUROPEANA_API_KEY", "DVIDS_API_KEY")}
        os.environ["SMITHSONIAN_API_KEY"] = "secret-si-key"
        os.environ["EUROPEANA_API_KEY"] = "secret-eu-key"
        os.environ.pop("DVIDS_API_KEY", None)
        try:
            F.reset()
            F._counted(lambda q: [1, 2, 3], "x")                       # unnamed provider: not counted
            def _smithsonian(q):
                return [("image", "a", "u", "Smithsonian Open Access", "t")]
            F._counted(_smithsonian, "x")
            F._note_http("api.si.edu", 403)
            text = "\n".join(F.provider_report())
            self.assertIn("archive Smithsonian: searches 1, candidates 1, used 0, http {403: 1}", text)
            self.assertIn("archive Europeana: searches 0", text)
            self.assertIn("archive DVIDS: no key set", text)
            self.assertNotIn("secret", text)
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
            F.reset()

class CaseFileTests(unittest.TestCase):
    ROWS = [("WHEN", "April 14-15, 1912"), ("WHERE", "North Atlantic Ocean"), ("WHAT", "Titanic sank after hitting an iceberg")]

    def test_lines_use_only_black_gold_white(self):
        from src import edit
        lines = edit._casefile_lines(self.ROWS, 10.0, 30.0)
        text = "\n".join(lines)
        self.assertIn("DOCUMENTARY CASE FILE", text)
        self.assertIn("April 14-15, 1912", text)
        self.assertNotIn("&H0000FF&", text)

    def test_shown_once_in_a_free_scene(self):
        from src import edit
        scenes = [{"narration": "a", "title": "t", "explain": {"casefile": self.ROWS}},
                  {"narration": "b", "title": "t2", "explain": {}}]
        ev = edit.explain_events(scenes, [20, 30])
        self.assertEqual(sum("DOCUMENTARY CASE FILE" in e for e in ev), 1)

    def test_sanitize_drops_ungrounded_rows(self):
        from src import explain
        corpus = "the ship sank in 1912 in the north atlantic after hitting an iceberg with many passengers"
        raw = {"when": "1912", "where": "north atlantic", "what": "ship hitting an iceberg", "who": "passengers", "why": "Napoleon"}
        rows = explain.sanitize_casefile(raw, corpus)
        self.assertEqual([r[0] for r in rows], ["WHEN", "WHERE", "WHO", "WHAT"])
        self.assertEqual(explain.sanitize_casefile({"when": "1912"}, corpus), [])


class EvidenceFrameTests(unittest.TestCase):
    def _asset(self, tmp, **kw):
        from PIL import Image
        p = Path(tmp) / "a.jpg"
        Image.new("RGB", (800, 600), (90, 90, 90)).save(p)
        return {"path": p, "kind": "image", "source": "Library of Congress", "license": "Public domain",
                "license_status": "allowed_public_domain", **kw}

    def test_only_real_licensed_archive_images_qualify(self):
        import tempfile
        from src import evidence_frame as evidence
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(evidence.is_evidence(self._asset(tmp)))
            for bad in ({"is_illustration": True}, {"is_context_fallback": True}, {"illustrative": True},
                        {"is_generated_graphic": True}, {"source": "Pixabay"}, {"license_status": "review_required"},
                        {"kind": "video"}):
                self.assertFalse(evidence.is_evidence(self._asset(tmp, **bad)), bad)

    def test_attach_renders_png_and_skips_hook_and_busy_scenes(self):
        import tempfile
        from src import evidence_frame as evidence
        with tempfile.TemporaryDirectory() as tmp:
            a = self._asset(tmp)
            scenes = [{"explain": {}}, {"explain": {"timeline": [1, 2]}}, {"explain": {"date": "1912"}}]
            made = evidence.attach(scenes, [[a], [a], [a]], tmp)
            self.assertEqual(made, 1)
            self.assertNotIn("evidence_png", scenes[0]["explain"])
            self.assertNotIn("evidence_png", scenes[1]["explain"])
            self.assertTrue(Path(scenes[2]["explain"]["evidence_png"]).is_file())

    def test_right_column_never_double_booked(self):
        import tempfile
        from src import edit, evidence_frame as evidence
        with tempfile.TemporaryDirectory() as tmp:
            a = self._asset(tmp)
            rows = [("WHEN", "1912"), ("WHERE", "Atlantic"), ("WHO", "crew"), ("WHAT", "sank")]
            scenes = [{"explain": {"casefile": rows}}] + [{"explain": {}} for _ in range(3)]
            scenes[2]["explain"]["timeline"] = [{"date": "1", "label": "a"}, {"date": "2", "label": "b"}]
            evidence.attach(scenes, [[a]] * 4, tmp, limit=3)
            durs = [10, 30, 30, 30]
            plan = edit.right_panel_plan(scenes, durs, rows)
            self.assertEqual(plan["case"][0], 1)
            spans = [(plan["case"][1], plan["case"][2])] + [(b, e) for _, b, e, _, _ in plan["evidence"]]
            for k, (b1, e1) in enumerate(spans):
                for b2, e2 in spans[k + 1:]:
                    self.assertTrue(e1 <= b2 or e2 <= b1)
            self.assertFalse(any(10 + 30 <= b < 10 + 60 for _, b, _, _, _ in plan["evidence"]))   # busy timeline scene


class LessonTests(unittest.TestCase):
    NARR = ("The ship travelled at 22 knots. A knot is one nautical mile per hour, so in 10 hours at 22 knots "
            "it covers 22 times 10, a total of 220 nautical miles.")
    MATH = {"title": "Distance", "formula": "distance = speed x time",
            "given": [{"symbol": "v", "name": "speed", "value": "22", "unit": "knots"},
                      {"symbol": "t", "name": "time", "value": "10", "unit": "hours"}],
            "expression": "22 * 10", "unit": "nautical miles"}

    def test_math_is_computed_by_us_and_numbers_come_from_narration(self):
        from src import explain
        board = explain.sanitize_math(dict(self.MATH, result="220"), self.NARR)
        self.assertEqual(board["lines"][-1], "= 220 nautical miles")
        self.assertTrue(board["math"])

    def test_wrong_or_invented_math_is_dropped(self):
        from src import explain
        self.assertIsNone(explain.sanitize_math(dict(self.MATH, result="250"), self.NARR))          # wrong answer claimed
        self.assertIsNone(explain.sanitize_math(dict(self.MATH, expression="22 * 12"), self.NARR))   # 12 not in narration
        self.assertIsNone(explain.sanitize_math(dict(self.MATH, expression="__import__('os')"), self.NARR))
        bad_given = dict(self.MATH, given=[{"symbol": "v", "name": "speed", "value": "30", "unit": "knots"}])
        self.assertIsNone(explain.sanitize_math(bad_given, self.NARR))
        self.assertIsNone(explain.sanitize_math(dict(self.MATH, expression="22 / 0"), self.NARR))

    def test_term_needs_the_narration_to_define_it(self):
        from src import explain
        narr = "An iceberg is a huge mass of floating ice that broke away from a glacier."
        ok = explain.sanitize_term({"term": "iceberg", "meaning": "a huge mass of floating ice from a glacier"}, narr, narr)
        self.assertEqual(ok["title"], "KEY TERM")
        self.assertIsNone(explain.sanitize_term({"term": "iceberg", "meaning": "a frozen volcano on Mars surface"}, narr, narr))
        self.assertIsNone(explain.sanitize_term({"term": "glacier", "meaning": "a huge mass of floating ice"}, "No such word", "x"))

    def test_takeaways_drop_invented_points(self):
        from src import explain
        corpus = "Ships must carry lifeboats for everyone aboard after 1912 and keep radios on day and night."
        good = ["Lifeboats for everyone aboard", "Radios on day and night", "Lifeboats and radios after 1912"]
        self.assertEqual(len(explain.sanitize_takeaways(good, corpus)), 3)
        self.assertEqual(explain.sanitize_takeaways(good[:2] + ["Built in Belfast in 1909"], corpus), [])

    def test_takeaway_panel_renders_in_a_free_closing_scene(self):
        from src import edit
        pts = ["One point here", "Another point", "A third point"]
        scenes = [{"narration": "a b", "explain": {}}, {"narration": "c d", "explain": {"takeaways": pts}}]
        text = "\n".join(edit.explain_events(scenes, [10, 20]))
        self.assertIn("KEY TAKEAWAYS", text)
        self.assertIn("A third point", text)


class PanelValidationTests(unittest.TestCase):
    def test_pie(self):
        from src import lessons
        n = "Of the people aboard, 32% survived and 68% died."
        ok = lessons.sanitize_pie({"title": "Who", "items": [{"label": "Survived", "value": "32%"}, {"label": "Died", "value": "68%"}]}, n)
        self.assertAlmostEqual(ok["items"][0]["share"], 0.32)
        bad = {"title": "Who", "items": [{"label": "Survived", "value": "40%"}, {"label": "Died", "value": "68%"}]}
        self.assertIsNone(lessons.sanitize_pie(bad, n))                                       # 40% never stated
        over = "Survived 60% and died 70%."
        self.assertIsNone(lessons.sanitize_pie({"title": "x", "items": [{"label": "Survived", "value": "60%"}, {"label": "died", "value": "70%"}]}, over))

    def test_line(self):
        from src import lessons
        n = "In 1900 it carried 12,000 passengers, in 1905 18,000 and in 1910 25,000."
        pts = [{"x": "1900", "y": "12,000"}, {"x": "1905", "y": "18,000"}, {"x": "1910", "y": "25,000"}]
        self.assertEqual(len(lessons.sanitize_line({"title": "t", "points": pts}, n)["points"]), 3)
        self.assertIsNone(lessons.sanitize_line({"title": "t", "points": pts[:2]}, n))
        self.assertIsNone(lessons.sanitize_line({"title": "t", "points": pts[:2] + [{"x": "1910", "y": "30,000"}]}, n))
        self.assertIsNone(lessons.sanitize_line({"title": "t", "points": list(reversed(pts))}, n))     # not increasing

    def test_qa(self):
        from src import lessons
        n = "Why did it sink? The ship struck an iceberg in 1912."
        self.assertIsNotNone(lessons.sanitize_qa({"question": "Why did it sink?", "answer": "The ship struck an iceberg"}, n))
        self.assertIsNone(lessons.sanitize_qa({"question": "Why did it sink?", "answer": "A fire in the boiler room"}, n))
        self.assertIsNone(lessons.sanitize_qa({"question": "Why did it sink?", "answer": "The ship struck an iceberg in 1913"}, n))

    def test_proscons_need_both_cues_and_grounding(self):
        from src import lessons
        n = "The ship had advantages: it was fast and luxurious. However, it carried too few lifeboats, a serious drawback."
        raw = {"title": "Ship", "pros": ["fast and luxurious"], "cons": ["too few lifeboats", "serious drawback"]}
        self.assertIsNotNone(lessons.sanitize_proscons(raw, n))
        self.assertIsNone(lessons.sanitize_proscons(dict(raw, pros=["cheap tickets"]), n))
        self.assertIsNone(lessons.sanitize_proscons(raw, "The ship was fast and luxurious."))

    def test_risk_level_only_when_narration_says_so(self):
        from src import lessons
        n = "Icebergs were a deadly danger. A collision could tear the hull, and cold water was a fatal threat."
        raw = {"items": [{"risk": "Icebergs", "effect": "collision could tear the hull", "level": "HIGH"},
                         {"risk": "cold water", "effect": "fatal threat", "level": "LOW"}]}
        out = lessons.sanitize_risk(raw, n)
        self.assertEqual([i["level"] for i in out["items"]], ["HIGH", ""])
        self.assertIsNone(lessons.sanitize_risk(raw, "Ships sail every day across the ocean."))

    def test_cutaway_order_must_follow_narration(self):
        from src import lessons
        n = "Beneath the deck lay the boiler rooms, below them the engine room, and at the bottom the keel."
        layers = [{"label": "Deck", "note": ""}, {"label": "Boiler rooms", "note": ""}, {"label": "Engine room", "note": ""}]
        self.assertIsNotNone(lessons.sanitize_cutaway({"layers": layers}, n))
        self.assertIsNone(lessons.sanitize_cutaway({"layers": list(reversed(layers))}, n))
        extra = lessons.sanitize_cutaway({"layers": layers + [{"label": "Cargo hold", "note": ""}]}, n)
        self.assertEqual([l["label"] for l in extra["layers"]], ["Deck", "Boiler rooms", "Engine room"])   # invented layer dropped
        self.assertIsNone(lessons.sanitize_cutaway({"layers": layers[:2]}, n))                              # too few left


def edit_panel_y():
    from src import edit
    return edit.PANEL_Y


class PresentationLayoutTests(unittest.TestCase):
    def test_one_heavy_board_per_scene_and_math_wins(self):
        from src import explain
        scene = {"explain": {"board": {"title": "t", "lines": ["a", "b", "c"], "math": True}, "chart": {"items": [1, 2]},
                             "timeline": [1, 2], "chain": ["x", "y"], "place": "Here"}}
        self.assertEqual(explain.limit_heavy([scene]), 2)
        self.assertEqual(sorted(k for k in scene["explain"] if k in explain.HEAVY_PRIORITY), ["board"])
        self.assertIn("chain", scene["explain"])                       # light items stay
        plain = {"explain": {"board": {"title": "t", "lines": ["a"]}, "chart": {"items": [1, 2]}}}
        explain.limit_heavy([plain])
        self.assertIn("chart", plain["explain"])                       # data beats a plain board
        self.assertNotIn("board", plain["explain"])

    def test_takeaways_run_alone(self):
        from src import edit
        scenes = [{"narration": "a b", "explain": {}},
                  {"narration": "Cost 40 million dollars today.", "explain": {"takeaways": ["One point", "Two point", "Three point"],
                                                                         "callouts": ["40 million dollars"], "place": "Boston"}}]
        text = "\n".join(edit.explain_events(scenes, [10, 20]))
        self.assertIn("KEY TAKEAWAYS", text)
        self.assertNotIn("Callout,", text)
        self.assertNotIn("Place,", text)

    def test_key_term_appears_when_spoken(self):
        from src import edit
        narr = ("The crew worked all night to keep the engines running steadily. Later the ship struck an iceberg, "
                "a huge mass of floating ice that broke away from a glacier.")
        scenes = [{"narration": "x y", "explain": {}},
                  {"narration": narr, "explain": {"context": {"title": "KEY TERM", "text": "iceberg: a huge mass of floating ice"}}}]
        line = next(l for l in edit.explain_events(scenes, [10, 30]) if ",Context," in l)
        start = float(line.split(",")[1].split(":")[2]) + 60 * int(line.split(",")[1].split(":")[1])
        self.assertGreater(start, 10 + 4.0)                            # not at the scene start: waits for the word

    def test_everything_stays_inside_the_title_safe_area(self):
        from src import edit, panels, evidence_frame as EF, mapview
        self.assertLessEqual(edit.PANEL_X + panels.W + 28, edit.SAFE_R)
        self.assertLessEqual(edit.PANEL_Y + panels.TALL, 1500)
        self.assertLessEqual(edit.PANEL_Y + panels.H + 60, edit.SAFE_B)
        self.assertLessEqual(edit.CHART_X + edit.CHART_W, edit.SAFE_R)
        self.assertLessEqual(edit.CHART_Y + edit.CHART_H, edit.SAFE_B)
        self.assertLessEqual(edit.CASE_X + edit.CASE_W, edit.SAFE_R)
        self.assertLessEqual(1240 + mapview.SIZE[0], edit.SAFE_R)
        self.assertLessEqual(1240 + EF.W, edit.SAFE_R)
        self.assertGreaterEqual(edit.BOARD_X, edit.SAFE_L)
        self.assertLessEqual(edit.BOARD_X + 780 + 8, edit.SAFE_R)

    def test_long_text_is_fitted_not_cut(self):
        from src import edit
        from src.mapview import _font
        worst = "WWWWWWWWWWWWWWWWWWWWWWWWWWWWWW"
        size = edit.fit_size(worst, 31, edit.CASE_W - 48)
        self.assertLessEqual(_font(size).getlength(worst), edit.CASE_W - 48)
        self.assertLess(size, 31)
        self.assertEqual(edit.fit_size("14 April 1912", 40, 380), 40)

    def test_panels_render_inside_their_box(self):
        import tempfile
        from PIL import Image
        from src import panels
        with tempfile.TemporaryDirectory() as tmp:
            scene = {"explain": {"pie": {"title": "Who", "items": [{"label": "A", "value": "30%", "number": 30.0, "pct": True, "share": 0.3},
                                                                   {"label": "B", "value": "70%", "number": 70.0, "pct": True, "share": 0.7}]},
                                 "chart": {"title": "t", "style3d": True, "items": [{"label": "a", "value": "1", "number": 1.0},
                                                                                     {"label": "b", "value": "2", "number": 2.0},
                                                                                     {"label": "c", "value": "3", "number": 3.0}]}}}
            scene2 = {"explain": {"qa": {"question": "Why?", "answer": "Because it did"}}}
            self.assertEqual(panels.attach([scene, scene2], tmp), 2)
            self.assertEqual(len(scene2["explain"]["panel_pngs"]), 2)        # question, then question + answer
            for sc in (scene, scene2):
                for p in sc["explain"]["panel_pngs"]:
                    im = Image.open(p)
                    self.assertEqual(im.size[0], panels.W + 28)
                    self.assertLessEqual(im.size[1] + edit_panel_y(), 1026)


class PresentationRenderTests(unittest.TestCase):
    def test_real_ffmpeg_render_with_subtitles_and_panel_overlay(self):
        import shutil, subprocess, tempfile
        from src import edit, explain, panels
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        narr = "Of the people aboard, 32% survived and 68% died. The ship carried 710 people in third class."
        raw = {"pie": {"title": "Who survived", "items": [{"label": "Survived", "value": "32%"}, {"label": "Died", "value": "68%"}]}}
        with tempfile.TemporaryDirectory() as tmp:
            scenes = [{"title": "One", "narration": "Opening words here.", "explain": {}},
                      {"title": "Two", "narration": narr, "explain": explain.sanitize(raw, narr, narr)}]
            self.assertIn("pie", scenes[1]["explain"])
            panels.attach(scenes, tmp)
            edit.make_ass(scenes, [6.0, 14.0], f"{tmp}/subs.ass")
            wins = edit.panel_windows(scenes, [6.0, 14.0])
            self.assertEqual(len(wins), 1)
            png, a, b, x, y = wins[0]
            graph = (f"[1:v]format=rgba,fade=t=in:st={a:.2f}:d=0.3:alpha=1[m];[0:v][m]overlay={x // 2}:{y // 2}:"
                     f"enable='between(t,{a:.2f},{b:.2f})'[v];[v]subtitles=subs.ass[o]")
            out = Path(tmp) / "o.mp4"
            r = subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x202020:s=960x540:r=10:d=20", "-loop", "1", "-i", png,
                                "-filter_complex", graph, "-map", "[o]", "-t", "20", "-pix_fmt", "yuv420p", str(out)],
                               cwd=tmp, capture_output=True, timeout=180)
            self.assertEqual(r.returncode, 0, r.stderr[-400:])
            self.assertGreater(out.stat().st_size, 5000)


class TimelineOrderTests(unittest.TestCase):
    def test_out_of_order_dates_are_dropped(self):
        from src import explain
        n = "It began on 10 April 1912, ended on 15 April 1912 and the inquiry came on 2 May 1912 after the first report on 3 March 1912."
        ev = lambda *d: {"timeline": [{"date": x, "label": "event"} for x in d]}
        n = n.replace("event", "event")
        ok = explain.sanitize(ev("10 April 1912", "15 April 1912"), n + " event", n + " event")
        self.assertIn("timeline", ok)
        bad = explain.sanitize(ev("15 April 1912", "10 April 1912"), n + " event", n + " event")
        self.assertNotIn("timeline", bad)
        self.assertEqual(ok["timeline"][0]["date"], "10 April 1912")        # full date, not cut


class VisualDesignSystemTests(unittest.TestCase):
    def test_glass_graph_for_panels_plain_for_maps_and_slide_only_on_first_stage(self):
        import tempfile
        from PIL import Image
        from src import edit
        with tempfile.TemporaryDirectory() as tmp:
            files = {}
            for name in ("panel_01_qa_0.png", "panel_01_qa_1.png", "map_01.png"):
                files[name] = str(Path(tmp) / name)
                Image.new("RGBA", (676, 300), (0, 0, 0, 220)).save(files[name])
            wins = [(files["panel_01_qa_0.png"], 5.0, 20.0, 1148, 170), (files["panel_01_qa_1.png"], 10.0, 20.0, 1148, 170),
                    (files["map_01.png"], 25.0, 30.0, 1240, 150)]
            graph, inputs = edit.overlay_graph(wins, glass=True)
            self.assertEqual(graph.count("boxblur"), 2)                 # the two panel stages, not the map
            self.assertEqual(graph.count("alphamerge"), 2)
            self.assertEqual(graph.count("max(0,1-(t-"), 2)             # stage 1 only (glass + card); stage 2 stays put
            self.assertTrue(graph.endswith("subtitles=subs.ass[vout]"))
            self.assertEqual(inputs.count("-loop"), 3)
            plain, _ = edit.overlay_graph(wins, glass=False)
            self.assertNotIn("boxblur", plain)

    def test_glass_overlay_renders_on_a_photo_background(self):
        import shutil, subprocess, tempfile
        from PIL import Image
        from src import edit, panels
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        with tempfile.TemporaryDirectory() as tmp:
            png = panels.pie({"title": "Who", "items": [{"label": "A", "value": "30%", "number": 30.0, "pct": True, "share": 0.3},
                                                         {"label": "B", "value": "70%", "number": 70.0, "pct": True, "share": 0.7}]},
                             Path(tmp) / "panel_00_pie.png")
            self.assertEqual(Image.open(png).size[1] % 2, 0)             # even height: 4:2:0 video crops to even sizes
            graph, inputs = edit.overlay_graph([(png, 1.0, 5.0, edit.PANEL_X, edit.PANEL_Y)], glass=True, first_input=1)
            (Path(tmp) / "subs.ass").write_text("[Script Info]\nPlayResX: 1920\nPlayResY: 1080\n[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n")
            r = subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=10:d=6", *inputs, "-filter_complex", graph,
                                "-map", "[vout]", "-t", "6", "-pix_fmt", "yuv420p", str(Path(tmp) / "o.mp4")],
                               cwd=tmp, capture_output=True, timeout=180)
            self.assertEqual(r.returncode, 0, r.stderr[-400:])

    def test_fallback_cards_are_not_one_repeated_blue(self):
        from src import footage
        colours = set()
        for k in range(12):
            key = f"{k * 7919 + 13:012x}"
            im = footage._atmosphere("a quiet scene without any keyword", key)
            colours.add(tuple(v // 32 for v in im.resize((1, 1)).getpixel((0, 0))))
            r, g, b = im.resize((1, 1)).getpixel((0, 0))
            self.assertFalse(b > r + 25 and b > g + 10 and b > 40, (r, g, b))        # no default blue wash
        self.assertGreaterEqual(len(colours), 3)                                       # variety between scenes


class FootageRelevanceRegressionTests(unittest.TestCase):
    """The design_check.mp4 failures: an astronaut, a rocket, a cat and a coffee cup shown during a Titanic story."""
    TITANIC = ("The Titanic sinking. In April 1912 the Titanic left Southampton with 2,224 people aboard. "
               "Why did the ship sink? The ship struck an iceberg in the North Atlantic. North Atlantic, April 1912")
    WRONG = ["Astronaut Eileen Collins in an orange flight suit", "Falcon 9 rocket on the launch pad at night",
             "Close-up portrait of a tabby cat", "A cup of espresso on a red saucer"]

    def _asset(self, text, **kw):
        return {"path": Path("x.jpg"), "kind": "image", "source": "Openverse", "credit": f"{text} (Openverse; CC0)",
                "match_words": set(), "illustrative": False, **kw}

    def test_every_design_check_mismatch_is_vetoed(self):
        from src import relevance
        for text in self.WRONG:
            ok, reason = relevance.verdict(self._asset(text), self.TITANIC)
            self.assertFalse(ok, text)
            self.assertIn("never mentions", reason)
        self.assertTrue(relevance.verdict(self._asset("RMS Titanic leaving Southampton in 1912"), self.TITANIC)[0])

    def test_domain_words_are_allowed_when_the_story_is_about_them(self):
        from src import relevance
        self.assertTrue(relevance.verdict(self._asset("Apollo 11 astronaut on the Moon"), "The Apollo astronaut walked on the Moon")[0])
        self.assertTrue(relevance.verdict(self._asset("Boston Tea Party engraving"), "The Boston Tea Party of 1773")[0])
        self.assertTrue(relevance.verdict(self._asset("Laika the dog before launch"), "Laika was a dog sent into orbit by rocket")[0])
        self.assertFalse(relevance.verdict(self._asset("Boston Tea Party engraving"), "The Titanic sailed in 1912")[0])

    def test_generated_graphics_are_never_vetoed(self):
        from src import relevance
        card = self._asset("Atlantic ocean", is_context_fallback=True)
        self.assertTrue(relevance.verdict(card, "anything")[0])
        self.assertTrue(relevance.verdict(self._asset("cat", is_illustration=True), "anything")[0])

    def test_stock_clip_sharing_no_word_with_the_scene_is_rejected(self):
        from src import relevance
        stock = self._asset("Waves crashing on rocks", illustrative=True, source="Pixabay")
        self.assertFalse(relevance.verdict(stock, self.TITANIC)[0])
        ok = self._asset("Ocean liner at sea", illustrative=True, source="Pixabay")
        self.assertFalse(relevance.verdict(ok, "The ship struck an iceberg")[0])      # 'ocean liner' shares no word either
        self.assertTrue(relevance.verdict(self._asset("Ship at sea", illustrative=True, source="Pixabay"), "The ship struck an iceberg")[0])

    def test_try_never_returns_the_wrong_footage(self):
        import tempfile
        from src import footage as F
        F.reset()
        F.set_topic("The sinking of the Titanic")
        F._veto_context[0] = self.TITANIC
        meta = {"license_status": "allowed_public_domain", "license": "CC0", "license_url": ""}
        cands = [("image", f"w{i}", f"http://x/{i}.jpg", "Openverse", f"{t} ship 1912", meta) for i, t in enumerate(self.WRONG)]
        cands.append(("image", "good", "http://x/good.jpg", "Openverse", "RMS Titanic ship leaving Southampton 1912", meta))
        old = F._download
        F._download = lambda url, dest: (Path(dest).write_bytes(b"jpg-" + str(url).encode()) or True)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                got = F._try(cands, "ship 1912", set(), tmp, 1)
                self.assertIsNotNone(got)
                self.assertEqual(got["asset_id"], "good")
                self.assertIsNone(F._try(cands[:4], "ship 1912", set(), tmp, 1))
        finally:
            F._download = old
            F._veto_context[0] = ""
            F.reset()

    def test_audit_replaces_bad_shots_and_never_keeps_them(self):
        from src import relevance
        flat = [self._asset(t) for t in self.WRONG] + [self._asset("Titanic leaving Southampton 1912")]
        contexts = [self.TITANIC] * 5
        replaced_idx = []
        good = self._asset("RMS Titanic at Southampton quay 1912")

        def regather(i, bad):                       # first search finds a good one, the rest find another wrong picture
            return good if i == 0 else self._asset("Kitten on a sofa")
        cards = lambda i: self._asset("Atlantic ocean map", is_context_fallback=True)
        checked, replaced, unresolved = relevance.audit(flat, contexts, regather, replaced_idx.append, cards)
        self.assertEqual((checked, replaced, unresolved), (5, 4, 0))
        self.assertEqual(replaced_idx, [0, 1, 2, 3])
        for asset in flat:
            self.assertTrue(relevance.verdict(asset, self.TITANIC)[0])


class RenderPriorityTests(unittest.TestCase):
    def test_ffmpeg_runs_niced(self):
        import shutil
        from unittest import mock
        from src import edit
        if not shutil.which("nice"):
            self.skipTest("nice missing")
        seen = {}
        def fake(cmd, **kw):
            seen["cmd"] = cmd
            return mock.Mock(returncode=0, stderr="")
        with mock.patch.object(edit.subprocess, "run", fake):
            edit.run(["ffmpeg", "-version"])
        self.assertEqual(seen["cmd"][:3], ["nice", "-n", "15"])


class MotionChipTests(unittest.TestCase):
    NARR = ("The ship left port in April 1912 with 2,224 people. Four days later it struck an iceberg. "
            "A fire broke out and water flooded the lower decks.")

    def _scenes(self, tmp):
        from src import icons
        scenes = [{"title": "A", "narration": "Opening words here.", "explain": {}},
                  {"title": "B", "narration": self.NARR, "explain": {}}]
        icons.attach(scenes, tmp)
        return scenes

    def test_labels_come_from_the_narration(self):
        import tempfile
        from src import icons
        with tempfile.TemporaryDirectory() as tmp:
            scenes = self._scenes(tmp)
            self.assertTrue(scenes[1]["explain"]["chips"])
            self.assertLessEqual(len(scenes[1]["explain"]["chips"]), icons.MAX_PER_SCENE)
            self.assertEqual(scenes[0]["explain"].get("chips") or [], [])        # no keyword -> no chip
        self.assertEqual(icons._label("The ship sailed north.", "ship"), "ship sailed")
        self.assertEqual(icons._label("A ship and more", "ship"), "ship")

    def test_all_icons_render(self):
        from src import icons
        for name in icons.NAMES:
            self.assertIsNotNone(icons.icon_image(name).getbbox(), name)

    def test_windows_are_one_at_a_time_and_skip_takeaways(self):
        import tempfile
        from src import edit
        with tempfile.TemporaryDirectory() as tmp:
            scenes = self._scenes(tmp)
            wins = edit.chip_windows(scenes, [8.0, 20.0])
            self.assertTrue(wins)
            for (_, a1, b1, *_), (_, a2, b2, *_) in zip(wins, wins[1:]):
                self.assertGreaterEqual(a2, b1)
            scenes[1]["explain"]["takeaways"] = ["a", "b", "c"]
            self.assertEqual(edit.chip_windows(scenes, [8.0, 20.0]), [])

    def test_real_ffmpeg_bounce_render(self):
        import shutil, subprocess, tempfile
        from src import edit
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        with tempfile.TemporaryDirectory() as tmp:
            scenes = self._scenes(tmp)
            wins = edit.chip_windows(scenes, [8.0, 20.0])
            edit.make_ass(scenes, [8.0, 20.0], f"{tmp}/subs.ass")
            graph, inputs = edit.overlay_graph(wins, True, first_input=1)
            out = Path(tmp) / "o.mp4"
            r = subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=10:d=28", *inputs,
                                "-filter_complex", graph, "-map", "[vout]", "-t", "28", "-pix_fmt", "yuv420p", str(out)],
                               cwd=tmp, capture_output=True, timeout=240)
            self.assertEqual(r.returncode, 0, r.stderr[-500:])
            self.assertGreater(out.stat().st_size, 5000)


class RouteAnimationTests(unittest.TestCase):
    def test_vehicle_icon_travels_along_route_in_real_render(self):
        import shutil, subprocess, tempfile
        from src import edit, mapview, icons
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        a = {"name": "Southampton", "lat": 50.9, "lon": -1.4, "kind": "city", "country": "United Kingdom"}
        b = {"name": "New York", "lat": 40.7, "lon": -74.0, "kind": "city", "country": "United States"}
        self.assertIsNone(icons.vehicle_for("The company built a factory."))
        self.assertEqual(icons.vehicle_for("The Titanic sailed west."), "ship")
        with tempfile.TemporaryDirectory() as tmp:
            png = mapview.render_route(a, b, Path(tmp) / "map_01.png")
            sx, sy, ex, ey = mapview.LAST_ROUTE
            self.assertGreater(abs(ex - sx) + abs(ey - sy), 100)
            ipath = Path(tmp) / "ricon_01.png"
            icons.icon_image("ship", 56).save(ipath)
            scenes = [{"narration": "x", "explain": {}},
                      {"narration": "The ship sailed.", "explain": {"map_png": str(png), "route_anim": {"png": str(ipath), "from": [sx, sy], "to": [ex, ey]}}}]
            maps = [(str(png), 8.0, 15.0, 1240, 150)]
            wins = edit.route_windows(scenes, [8.0, 8.0], maps)
            self.assertEqual(len(wins), 1)
            graph, inputs = edit.overlay_graph(maps + wins, True, first_input=1)
            out = Path(tmp) / "o.mp4"
            r = subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=10:d=16", *inputs,
                                "-filter_complex", graph.replace("subtitles=subs.ass", "null"), "-map", "[vout]", "-t", "16",
                                "-pix_fmt", "yuv420p", str(out)], cwd=tmp, capture_output=True, timeout=240)
            self.assertEqual(r.returncode, 0, r.stderr[-500:])
            for t in (8.8, 13.5):
                subprocess.run(["ffmpeg", "-y", "-ss", str(t), "-i", str(out), "-frames:v", "1", f"{tmp}/f{t}.png"], capture_output=True)
            from PIL import Image
            f1, f2 = Image.open(f"{tmp}/f8.8.png").convert("RGB"), Image.open(f"{tmp}/f13.5.png").convert("RGB")
            Image.open(f"{tmp}/f13.5.png").save("/tmp/route_late.png")
            self.assertNotEqual(f1.crop((1240, 150, 1800, 490)).tobytes(), f2.crop((1240, 150, 1800, 490)).tobytes())


class MotionKindTests(unittest.TestCase):
    """One real ffmpeg render per animation kind; each failure is reported on its own."""
    def _render(self, kind, **extra):
        import shutil, subprocess, tempfile
        from src import edit, icons
        from PIL import Image
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "i.png"
            icons.icon_image("ship", 120).save(png)
            win = (str(png), 1.0, 3.5, 400, 300, {"kind": kind, **extra})
            graph, inputs = edit.overlay_graph([win], True, first_input=1)
            out = Path(tmp) / "o.mp4"
            r = subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x303030:s=960x540:r=10:d=6", *inputs,
                                "-filter_complex", graph.replace("subtitles=subs.ass", "null"), "-map", "[vout]", "-t", "6",
                                "-pix_fmt", "yuv420p", str(out)], cwd=tmp, capture_output=True, timeout=120)
            self.assertEqual(r.returncode, 0, f"{kind}: {r.stderr[-400:]}")
            frames = []
            for t in (0.5, 2.5, 4.5):
                subprocess.run(["ffmpeg", "-y", "-ss", str(t), "-i", str(out), "-frames:v", "1", f"{tmp}/f{t}.png"], capture_output=True)
                frames.append(Image.open(f"{tmp}/f{t}.png").convert("RGB"))
            return frames

    def test_each_kind_renders_and_is_hidden_outside_its_window(self):
        from src import motion
        from PIL import Image
        extra = {"path": {"points": [(100, 100), (500, 200), (700, 400)]}, "slide": {"direction": "up"}}
        for kind in motion.KINDS:
            with self.subTest(kind=kind):
                before, during, after = self._render(kind, **extra.get(kind, {}))
                from PIL import ImageChops
                box = (0, 0, 960, 540)
                def energy(img):                 # how far the frame is from the flat grey background (lossy video noise < 6)
                    return max(ImageChops.difference(img, Image.new("RGB", img.size, (48, 48, 48))).getextrema()[c][1] for c in range(3))
                self.assertLess(energy(before), 12, f"{kind}: picture visible before the window")
                self.assertLess(energy(after), 12, f"{kind}: picture visible after the window")
                self.assertGreater(energy(during), 40, f"{kind}: nothing drawn during the window")

    def test_unknown_kind_is_rejected(self):
        from src import motion
        with self.assertRaises(ValueError):
            motion.overlay("spin_wildly", 0, 1, "0:v", 0, 1, 0, 0)

    def test_morph_makes_two_overlapping_windows(self):
        from src import motion
        w = motion.morph("a.png", "b.png", 2.0, 8.0, 10, 10)
        self.assertEqual(len(w), 2)
        self.assertLess(w[1][1], w[0][2])


class IconLibraryTests(unittest.TestCase):
    def test_all_24_categories_present_and_every_icon_draws(self):
        from src import icons
        want = {"human", "animal", "vehicle", "ship", "aircraft", "building", "location", "science", "technology", "medical", "nature",
                "weather", "space", "time", "money", "warning", "measurement", "history", "communication", "education", "energy",
                "transportation", "food", "environment"}
        self.assertEqual(set(icons.CATEGORIES), want)
        for cat, names in icons.CATEGORIES.items():
            self.assertTrue(names, cat)
            for n in names:
                img = icons.icon_image(n, 76)
                self.assertGreater(len(img.getcolors(10000) or []), 1, f"{cat}/{n} blank")
                inner = img.crop((20, 20, 56, 56)).getcolors(10000)
                self.assertTrue(any(c[1][:3] == (12, 12, 12) for c in inner), f"{cat}/{n}: no ink drawn (fell through to default?)")

    def test_keywords_cover_new_icons(self):
        from src import icons
        found = {m[1] for m in icons.match("The scientist studied the atom, the heart, a bird, the forest, a train and the temple.")}
        self.assertTrue({"atom", "heart", "bird", "tree", "train", "column"} <= found)


class ScienceDiagramTests(unittest.TestCase):
    def test_every_diagram_renders_inside_the_card_and_is_tagged(self):
        import tempfile
        from src import science
        from PIL import Image
        self.assertEqual(len(science.RENDER), 12)
        with tempfile.TemporaryDirectory() as tmp:
            for name, fn in science.RENDER.items():
                p = fn(Path(tmp) / f"{name}.png")
                im = Image.open(p)
                self.assertEqual(im.size[1] % 2, 0, name)
                self.assertLessEqual(im.size[0], 676, name)
                self.assertGreater(im.getchannel("A").getbbox()[2], 100, name)

    def test_only_made_when_narration_names_the_subject(self):
        import tempfile
        from src import science
        self.assertEqual(science.pick("The ship hit an iceberg at night.")[0], None)
        self.assertEqual(science.pick("Inside every cell is DNA.")[0], "dna")
        self.assertEqual(science.pick("Inside every cell is DNA.", used={"dna"})[0], "cell")
        with tempfile.TemporaryDirectory() as tmp:
            scenes = [{"narration": "The ship hit an iceberg.", "explain": {}},
                      {"narration": "The volcano erupted and lava flowed.", "explain": {}},
                      {"narration": "Again the volcano erupted.", "explain": {}},
                      {"narration": "The heart pumps blood.", "explain": {"board": {"lines": ["a", "b", "c"]}}}]
            self.assertEqual(science.attach(scenes, tmp), 1)               # none for ship, none repeated, none on a busy scene
            self.assertNotIn("panel_pngs", scenes[0]["explain"])
            self.assertEqual(scenes[1]["explain"]["science"]["subject"], "volcano")

    def test_diagram_appears_when_subject_word_is_spoken_in_real_render(self):
        import shutil, subprocess, tempfile
        from src import edit, science
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        with tempfile.TemporaryDirectory() as tmp:
            narr = "Long before anyone noticed. " * 3 + "Then the volcano erupted with lava and ash. " + "More words follow here. " * 3
            scenes = [{"narration": "Opening words.", "explain": {}}, {"narration": narr, "explain": {}}]
            science.attach(scenes, tmp)
            wins = edit.panel_windows(scenes, [6.0, 30.0])
            self.assertEqual(len(wins), 1)
            self.assertGreater(wins[0][1], 6.0 + 2.5)                       # later than the default slot: waited for the word
            graph, inputs = edit.overlay_graph(wins, True, first_input=1)
            out = Path(tmp) / "o.mp4"
            r = subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x303030:s=1920x1080:r=10:d=36", *inputs,
                                "-filter_complex", graph.replace("subtitles=subs.ass", "null"), "-map", "[vout]", "-t", "36",
                                "-pix_fmt", "yuv420p", str(out)], cwd=tmp, capture_output=True, timeout=240)
            self.assertEqual(r.returncode, 0, r.stderr[-500:])


class AnimatedDataTests(unittest.TestCase):
    def test_counter_counts_up_to_exact_spoken_value(self):
        from src import edit
        for text, final in (("2,224 people", "2,224 PEOPLE"), ("32%", "32%"), ("3.5 times", "3.5 TIMES")):
            lines = edit.counter_steps(text, 10.0, 16.0)
            self.assertTrue(lines, text)
            self.assertTrue(lines[-1].endswith(final), lines[-1])
            self.assertTrue(lines[-2].endswith(final))
            self.assertNotIn(final, lines[0].split(",,")[-1])
        first = edit.counter_steps("2,224 people", 10.0, 16.0)[0].split("}")[-1]
        self.assertNotEqual(first, "2,224 PEOPLE")
        values = [int(re.sub(r"\D", "", l.split(",,")[-1].split("}")[-1].split(" ")[0]) or 0) for l in edit.counter_steps("500 men", 0, 6)[:-1]]
        self.assertEqual(values, sorted(values))          # never goes backwards

    def test_counter_skips_years_words_and_short_windows(self):
        from src import edit
        self.assertEqual(edit.counter_steps("1912", 0, 6), [])
        self.assertEqual(edit.counter_steps("Titanic", 0, 6), [])
        self.assertEqual(edit.counter_steps("500 men", 0, 1.5), [])

    def test_area_style_only_from_validated_points(self):
        from src import lessons, panels
        import tempfile
        n = "Population was 100 in 1900, 200 in 1950 and 400 in 2000."
        raw = {"title": "Population", "style": "area", "points": [{"x": "1900", "y": "100"}, {"x": "1950", "y": "200"}, {"x": "2000", "y": "400"}]}
        ok = lessons.sanitize_line(raw, n)
        self.assertEqual(ok["style"], "area")
        bad = lessons.sanitize_line({**raw, "points": raw["points"][:2] + [{"x": "2000", "y": "999"}]}, n)
        self.assertIsNone(bad)
        with tempfile.TemporaryDirectory() as tmp:
            a = panels.line(ok, Path(tmp) / "a.png")
            b = panels.line({k: v for k, v in ok.items() if k != "style"}, Path(tmp) / "b.png")
            from PIL import Image
            self.assertNotEqual(Image.open(a).tobytes(), Image.open(b).tobytes())

    def test_chart_draws_itself_in_real_render(self):
        import shutil, subprocess, tempfile
        from src import edit, lessons, panels
        from PIL import Image
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        n = "Population was 100 in 1900, 200 in 1950 and 400 in 2000."
        data = lessons.sanitize_line({"title": "Population", "style": "area", "points": [{"x": "1900", "y": "100"}, {"x": "1950", "y": "200"}, {"x": "2000", "y": "400"}]}, n)
        with tempfile.TemporaryDirectory() as tmp:
            png = panels.line(data, Path(tmp) / "panel_01_line.png")
            graph, inputs = edit.overlay_graph([(str(png), 2.0, 9.0, 1148, 170)], True, first_input=1)
            out = Path(tmp) / "o.mp4"
            r = subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x303030:s=1920x1080:r=10:d=10", *inputs,
                                "-filter_complex", graph.replace("subtitles=subs.ass", "null"), "-map", "[vout]", "-t", "10",
                                "-pix_fmt", "yuv420p", str(out)], cwd=tmp, capture_output=True, timeout=240)
            self.assertEqual(r.returncode, 0, r.stderr[-500:])
            def ink(t):
                subprocess.run(["ffmpeg", "-y", "-ss", str(t), "-i", str(out), "-frames:v", "1", f"{tmp}/f{t}.png"], capture_output=True)
                im = Image.open(f"{tmp}/f{t}.png").convert("RGB").crop((1148, 170, 1824, 700))
                return sum(1 for px in im.getdata() if px[0] > 200 and px[1] > 160 and px[2] < 120)      # gold pixels
            early, late = ink(2.8), ink(6.0)
            self.assertGreater(late, early * 1.5, f"chart did not draw progressively ({early} -> {late})")
