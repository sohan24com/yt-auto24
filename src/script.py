import re
import time
from .common import cfg, gemini, load_insights


def words(scenes):
    return sum(len(str(s.get("narration") or "").split()) for s in scenes if isinstance(s, dict))


def _clean_scenes(script):
    """Drop non-dict scene entries and make sure every scene has a string narration."""
    if isinstance(script, dict) and isinstance(script.get("scenes"), list):
        cleaned = []
        for scene in script["scenes"]:
            if isinstance(scene, dict):
                scene["narration"] = str(scene.get("narration") or "")
                cleaned.append(scene)
        script["scenes"] = cleaned
    return script


# Slow, somber narration runs near two words per second; keep scenes close to 45 seconds.
SCENE_WORD_CAP = 88
SCENE_WORD_SLACK = 6  # lets a slightly long sentence through instead of losing it


def _whole_sentences(text, room):
    """Keep only complete sentences that fit inside the remaining scene budget."""
    import re
    kept, used = [], 0
    for sentence in re.split(r"(?<=[.!?])\s+", " ".join(str(text).split())):
        size = len(sentence.split())
        if not size or not sentence.endswith((".", "?", "!")) or used + size > room:
            break
        kept.append(sentence)
        used += size
    return " ".join(kept)


def expand_script(topic, script):
    """Lengthen the short scenes of a draft without rewriting the rest of it.

    Existing sentences stay untouched, so hooks, loops, visual anchors and the
    outro survive. Returns a new script, or the original if nothing usable came back.
    """
    import copy, json, math, re
    scenes = script.get("scenes", []) if isinstance(script, dict) else []
    if len(scenes) < 3:
        return script
    need = int(cfg()["video"]["words_min"]) - words(scenes)
    # Scene 1 (hook) and the last scene (outro) keep their short form.
    rooms = {}
    for index in range(1, len(scenes) - 1):
        room = SCENE_WORD_CAP - len(scenes[index]["narration"].split())
        if room >= 8:
            rooms[index] = room
    if need <= 0 or not rooms:
        return script
    share = min(1.0, need * 1.2 / sum(rooms.values()))
    payload = [{"number": index + 1, "title": scenes[index].get("title", ""),
                "add_words": min(room, max(12, math.ceil(room * share))), "max_words": room,
                "narration": scenes[index]["narration"]}
               for index, room in rooms.items()]
    prompt = f"""A documentary narration is too short. Write extra sentences for the listed scenes only.
Topic: {topic['topic']}
Angle: {topic['angle']}
Rules:
- For every listed scene write about add_words NEW words, never more than max_words,
  as one to three short complete sentences.
- Your text is inserted immediately before that scene's final sentence, so it must read naturally there.
- Add context, cause and effect, consequences, or what the evidence cannot establish about that same scene.
- Do not repeat or rewrite existing sentences. Do not introduce new names, quotations, dates or numbers
  unless you are certain they are documented. Never invent facts.
Return ONLY JSON: {{"additions":[{{"number":2,"text":""}}]}}
SCENES:
{json.dumps(payload, ensure_ascii=False)}"""
    result = gemini(prompt, temperature=0.4, max_output_tokens=8192, max_completion_tokens=4096)
    rows = result.get("additions") if isinstance(result, dict) else None
    expanded = copy.deepcopy(script)
    done = set()
    for row in rows if isinstance(rows, list) else []:
        try:
            index = int(row["number"]) - 1
            text = row["text"]
        except (KeyError, TypeError, ValueError):
            continue
        if index not in rooms or index in done or not isinstance(text, str):
            continue
        addition = _whole_sentences(text, rooms[index] + SCENE_WORD_SLACK)
        narration = expanded["scenes"][index]["narration"].strip()
        if not addition or addition in narration:
            continue
        parts = re.split(r"(?<=[.!?])\s+", narration)
        parts.insert(len(parts) - 1 if len(parts) > 1 else len(parts), addition)
        expanded["scenes"][index]["narration"] = " ".join(parts)
        done.add(index)
    return expanded if done else script


def write_script(topic, validation_feedback=None, previous_draft=None):
    c = cfg()
    v = c["video"]
    lessons = "\n".join("- " + l for l in load_insights().get("lessons", []))
    feedback = "\n".join("- " + str(p) for p in (validation_feedback or [])) or "- none"
    target_total = (int(v["words_min"]) + int(v["words_max"])) // 2
    progression_budget = max(8, round((target_total - 38) / 16))
    prompt = f"""Write an original, rigorous 9-12 minute English documentary narration using one evidence-led story blueprint.
Channel tone: {c['channel']['tone']}.
Topic: {topic['topic']}
Angle: {topic['angle']}

STORY CONTRACT
- Create exactly 18 numbered scenes in exactly three acts: Act I scenes 1-5; Act II scenes 6-14; Act III scenes 15-18.
- Scene 1 is a standalone cold-open hook: one truthful sentence of 8 to 11 words (never fewer than 7), no greeting, no channel intro.
  HARD LIMIT: Scene 1 narration is that single sentence and nothing else; spoken aloud it must take under 4.5 seconds,
  so use short plain words, no long names or numbers, no commas. Best hook shapes: a shocking consequence ("One volcano starved a continent."),
  a precise impossible-sounding fact, or a question whose answer the film delivers. Put names and detail in Scene 2.
  It must open a specific, evidence-linked question answered later. It is the entire hook scene, not a paragraph that runs past five seconds.
  The opening should make viewers care about the stakes and tease one surprising fact only when it is supported by a source linked to Scene 1.
  The first eight seconds use four distinct, narration-matched visual beats, a restrained impact at frame one, and a short riser; no generic montage.
- SPOKEN STYLE: write for the ear, as a gifted storyteller talking to one person. Mostly short sentences of 6-16 words with an
  occasional longer one for rhythm; contractions (it's, didn't, here's); address the viewer as "you" now and then; ask a real
  question at moments of tension; use concrete, sensory detail and cause-and-effect ("so", "but", "which meant"). Use commas and
  dashes where a speaker would breathe. No lists, brackets, abbreviations, semicolons or stock phrases such as "Interestingly".
- PLAIN LANGUAGE FOR EVERY VIEWER: short, concrete sentences; when a technical or unfamiliar term is needed, explain it in
  a few everyday words right where it first appears (e.g. "the boiling point, the temperature where water turns to steam");
  prefer common words over jargon; keep every fact exactly as researched, never simplify by changing a number, date or cause.
- FIRST 30 SECONDS (scenes 1-2) decide whether people keep watching. Scene 2 must open by deepening the hook with the single
  most striking source-supported fact or consequence, then say in one plain sentence exactly what the viewer will learn by the end
  (specific, never vague, never more than the chapters deliver), and finish with a small unanswered question that scene 3 answers.
  No slow background, no definitions, no "welcome" or "in this video" before the first reveal.
- The central_question, title_promise and opening narration must describe the same documented story.
  Add hook_text: a truthful 3-5 word on-screen phrase drawn from the spoken opening.
- Act I establishes the object, stakes and investigation; Act II develops evidence and complications; Act III delivers the evidence-bounded answer, meaning and concise natural CTA.
- Create 1-3 open loops, each with a unique ID, opening scene, question and a later explicit payoff scene before scene 18.
- Scene 1 MUST set opens_loop to a non-empty list and open_loops[0].opened_scene MUST be 1.
- Every scene must move the story forward with new information, a reveal, an obstacle, a consequence or a payoff.
- Deliver a specific reveal, answer, consequence or loop payoff about every 30-60 seconds; avoid repeating established facts or filler.
- Plan 20-45 seconds of spoken progression for scenes 2-17. Scene 18 is a concise 5-20 second outro. Put a target_duration_seconds estimate in each plan; actual audio timing is checked after voice generation.
- Use a pattern interrupt only when it clarifies or changes the viewer's understanding; do not add empty spectacle.
- Deliver a satisfying resolution in scene 17, then a brief thank-you/Like/Comment/Subscribe/related-next-video invitation in scene 18.
- End scene 17 by resolving the central question and stating what the evidence still cannot establish; make the final line memorable without exaggeration.
- NARRATION LENGTH IS A HARD CONSTRAINT: target {target_total} words total; never exceed {v['words_max']} words.
  Scene 1 must be one standalone sentence of 6-12 words. Scene 18 should be a concise 20-30 word outro.
  Scenes 2-17 should average about {progression_budget} words each. Cut repetition and decorative filler before
  removing evidence, causality, uncertainty, or story payoffs. Count narration only, not the storyboard fields.

EVIDENCE AND HONESTY
- Facts must be checkable and linked to research; distinguish observed evidence, published interpretation, hypothesis and unknown.
- Never invent names, quotations, dates, numbers, source links, or certainty. Qualify unresolved disputes.
- Use a truthful, surprising reveal supported by evidence, not a fabricated twist.
- The later claim-to-source checker attaches source IDs; leave each scene's evidence_ids as [] in this draft.
- Do not restate the same fact in multiple scenes unless the later repetition adds a consequence or payoff.

SCENE-BY-SCENE STORYBOARD
For every scene return: number, act (1/2/3), title, narration, story_purpose, story_progress, causal_link, visual_anchor, emotion,
opens_loop (list of IDs), pays_off (list of IDs), pattern_interrupt, information_reveal,
target_duration_seconds, evidence_ids, visuals (4 stock search phrases) and visual_plan with:
description, camera_movement, footage_keywords (at least 2 concrete terms), animation, sound_effect,
music_mood and transition.
Clearly mark archival evidence vs illustrative/reconstructed imagery in visual descriptions. No unrelated visuals.

Return ONLY JSON:
{{"central_question":"","title_promise":"","hook_text":"","acts":[{{"name":"Act I — ...","scene_numbers":[1,2,3,4,5],"dramatic_question":""}},{{"name":"Act II — ...","scene_numbers":[6,7,8,9,10,11,12,13,14],"dramatic_question":""}},{{"name":"Act III — ...","scene_numbers":[15,16,17,18],"dramatic_question":""}}],
"open_loops":[{{"id":"L1","question":"","opened_scene":1,"payoff_scene":8}}],
"scenes":[{{"number":1,"act":1,"title":"","narration":"","story_purpose":"","story_progress":"","causal_link":"","visual_anchor":"","emotion":"","opens_loop":["L1"],"pays_off":[],"pattern_interrupt":"","information_reveal":"","target_duration_seconds":4,"evidence_ids":[],"visuals":["","","",""],"visual_plan":{{"description":"","camera_movement":"","footage_keywords":["",""],"animation":"","sound_effect":"","music_mood":"","transition":""}}}}]}}
VALIDATION FEEDBACK FROM THE PREVIOUS DRAFT (correct each item):
{feedback}
If feedback reports a word count, revise the narration materially to fit the hard limit; do not merely acknowledge it.
Lessons from channel analytics (apply only when consistent with evidence):
{lessons or '- none yet'}"""
    if isinstance(previous_draft, dict):
        import json
        prompt += ("\n\nREPAIR THIS PREVIOUS DRAFT. Keep its researched subject, evidence boundaries, and useful story structure. "
                   "Fix EVERY validation item; do not invent facts. Return the complete JSON.\nPREVIOUS DRAFT:\n" +
                   json.dumps(previous_draft, ensure_ascii=False))
    result = _clean_scenes(gemini(prompt, temperature=0.75))
    if isinstance(result, dict):
        from .story import align_visual_anchors, normalize_act_labels, reconcile_loop_references
        result = normalize_act_labels(result)
        result = align_visual_anchors(result)
        result = reconcile_loop_references(result)
        # Keep packaging promise anchored to the actual spoken cold open.
        # Repair mismatched metadata rather than discarding an otherwise valid script.
        if result.get("scenes"):
            import re
            opening = str(result["scenes"][0].get("narration", "")).strip()
            sentences = re.split(r"(?<=[.!?])\s+", opening, maxsplit=1)
            first_sentence = sentences[0].strip() if sentences else opening
            from .story import _tokens
            promise = str(result.get("title_promise", "")).strip()
            promise_terms = _tokens(promise)
            if promise_terms and len(promise_terms & _tokens(first_sentence)) < min(2, len(promise_terms)):
                if len(first_sentence) >= 12:
                    result["title_promise"] = first_sentence
                    print("Aligned title promise to the documented opening hook.")
        if not 3 <= len(str(result.get("hook_text", "")).split()) <= 5 and result.get("scenes"):
            result["hook_text"] = _hook_text(result["scenes"][0].get("narration", ""))
        result["story_schema_version"] = 1
        from .story import quality_score
        result["story_quality"] = quality_score(result, require_evidence=False)
    return result

def _repair_opening_from_verified_claim(script, claims):
    """Reuse an existing short verified narration claim as Scene 1, never invent text."""
    if not isinstance(script, dict) or not isinstance(claims, list):
        return claims
    scenes = script.get("scenes", [])
    if not scenes or any(int(row.get("scene", 0) or 0) == 1 for row in claims
                         if isinstance(row, dict)):
        return claims
    import re
    promise = " ".join(str(script.get(key, "")) for key in (
        "title_promise", "central_question", "_topic_name"))
    promise_terms = {w for w in re.findall(r"[a-z]{4,}", promise.lower())
                     if w not in {"that", "this", "what", "when", "where", "which",
                                  "with", "from", "into", "were", "have", "does"}}
    candidates = []
    for row in claims:
        if not isinstance(row, dict):
            continue
        claim = " ".join(str(row.get("claim", "")).split())
        words = claim.split()
        if not 6 <= len(words) <= 12 or not row.get("source_url"):
            continue
        terms = set(re.findall(r"[a-z]{4,}", claim.lower()))
        overlap = len(terms & promise_terms)
        # Prefer claims matching the old promise, but keep a verified candidate
        # when the old promise is stale; it will be replaced below.
        candidates.append((overlap, -len(words), row, claim))
    if not candidates:
        return claims
    _, _, source_row, claim = max(candidates, key=lambda item: (item[0], item[1]))
    repaired = dict(source_row)
    repaired["scene"] = 1
    repaired["claim"] = claim
    # The quality gate validates only the first spoken sentence. Keep the same
    # boundary here so a later sentence cannot make a stale promise look valid.
    opening = re.split(r"(?<=[.!?])\s+", claim, maxsplit=1)[0].strip()
    if not 6 <= len(opening.split()) <= 12:
        opening = claim
    scenes[0]["narration"] = opening
    # Use the exact story tokenization used by validate_blueprint.
    from .story import _tokens
    promise_terms = _tokens(script.get("title_promise", ""))
    if len(promise_terms & _tokens(opening)) < min(2, len(promise_terms)):
        script["title_promise"] = opening
        print("fact_check: aligned title promise to the verified Scene 1 claim")
    script["hook_text"] = " ".join(opening.split()[:5]).upper()
    print("fact_check: repaired Scene 1 from an existing verified source-linked claim")
    return list(claims) + [repaired]


def fact_check(script):
    from .evidence import evidence_record, normalize_evidence
    import json

    scenes = script.get("scenes", []) if isinstance(script, dict) else []
    compact_scenes = [
        {"scene": index, "act": int(scene.get("act", 0) or 0),
         "title": str(scene.get("title", ""))[:160],
         "narration": str(scene.get("narration", ""))[:1800]}
        for index, scene in enumerate(scenes, 1) if isinstance(scene, dict)
    ]
    prompt = f"""Use the live web-search tool to check these documentary narration scenes.
For each material factual claim you can support from a search result, return a concise record with its
original scene number, exact claim, supporting evidence from the result, source name, direct HTTPS URL,
and confidence (high/medium/low). Return claims from at least 8 distinct scenes and include supported
claims from Act I, Act II and Act III. Search all three acts; do not omit a later act merely because its
claims are less prominent. Omit unsupported claims; never invent facts, links, titles, quotes, or search
results. If a source contradicts the narration, include a short correction in changes as an object with scene,
replacement, and source_url. Do not rewrite or return the storyboard. Return ONLY JSON:
{{"claims":[{{"scene":1,"claim":"","evidence":"","source":"","source_url":"https://...","confidence":"medium"}}],"changes":[]}}
This is automated search assistance, not independent human verification.

SCENES:
{json.dumps(compact_scenes, ensure_ascii=False, separators=(',', ':'))}"""
    try:
        out = gemini(prompt, grounding=True, temperature=0.2,
                     max_output_tokens=4096, max_completion_tokens=1600)
        claims, reason = normalize_evidence(
            out, len(scenes), search_urls=out.get("_search_urls") if isinstance(out, dict) else None)
        # The opening hook has its own hard publication requirement. The broad
        # multi-act search can return eight well-supported scenes yet omit scene 1.
        # Run one focused grounded search for the exact opening narration rather
        # than weakening the evidence gate or attaching an unrelated citation.
        if not any(row["scene"] == 1 for row in claims):
            opening = compact_scenes[0] if compact_scenes else {}
            hook_prompt = f"""Use live web search to verify a factual claim made in this documentary's opening hook.
Return one or more claims ONLY for original scene 1, quoting or closely matching a factual statement that
actually appears in the opening narration. Provide supporting evidence, source name, direct HTTPS URL and
confidence. The source URL MUST be present in the search results for this request. Do not infer, invent,
or attach a source that only relates generally to the topic. If the hook contains no verifiable factual claim,
or no search result supports it, return an empty claims list. Do not rewrite the narration.
Return ONLY JSON: {{"claims":[{{"scene":1,"claim":"","evidence":"","source":"","source_url":"https://...","confidence":"medium"}}]}}
TOPIC: {script.get("_topic_name", script.get("title", ""))}
OPENING HOOK:
{json.dumps(opening, ensure_ascii=False)}"""
            try:
                hook_out = gemini(hook_prompt, grounding=True, temperature=0.2,
                                  max_output_tokens=1200, max_completion_tokens=700)
                combined = list(out.get("claims", [])) if isinstance(out, dict) else []
                if isinstance(hook_out, dict) and isinstance(hook_out.get("claims"), list):
                    combined.extend(hook_out["claims"])
                searched_urls = []
                for response in (out, hook_out):
                    if isinstance(response, dict):
                        searched_urls.extend(response.get("_search_urls", []))
                claims, reason = normalize_evidence(
                    {"claims": combined}, len(scenes), search_urls=searched_urls)
                if not any(row["scene"] == 1 for row in claims):
                    print("fact_check: focused opening-hook search found no validated scene-1 claim")
            except Exception as exc:
                print("fact_check: focused opening-hook search unavailable:", type(exc).__name__)
        if claims:
            scene_acts = {
                int(scene.get("number", index) or index): int(scene.get("act", 0) or 0)
                for index, scene in enumerate(scenes, 1) if isinstance(scene, dict)
            }
            # Older/compact callers may provide scenes without act metadata.
            # Only run the three-act supplement when the storyboard explicitly
            # contains a complete three-act structure.
            declared_acts = {scene_acts.get(row["scene"], 0) for row in claims}
            storyboard_acts = {
                int(scene.get("act", 0) or 0)
                for scene in scenes if isinstance(scene, dict)
            }
            has_three_act_structure = {1, 2, 3}.issubset(storyboard_acts)
            covered = {scene_acts.get(row["scene"], 0) for row in claims}
            missing_acts = sorted({1, 2, 3} - covered) if has_three_act_structure else []
            outputs = [out]
            if 'hook_out' in locals() and isinstance(hook_out, dict):
                outputs.append(hook_out)
            if missing_acts:
                targeted = [row for row in compact_scenes if row["act"] in missing_acts]
                followup = f"""Use live web search to find reliable sources for factual claims in the missing documentary act(s) below.
Return at least one material, directly supported claim for EACH listed act, using the exact original scene
number, claim, supporting evidence, source name, direct HTTPS URL and confidence. Do not reuse an unrelated
source, invent a claim, or change narration. If no reliable source supports an act, return no claim for it.
Return ONLY JSON: {{"claims":[{{"scene":15,"claim":"","evidence":"","source":"","source_url":"https://...","confidence":"medium"}}],"changes":[]}}
MISSING ACTS: {missing_acts}
SCENES:
{json.dumps(targeted, ensure_ascii=False, separators=(',', ':'))}"""
                try:
                    supplement = gemini(followup, grounding=True, temperature=0.2,
                                        max_output_tokens=2048, max_completion_tokens=1000)
                    outputs.append(supplement)
                    combined = []
                    searched_urls = []
                    for response in outputs:
                        if isinstance(response, dict) and isinstance(response.get("claims"), list):
                            combined.extend(response["claims"])
                            searched_urls.extend(response.get("_search_urls", []))
                    claims, reason = normalize_evidence(
                        {"claims": combined}, len(scenes), search_urls=searched_urls)
                    if claims:
                        covered = {scene_acts.get(row["scene"], 0) for row in claims}
                        if {1, 2, 3} - covered:
                            print("fact_check still lacks source-linked evidence for acts:",
                                  sorted({1, 2, 3} - covered))
                except Exception as exc:
                    print("act-specific fact-check supplement unavailable:", type(exc).__name__)
            result = dict(script)
            for response in outputs:
                for correction in response.get("changes", []) if isinstance(response, dict) else []:
                    if not isinstance(correction, dict):
                        continue
                    try:
                        scene_no = int(correction.get("scene", 0))
                    except (TypeError, ValueError):
                        continue
                    replacement = " ".join(str(correction.get("replacement", "")).split())
                    source_url = str(correction.get("source_url", "")).strip()
                    if (replacement and 1 <= scene_no <= len(result.get("scenes", []))
                            and any(row["scene"] == scene_no and row["source_url"] == source_url
                                    for row in claims)):
                        result["scenes"][scene_no - 1]["narration"] = replacement
            result["sources"] = list(dict.fromkeys(row["source_url"] for row in claims))
            result["_fact_check"] = evidence_record(claims)
            return result
        reason = reason or "fact-check response has insufficient search-linked claims"
        print("fact_check returned incomplete evidence; keeping original script")
    except Exception as e:
        reason = type(e).__name__
        print("WARNING: fact_check failed; keeping original script:", reason)
    # Gemini/Groq grounding unavailable (quota, 404): fall back to key-less Wikipedia evidence so a quota problem
    # does not stop every video. Same validation (normalize_evidence); never invents anything.
    try:
        from . import wiki_evidence
        queries = [script.get("_topic_name", ""), script.get("title", "")] + [str(t) for t in script.get("wiki_terms", [])[:5]]
        found = wiki_evidence.collect(script, [q for q in queries if q])
        claims, wiki_reason = normalize_evidence(found, len(scenes), search_urls=found.get("_search_urls"))
        if claims:
            result = dict(script)
            claims = _repair_opening_from_verified_claim(result, claims)
            print(f"fact_check: Wikipedia evidence for {len({r['scene'] for r in claims})} scenes, {len(claims)} claims")
            result["sources"] = list(dict.fromkeys(row["source_url"] for row in claims))
            result["_fact_check"] = evidence_record(claims)
            return result
        print(f"fact_check: Wikipedia fallback insufficient ({wiki_reason})")
        reason = f"{reason}; wikipedia: {wiki_reason}"
    except Exception as e:
        print("fact_check: Wikipedia fallback failed:", type(e).__name__)
    fallback = dict(script)
    fallback["_fact_check"] = evidence_record([], reason)
    return fallback

def valid(script):
    v = cfg()["video"]
    _clean_scenes(script)
    sc = script.get("scenes", [])
    w = words(sc) if sc else 0
    problems = []
    if len(sc) < 8:
        problems.append("too few scenes")
    empty = [str(i) for i, scene in enumerate(sc, 1) if not scene["narration"].strip()]
    if empty:
        problems.append("scenes with no narration: " + ", ".join(empty[:6]))
    if not (v["words_min"] * 0.9 <= w <= v["words_max"] * 1.1):
        problems.append(f"word count {w}")
    # The hook is the opening sentence. Later narration in Scene 1 must not
    # make a correctly sized five-second hook fail validation.
    if sc:
        opening = str(sc[0].get("narration", "")).strip()
        ends = [opening.find(mark) for mark in ".?!"]
        ends = [index for index in ends if index >= 0]
        first_sentence = opening[:min(ends) + 1] if ends else opening
        if len(first_sentence.split()) > 12:
            problems.append("5-second hook too long (max 12 words in opening sentence)")
    hook = str(script.get("hook_text", "")).split()
    if not 3 <= len(hook) <= 5:
        derived_hook = _hook_text(sc[0].get("narration", "")) if sc else ""
        if derived_hook:
            script["hook_text"] = derived_hook
        else:
            problems.append("hook_text must contain 3-5 words")
    if not sc or len(sc[-1].get("narration", "").split()) < 20:
        problems.append("missing documentary outro/payoff")
    if script.get("story_schema_version") == 1:
        from .story import quality_score
        story_result = quality_score(script, require_evidence=False)
        problems.extend(story_result["issues"])
        minimum = int(cfg().get("story", {}).get("minimum_quality_score", 76))
        if story_result["score"] < minimum:
            problems.append(f"story quality score {story_result['score']} is below {minimum}")
        script["story_quality"] = story_result
    return list(dict.fromkeys(problems))


def _hook_text(narration):
    """Build the visible hook from words already spoken in the opening scene."""
    import re
    stop = {"a", "an", "the", "and", "for", "from", "with", "what", "when", "where", "why", "how",
            "was", "were", "that", "this", "into", "over", "after", "before", "did", "does"}
    tokens = re.findall(r"[A-Za-z0-9'-]+", str(narration))
    meaningful = [word for word in tokens if word.lower() not in stop]
    chosen = meaningful[:5] if len(meaningful) >= 3 else tokens[:5]
    return " ".join(chosen).upper() if len(chosen) >= 3 else ""


def _fallback_terms(text, limit=4):
    import re
    stop = {"the", "and", "for", "from", "with", "what", "when", "where", "why", "how", "was", "were",
            "that", "this", "into", "over", "after", "before", "story", "about"}
    words = [w for w in re.findall(r"[A-Za-z0-9'-]+", str(text)) if w.lower() not in stop]
    return words[:limit]


def _fact_check_note(record):
    record = record if isinstance(record, dict) else {}
    if record.get("status") == "search_linked":
        return ("search-assisted; claim/source links are recorded in the production manifest, "
                "but still need editorial review.")
    return "not search-verified for this run; factual claims need editorial review."


def _title_matches(story_blueprint, title):
    """Same promise-overlap rule as story.validate_packaging, for ranking candidates."""
    if not story_blueprint:
        return True
    from .story import _tokens, packaging_terms
    terms = packaging_terms(story_blueprint)
    return len(terms & _tokens(title)) >= min(2, len(terms))


def _title_shaped(title):
    """'Subject: hook' or 'Question? (Truth)', short enough to show in full."""
    title = str(title).strip()
    return len(title) <= 80 and (": " in title or title.endswith(")"))


def _fallback_title(topic, story_blueprint):
    """Readable title from the researched story when the model's candidates are unusable.

    Prefers 'Subject: question?' for a short subject, the story's own question for a long
    subject, then the promise itself. Always kept short enough to show in full.
    """
    subject = str(topic.get("topic", "")).strip().rstrip(".:")
    promise = str(story_blueprint.get("title_promise", "") or subject or "Documentary").strip()
    question = str(story_blueprint.get("central_question", "")).strip()
    options = []
    if question.endswith("?") and len(question) <= 80:
        options.append(question)
    if subject and len(subject) <= 40:
        for hook in (question, promise):
            if str(hook).strip():
                options.insert(0 if len(options) == 0 else len(options) - 1,
                               f"{subject}: {str(hook).strip().rstrip('.')}")
    options.append(promise)
    for title in options:
        if len(title) <= 80 and _title_matches(story_blueprint, title):
            return title
    for title in options:
        if len(title) <= 100 and _title_matches(story_blueprint, title):
            return title
    return promise[:100]


def make_metadata(topic, scenes_with_times, sources, credits, fact_check=None, story_blueprint=None):
    chapters = "\n".join(f"{t} {s['title']}" for t, s in scenes_with_times)
    outline = "; ".join(s["title"] for _, s in scenes_with_times)
    story_context = ""
    if story_blueprint:
        story_context = (f"Supported title promise: {story_blueprint.get('title_promise', '')}\n"
                         f"Central question: {story_blueprint.get('central_question', '')}\n"
                         f"Opening hook: {story_blueprint.get('scenes', [{}])[0].get('narration', '')}\n")
    prompt = f"""Create honest YouTube packaging for this researched documentary.
Topic: {topic['topic']} | Angle: {topic['angle']} | Chapters: {outline}
{story_context}
The title and at least one thumbnail text must match the supported title promise and opening hook.
1) Write 10 truthful title candidates in Title Case (max 80 chars), each in one of these shapes:
   "Main Subject Explained: A Curious Question?" / "The Mystery of Subject: Short Intriguing Hook" /
   "What Happens ...? (The Surprising Truth)". Claims must be supported by the topic and chapter facts.
   Dramatic words are fine only when the story really delivers them; never promise secrets, terror or
   revelations that the chapters do not contain. Reuse at least two key words of the supported title promise.
2) Give 3 distinct thumbnail texts (2-4 words), each traceable to the topic, angle, or chapter names. No invented claim.
3) Write a description: 2 punchy opening lines, then 2 short accurate paragraphs. Do NOT include chapters or sources.
4) Give 12 relevant tags.
Return JSON: {{"titles":[{{"title":"","curiosity":0,"clarity":0,"honesty":0}}],"thumb_texts":["","",""],"description":"","tags":[""]}}"""
    try:
        try:
            m = gemini(prompt)
        except Exception as first_error:           # one retry: quota and network errors are often brief
            print("metadata generation retry after:", type(first_error).__name__)
            time.sleep(8)
            m = gemini(prompt)
    except Exception as e:
        print("metadata generation failed; using factual fallback:", e)
        title = (_fallback_title(topic, story_blueprint) if story_blueprint
                 else str(topic.get("topic") or "Documentary")[:65])
        title_b = (f"The story of {topic.get('topic', 'this subject')}")[:65]
        angle = str(topic.get("angle") or "")
        m = {
            "titles": [{"title": title, "curiosity": 5, "clarity": 8, "honesty": 10},
                       {"title": title_b, "curiosity": 6, "clarity": 8, "honesty": 10}],
            "thumb_texts": [" ".join(_fallback_terms(topic.get("topic"), 3)),
                            " ".join(_fallback_terms(angle, 3)),
                            " ".join(_fallback_terms(scenes_with_times[0][1].get("title", ""), 3))
                            if scenes_with_times else title[:24]],
            "description": (f"This documentary examines {topic.get('topic', 'the subject')} and the question "
                            f"{angle}. It follows the evidence and separates established facts from uncertainty."),
            "tags": [str(topic.get("category", "documentary")), "documentary", "research"],
        }
    titles = sorted(m.get("titles", []),
                    key=lambda t: (_title_matches(story_blueprint, t.get("title", "")),
                                   _title_shaped(t.get("title", "")),
                                   t.get("curiosity", 0) + t.get("clarity", 0) + 2 * t.get("honesty", 0)),
                    reverse=True)
    if not titles:
        titles = [{"title": str(topic.get("topic") or "Documentary"), "honesty": 10}]
    src = "\n".join("- " + s for s in sources[:8])
    desc = (f"{m.get('description', topic.get('topic', 'Documentary'))}\n\nCHAPTERS\n{chapters}\n\nSOURCES\n{src}\n\n"
            f"FOOTAGE: {credits}\nNarration is AI-generated; {_fact_check_note(fact_check)}")
    anchors = set(w.lower() for w in _fallback_terms(
        topic.get("topic", "") + " " + topic.get("angle", "") + " " + outline, 80))
    fallback_texts = [" ".join(_fallback_terms(topic.get("topic"), 3)),
                      " ".join(_fallback_terms(topic.get("angle"), 3)),
                      " ".join(_fallback_terms(outline, 3))]
    thumb_texts = []
    generated = m.get("thumb_texts") or []
    stop = {"the", "and", "for", "from", "with", "what", "when", "where", "why", "how", "was", "were",
            "that", "this", "into", "over", "after", "before"}
    import re
    for i in range(3):
        text = " ".join(str(generated[i] if i < len(generated) else "").upper().split())
        words = re.findall(r"[A-Z0-9'-]+", text)
        claims = {w.lower() for w in words if w.lower() not in stop}
        if not (2 <= len(words) <= 4 and claims and claims <= anchors):
            text = fallback_texts[i] or str(topic.get("topic", "DOCUMENTARY"))[:24]
        thumb_texts.append(text.upper())
    packaged = {
        "title": str(titles[0].get("title") or topic.get("topic", "Documentary"))[:100],
        "title_b": str((titles[1] if len(titles) > 1 else titles[0]).get("title") or topic.get("topic", "Documentary"))[:100],
        "thumb_texts": thumb_texts,
        "description": desc[:4900],
        "tags": seo_tags(topic, m.get("tags", ["documentary", "research"])),
    }
    if story_blueprint:
        from .story import validate_packaging
        if validate_packaging(story_blueprint, packaged):
            # Safe, literal fallback uses the script's own evidence-bounded promise.
            promise_words = _fallback_terms(story_blueprint.get("title_promise", ""), 4)
            packaged["title"] = _fallback_title(topic, story_blueprint)
            promise_text = " ".join(promise_words[:3]).upper()
            packaged["thumb_texts"][0] = promise_text or str(topic.get("topic", "DOCUMENTARY"))[:24].upper()
            if validate_packaging(story_blueprint, packaged):
                raise ValueError("generated title/thumbnail cannot be aligned to the story promise")
    packaged["category_id"] = youtube_category_id(topic.get("category"))
    packaged["description"] = (packaged["description"][:4800].rstrip() + "\n\n"
                               + " ".join(hashtags(topic)))[:4900]
    return packaged


_HISTORY_WORDS = re.compile(
    r"world war|\bww[12i]+\b|cold war|manhattan project|ancient|medieval|empire|dynasty|pharaoh|roman|"
    r"viking|renaissance|revolution|century|\bb\.?c\.?e?\b|civil war|crusade|colonial|victorian|"
    r"industrial age|apollo|titanic|pearl harbor|holocaust|nazi|soviet|samurai", re.I)


def is_historical(topic, script=None):
    """True when the story is set in the past, so modern stock footage cannot illustrate it."""
    if str(topic.get("category") or "") in ("war", "ancient_history", "lost_places"):
        return True
    text = " ".join(str(x) for x in (topic.get("topic", ""), topic.get("angle", ""),
                                     (script or {}).get("setting", "") if isinstance(script, dict) else "",
                                     (script or {}).get("title", "") if isinstance(script, dict) else ""))
    if _HISTORY_WORDS.search(text):
        return True
    return any(int(y) <= 1995 for y in re.findall(r"\b(1[0-9]{3})s?\b", text))


SEARCH_PHRASES = {
    "space": ["space documentary", "universe", "astronomy"],
    "ancient_history": ["ancient history documentary", "ancient civilizations", "history"],
    "ocean": ["ocean documentary", "deep sea", "underwater mystery"],
    "technology": ["technology documentary", "science and technology", "inventions"],
    "wildlife": ["wildlife documentary", "nature documentary", "animals"],
    "war": ["war documentary", "military history", "world war"],
    "lost_places": ["lost places", "lost civilizations", "abandoned places"],
    "business": ["business documentary", "billionaires", "company history"],
    "natural_disasters": ["natural disasters", "disaster documentary", "earth science"],
    "unsolved_mysteries": ["unsolved mysteries", "mystery documentary", "history mystery"],
}


def seo_tags(topic, generated, limit=500):
    """Search-friendly tags: the main subject first, category phrases, then the model's tags.

    YouTube reads the first tags most; the list stays under its 500-character limit.
    """
    subject = " ".join(str(topic.get("topic", "")).replace(":", " ").split())
    main = " ".join(_fallback_terms(subject, 4)).lower()
    ordered = [main] if main else []
    ordered += SEARCH_PHRASES.get(str(topic.get("category") or ""), [])
    ordered += ["documentary", "full documentary", "explained"]
    ordered += [str(t).strip() for t in (generated or [])]
    out, total = [], 0
    for tag in ordered:
        tag = tag.strip()[:60]
        key = tag.lower()
        if not tag or key in {t.lower() for t in out} or "#" in tag:
            continue
        if total + len(tag) + 1 > limit or len(out) >= 20:
            break
        out.append(tag)
        total += len(tag) + 1
    return out


HASHTAG_BY_CATEGORY = {
    "space": "#Space", "ancient_history": "#AncientHistory", "ocean": "#Ocean",
    "technology": "#Technology", "wildlife": "#Wildlife", "war": "#MilitaryHistory",
    "lost_places": "#LostPlaces", "business": "#Business", "natural_disasters": "#NaturalDisasters",
    "unsolved_mysteries": "#UnsolvedMysteries",
}
# YouTube category ids: 28 = Science & Technology, 27 = Education
CATEGORY_IDS = {"space": "28", "technology": "28", "natural_disasters": "28"}


def youtube_category_id(category):
    return CATEGORY_IDS.get(str(category or ""), "27")


def hashtags(topic, limit=5):
    """3-5 relevant hashtags: the category, #Documentary and up to two topic words."""
    tags = []
    first = HASHTAG_BY_CATEGORY.get(str(topic.get("category") or ""))
    if first:
        tags.append(first)
    tags.append("#Documentary")
    for word in _fallback_terms(topic.get("topic", ""), 4):
        clean = "".join(ch for ch in str(word).title() if ch.isalnum())
        if len(clean) >= 4 and "#" + clean not in tags:
            tags.append("#" + clean)
        if len(tags) >= limit:
            break
    if len(tags) < 3:
        tags += [t for t in ("#History", "#Science") if t not in tags]
    return tags[:limit]


def beats(scenes, durs, plans):
    """Split each scene's narration across its shots, in proportion to shot length -> text spoken during each shot."""
    out = []
    for s, plan in zip(scenes, plans):
        words = s["narration"].split()
        total, cum, idx, row = (sum(plan) or 1), 0.0, 0, []
        for k, l in enumerate(plan):
            cum += l
            end = len(words) if k == len(plan) - 1 else round(len(words) * cum / total)
            row.append(" ".join(words[idx:end]))
            idx = end
        out.append(row)
    return out


def snap_plans(scenes, durs, plans, times, min_shot=1.6, lead=0.08, window=1.3):
    """Move each planned cut to the nearest natural pause in the narration.

    ``times[i]`` holds (start, end) seconds for every word of scene i (voice.word_times), or None.
    Returns (plans, beats): new shot lengths and the exact words spoken during each shot, so a
    picture changes when the narrator moves to the next phrase. Scenes without timings keep the
    proportional split.
    """
    new_plans, new_beats = [], []
    old_beats = beats(scenes, durs, plans)
    for i, (scene, plan) in enumerate(zip(scenes, plans)):
        wt = times[i] if i < len(times) else None
        words = scene["narration"].split()
        if not wt or len(wt) != len(words) or len(plan) < 2:
            new_plans.append(plan)
            new_beats.append(old_beats[i])
            continue
        dur = float(durs[i])
        floor = 1.1 if i == 0 else min_shot
        cuts, acc = [], 0.0
        for length in plan[:-1]:
            acc += length
            cuts.append(acc)
        chosen, last_k, last_t = [], 0, 0.0
        for c in cuts:
            best, best_score = None, None
            for k in range(last_k + 1, len(words)):
                t = max(0.0, wt[k][0] - lead)
                if t - c > window:
                    break
                if abs(t - c) > window or t - last_t < floor or dur - t < floor:
                    continue
                prev_end = wt[k - 1][1]
                score = -0.8 * abs(t - c)
                if words[k - 1].rstrip("\"')").endswith((",", ".", ";", ":", "?", "!", "—", "–")):
                    score += 2.0
                if wt[k][0] - prev_end > 0.15:
                    score += 1.0
                if best_score is None or score > best_score:
                    best, best_score = (k, t), score
            if best:
                chosen.append(best)
                last_k, last_t = best
        if not chosen:
            new_plans.append(plan)
            new_beats.append(old_beats[i])
            continue
        edges = [0.0] + [t for _, t in chosen] + [dur]
        lens = [round(b - a, 3) for a, b in zip(edges, edges[1:])]
        lens[-1] = round(lens[-1] + dur - sum(lens), 3)
        idx = [0] + [k for k, _ in chosen] + [len(words)]
        new_plans.append(lens)
        new_beats.append([" ".join(words[a:b]) for a, b in zip(idx, idx[1:])])
    return new_plans, new_beats


def shot_queries(topic, script, scenes, beats_):
    """One literal stock-footage query per shot, written from what the narrator says in that shot."""
    flat = [(si, t) for si, bs in enumerate(beats_) for t in bs]
    found = {}
    setting = script.get("setting", "")
    for start in range(0, len(flat), 40):
        chunk = flat[start:start + 40]
        beat_lines = []
        for k, (si, text) in enumerate(chunk):
            scene = scenes[si]
            plan = scene.get("visual_plan", {})
            keywords = plan.get("footage_keywords", []) if isinstance(plan, dict) else []
            visual_hint = (f"visual={plan.get('description', '')}; camera={plan.get('camera_movement', '')}; "
                           f"keywords={', '.join(keywords[:4])}" if isinstance(plan, dict) else "")
            before = chunk[k - 1][1] if k and chunk[k - 1][0] == si else ""
            ctx = f" (just before: ...{' '.join(before.split()[-10:])})" if before else ""
            beat_lines.append(f"{start + k}. [{scene.get('title', '')}] narration={text[:240]}{ctx}; {visual_hint}")
        lines = "\n".join(beat_lines)
        prompt = f"""You choose stock-footage search queries for a documentary about: {topic['topic']}.
Real setting: {setting}
Below are numbered beats: what the narrator says during one ~5 second shot. For EACH beat give:
 "q": 2-4 words describing what the viewer should SEE while hearing it - literal, concrete, searchable on stock sites,
      faithful to the beat's meaning AND the real place/era. Abstract beat -> matching atmosphere (e.g. "stormy sea waves").
 "alt": a more generic backup, 2-3 words. Never use people's names in q or alt. No words like "footage" or "video".
 "real": ONLY when the narrator names or clearly means one specific real person, place, battle, building, object or
         event (e.g. "Battle of Stalingrad", "Winston Churchill", "Pearl Harbor"): its proper name, 1-4 words, as it
         would be titled in an archive. Otherwise "".
 "draw": one plain sentence describing exactly what an illustrator should paint to show THIS beat's meaning (who or
         what, where, what is happening). No real person's face, no text, no names.
 "character": if a recurring FICTIONAL character appears, provide a concise stable appearance sheet
         (age range, hair, clothing palette, distinctive non-sensitive visual details); reuse exactly the same
         description for that character in every beat in this batch. If no fictional character appears, return "".
         Never invent a face or appearance for a real named person.
BEATS:
{lines}
Return JSON: {{"shots":[{{"i":0,"q":"","alt":"","real":"","draw":"","character":""}}]}}"""
        try:
            reply = gemini(prompt, temperature=0.4)
            items = reply if isinstance(reply, list) else (reply or {}).get("shots", [])
            for it in items:
                if not isinstance(it, dict) or "i" not in it:
                    continue
                draw = str(it.get("draw", "") or "").strip()
                character = " ".join(str(it.get("character", "") or "").split())[:180]
                if character:
                    draw = f"{draw} Recurring fictional character appearance (keep identical): {character}."
                found[int(it["i"])] = (str(it.get("q", "")).strip(), str(it.get("alt", "")).strip(),
                                       str(it.get("real", "") or "").strip()[:60], draw[:650])
        except Exception as e:
            print("shot_queries chunk failed, using scene visuals:", e)
    out, n = [], 0
    for si, bs in enumerate(beats_):
        vis = scenes[si].get("visuals") or ["dark cinematic landscape"]
        row = []
        for bi in range(len(bs)):
            q, alt, real, draw = found.get(n, ("", "", "", ""))
            row.append((q or vis[bi % len(vis)], alt or vis[(bi + 1) % len(vis)], real, draw))
            n += 1
        out.append(row)
    return out


def translate_meta(title, intro, languages):
    """Translate title + opening description into several languages (YouTube 'localizations')."""
    prompt = f"""Translate this YouTube title and description opening into each language code below.
Natural, idiomatic, same curiosity and tone; keep the title under 90 characters; do not add facts.
Language codes: {", ".join(languages)}
TITLE: {title}
DESCRIPTION: {intro}
Return JSON: {{"translations":{{"<code>":{{"title":"","description":""}}}}}}"""
    out = gemini(prompt, temperature=0.3).get("translations", {})
    return {k: v for k, v in out.items() if k in languages and v.get("title") and v.get("description")}



