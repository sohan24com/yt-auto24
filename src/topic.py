"""Select diverse, evidence-rich documentary subjects without repeating recent topics."""
import json
import math
import os
import random
import re
from pathlib import Path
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


def slot_categories():
    """Categories allowed for this run's daily slot (env YT_AUTO24_SLOT), or None for all."""
    try:
        slot = int(os.environ.get("YT_AUTO24_SLOT", "0"))
    except ValueError:
        return None
    mapping = cfg().get("slot_categories") or {}
    allowed = mapping.get(slot, mapping.get(str(slot)))
    base = cfg().get("category_mix", {})
    allowed = [c for c in (allowed or []) if c in base]
    return allowed or None


def pick_category(exclude=()):
    """Blend configured exploration weights with analytics without dropping new categories."""
    base = cfg()["category_mix"]
    learned = load_insights().get("weights") or {}
    observed = [float(value) for value in learned.values()
                if isinstance(value, (int, float)) and math.isfinite(value) and value > 0]
    baseline = sum(observed) / len(observed) if observed else 1.0
    categories, weights = [], []
    excluded = set(exclude or ())
    allowed = slot_categories()
    for category, prior in base.items():
        if category in excluded or (allowed and category not in allowed):
            continue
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


QUEUE_FILE = Path(__file__).resolve().parent.parent / "topics_queue.json"
NO_QUEUE_ENV = "YT_AUTO24_NO_TOPIC_QUEUE"      # set by the test package so Gemini-path tests stay hermetic


def queued_topic(used, allowed=None, path=None):
    """Next hand-curated topic not yet used (ledger = past videos), matching this slot's categories."""
    if not path and os.environ.get(NO_QUEUE_ENV):
        return None
    try:
        queue = json.loads(Path(path or QUEUE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    for item in queue if isinstance(queue, list) else []:
        if not isinstance(item, dict) or not str(item.get("topic", "")).strip():
            continue
        if allowed and item.get("category") not in allowed:
            continue
        if _topic_is_duplicate(item["topic"], used):
            continue
        return {"topic": item["topic"], "angle": item.get("angle", ""), "category": item.get("category", ""),
                "search_demand": 8, "uniqueness": 8, "evidence_depth": 8, "source": "queue"}
    return None


def choose_topic():
    c = cfg()
    all_used = [v["topic"] for v in load_videos() if v.get("topic")]
    queued = queued_topic(all_used, slot_categories())
    if queued:
        print("topic from curated queue:", queued["topic"])
        return queued
    used = all_used[-160:]
    lessons = "\n".join("- " + l for l in load_insights().get("lessons", []))
    attempted_categories = []
    feedback = ""

    def score(idea):
        def rating(key):
            try:
                value = float(idea.get(key, 0))
                return max(0, min(10, value)) if math.isfinite(value) else 0
            except (TypeError, ValueError):
                return 0
        return rating("search_demand") + 1.2 * rating("uniqueness") + 1.5 * rating("evidence_depth")

    for attempt in range(1, 5):
        try:
            cat = pick_category(exclude=tuple(attempted_categories))
        except RuntimeError:
            break
        attempted_categories.append(cat)
        prompt = f"""You are the research editor for a universal factual documentary channel: {c['channel']['niche']}.
Category for this video: {cat}. Pick a specific, well-documented subject within this category.
The channel focuses on space, ancient history, oceans, technology and AI, wildlife, war and military
history, lost places and civilizations, business, natural disasters and unsolved mysteries, aimed at a
US audience. Stay inside the given category and vary the subject from recent videos.
Propose 8 distinct topic ideas suitable for an original 9-12 minute documentary. For each give:
topic, angle (the question the video answers), search_demand (1-10),
uniqueness (1-10), evidence_depth (1-10: enough reliable material for a 9-12 minute story).
Rules: real and well documented; no conspiracy theories presented as fact; no private living
individuals; no exploiting recent tragedies. Do NOT repeat or lightly rephrase these used topics: {used}
Lessons learned from our analytics (apply them):
{lessons or '- none yet'}
 {f'Previous attempt rejected: {feedback}. Address this issue and return a different, valid set of ideas.' if feedback else ''}
Return JSON object with an ideas array or a top-level JSON list of ideas:
{{"ideas":[{{"topic":"","angle":"","search_demand":0,"uniqueness":0,"evidence_depth":0}}]}}"""
        try:
            response = gemini(prompt)
        except Exception as exc:
            feedback = f"response_shape=provider_error:{type(exc).__name__}; idea_count=0; duplicate_count=0; low_score_count=0"
            print(f"topic attempt {attempt}/4 rejected: {feedback}")
            continue

        if isinstance(response, list):
            ideas, response_shape = response, "top_level_list"
        elif isinstance(response, dict) and isinstance(response.get("ideas"), list):
            ideas, response_shape = response["ideas"], "object_ideas_list"
        elif isinstance(response, dict):
            ideas, response_shape = [], "object_missing_ideas_list"
        else:
            ideas, response_shape = [], f"unsupported_{type(response).__name__}"

        candidates = [idea for idea in ideas if isinstance(idea, dict)
                      and str(idea.get("topic", "")).strip()]
        duplicate_count = sum(_topic_is_duplicate(idea.get("topic"), used) for idea in candidates)
        fresh = [idea for idea in candidates if not _topic_is_duplicate(idea.get("topic"), used)]
        low_score_count = sum(not str(idea.get("angle", "")).strip() or score(idea) < 5 for idea in fresh)
        valid = [idea for idea in fresh
                 if str(idea.get("angle", "")).strip() and score(idea) >= 5]
        invalid_count = len(ideas) - len(candidates)
        if valid:
            best = max(valid, key=score)
            best["category"] = cat
            return best

        feedback = (f"response_shape={response_shape}; idea_count={len(ideas)}; "
                    f"duplicate_count={duplicate_count}; low_score_count={low_score_count}; "
                    f"invalid_count={invalid_count}")
        print(f"topic attempt {attempt}/4 rejected: {feedback}")

    raise RuntimeError(f"topic provider returned no valid non-duplicate documentary ideas after "
                       f"{len(attempted_categories)} attempts; last rejection: {feedback or 'no eligible categories'}")
