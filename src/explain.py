"""On-screen explainers that help viewers follow the footage.

Three small, text-only overlays, all planned by one optional model call after the script is final:
  * place / date label  - where and when the scene happens
  * callout             - a key number or name, shown at the moment it is spoken
  * cause -> effect chain - 2-4 steps that build up while the narration explains how/why

Everything is checked against the narration: nothing is shown that the voice does not say.
A failure here never stops a video; the overlays are simply left out.
"""
import re

from .common import cfg, gemini

PLACE_MAX, DATE_MAX, CALLOUT_MAX, STEP_MAX = 40, 24, 28, 26


def _text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _key(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value).lower()).strip()


def _words(value):
    return {w for w in re.findall(r"[a-z]{4,}", str(value).lower())}


def _grounded_place(place, corpus):
    return bool(place) and bool(_words(place) & _words(corpus))


def _grounded_date(date, corpus):
    if not date:
        return False
    digits = re.findall(r"\d+", date)
    if digits:
        return all(d in corpus for d in digits)
    return bool(_words(date) & _words(corpus))


def sanitize(raw, narration, corpus):
    """Return a clean explain dict for one scene (possibly empty)."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    place = _text(raw.get("place"))[:PLACE_MAX]
    date = _text(raw.get("date"))[:DATE_MAX]
    if _grounded_place(place, corpus):
        out["place"] = place
    if _grounded_date(date, corpus):
        out["date"] = date
    key_narration = f" {_key(narration)} "
    callouts = []
    for item in (raw.get("callouts") or [])[:3]:
        item = _text(item)[:CALLOUT_MAX]
        if item and f" {_key(item)} " in key_narration and item not in callouts:
            callouts.append(item)
    if callouts:
        out["callouts"] = callouts[:2]
    chain = [_text(x)[:STEP_MAX] for x in (raw.get("chain") or []) if _text(x)]
    narration_words = _words(narration)
    if 2 <= len(chain) <= 4 and all(_words(step) & narration_words for step in chain):
        out["chain"] = chain
    return out


def plan(scenes, topic=""):
    """Attach scene['explain'] to each scene. Never raises."""
    conf = (cfg().get("explain") or {})
    if conf.get("enabled", True) is False or not scenes:
        return 0
    try:
        rows = [{"number": i + 1, "title": s.get("title", ""), "narration": s.get("narration", "")}
                for i, s in enumerate(scenes)]
        import json
        prompt = (
            "You add short on-screen explainers to a documentary so viewers understand what they see.\n"
            f"Topic: {topic}\n"
            "For each scene return: place (where it happens), date (when), callouts (1-2 key numbers or names "
            "copied EXACTLY as they appear in that scene's narration), chain (2-4 very short steps showing "
            "cause -> effect, only for scenes whose narration explains why/how something happened).\n"
            "Rules: use ONLY facts stated in the narration; never invent. Use empty values when not applicable. "
            f"place <= {PLACE_MAX} chars, date <= {DATE_MAX} chars, each callout <= {CALLOUT_MAX} chars, each chain step "
            f"<= {STEP_MAX} chars (use words from the narration). Use a chain in at most one scene out of three.\n"
            'Return ONLY JSON: {"scenes":[{"number":1,"place":"","date":"","callouts":[],"chain":[]}]}\n'
            "SCENES:\n" + json.dumps(rows, ensure_ascii=False))
        result = gemini(prompt, temperature=0.2, tries=2, total_timeout=120)
        items = result.get("scenes") if isinstance(result, dict) else result
        by_number = {}
        for item in items or []:
            if isinstance(item, dict):
                try:
                    by_number[int(item.get("number"))] = item
                except (TypeError, ValueError):
                    pass
        corpus = " ".join(f"{s.get('title', '')} {s.get('narration', '')}" for s in scenes) + f" {topic}"
        counts = {"place": 0, "callouts": 0, "chain": 0}
        for i, scene in enumerate(scenes):
            clean = sanitize(by_number.get(i + 1), scene.get("narration", ""), corpus)
            scene["explain"] = clean
            for k in counts:
                counts[k] += 1 if clean.get(k) else 0
        print(f"explainers: place/date {counts['place']}, callouts {counts['callouts']}, chains {counts['chain']}")
        return sum(counts.values())
    except Exception as exc:
        print(f"explainers skipped ({type(exc).__name__})")
        return 0
