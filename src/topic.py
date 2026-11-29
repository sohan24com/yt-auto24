"""Select diverse, evidence-rich documentary subjects without repeating recent topics."""
import math
import random
import re
from difflib import SequenceMatcher

from .common import cfg, gemini, load_videos, load_insights


def _normalise_topic(value):
    return " ".join(re.findall(r"[a-z0-9]+", str(value or "").casefold()))


def _topic_is_duplicate(candidate, used, threshold=0.78):
    candidate = _normalise_topic(candidate)
    if not candidate:
        return True
    return any(candidate == prior or SequenceMatcher(None, candidate, prior).ratio() >= threshold
               for prior in (_normalise_topic(item) for item in used) if prior)


def pick_category():
    """Blend configured exploration weights with analytics without dropping new categories."""
    base = cfg()["category_mix"]
    learned = load_insights().get("weights") or {}
    observed = [float(value) for value in learned.values()
                if isinstance(value, (int, float)) and math.isfinite(value) and value > 0]
    baseline = sum(observed) / len(observed) if observed else 1.0
    categories, weights = [], []
    for category, prior in base.items():
        try:
            prior = float(prior)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(prior) or prior <= 0:
            continue
        performance = learned.get(category, baseline)
        try:
            performance = float(performance)
        except (TypeError, ValueError):
            performance = baseline
        if not math.isfinite(performance) or performance <= 0:
            performance = baseline
        categories.append(category)
        weights.append(prior * performance / baseline)
    if not categories:
        raise RuntimeError("category_mix has no positive finite category weights")
    return random.choices(categories, weights)[0]


def choose_topic():
    c = cfg()
    cat = pick_category()
    used = [v["topic"] for v in load_videos() if v.get("topic")][-160:]
    lessons = "\n".join("- " + l for l in load_insights().get("lessons", []))
    prompt = f"""You are the research editor for a universal factual documentary channel: {c['channel']['niche']}.
Category for this video: {cat}. Pick a specific, well-documented subject within this category.
The channel covers history, war, ancient civilization, science, space, technology, AI, nature, wildlife,
oceans, biography, geography, travel, inventions, engineering, architecture, environment, education,
culture, health science and other factual subjects. Do not default to mystery, history or war.
Propose 8 distinct topic ideas suitable for an original 9-12 minute documentary. For each give:
topic, angle (the question the video answers), search_demand (1-10),
uniqueness (1-10), evidence_depth (1-10: enough reliable material for a 9-12 minute story).
Rules: real and well documented; no conspiracy theories presented as fact; no private living
individuals; no exploiting recent tragedies. Do NOT repeat or lightly rephrase these used topics: {used}
Lessons learned from our analytics (apply them):
{lessons or '- none yet'}
Return JSON: {{"ideas":[{{"topic":"","angle":"","search_demand":0,"uniqueness":0,"evidence_depth":0}}]}}"""
    response = gemini(prompt)
    ideas = response.get("ideas", []) if isinstance(response, dict) else []
    fresh = [idea for idea in ideas if isinstance(idea, dict)
             and not _topic_is_duplicate(idea.get("topic"), used)]
    if not fresh:
        raise RuntimeError("topic provider returned no valid non-duplicate documentary ideas")

    def score(idea):
        def rating(key):
            try:
                value = float(idea.get(key, 0))
                return max(0, min(10, value)) if math.isfinite(value) else 0
            except (TypeError, ValueError):
                return 0
        return rating("search_demand") + 1.2 * rating("uniqueness") + 1.5 * rating("evidence_depth")

    fresh = [idea for idea in fresh if str(idea.get("angle", "")).strip() and score(idea) >= 5]
    if not fresh:
        raise RuntimeError("topic provider returned no sufficiently researched, scored idea")
    best = max(fresh, key=score)
    best["category"] = cat
    return best

