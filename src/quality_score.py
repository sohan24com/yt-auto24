"""Explainable internal documentary quality scoring (not an audience-performance prediction)."""
from pathlib import Path


WEIGHTS = {
    "evidence": 20,
    "story": 15,
    "visuals_and_rights": 15,
    "editing": 15,
    "audio": 10,
    "pacing": 10,
    "captions": 5,
    "packaging": 5,
    "export": 5,
}


def _clamp(value):
    return max(0.0, min(100.0, float(value)))


def score_documentary(script=None, asset_manifest=None, reuse=0.0, duration=0.0,
                      duration_range=(540, 720), media_issues=None, audio_review=None,
                      captions_ok=False, packaging_ok=False):
    """Return a transparent weighted score plus hard blockers and per-dimension notes.

    Missing evidence is scored as missing, never guessed. A score cannot override hard blockers.
    """
    script = script if isinstance(script, dict) else {}
    assets = list(asset_manifest or [])
    fact = script.get("_fact_check") if isinstance(script.get("_fact_check"), dict) else {}
    claims = fact.get("claims") if isinstance(fact.get("claims"), list) else []
    scenes = script.get("scenes") if isinstance(script.get("scenes"), list) else []
    media_issues = list(media_issues or [])
    audio_review = audio_review if isinstance(audio_review, dict) else {}

    evidence_score = 100 if fact.get("status") == "search_linked" and claims else 0
    if evidence_score and int(fact.get("source_count", 0) or 0) < 3:
        evidence_score = 65

    story_score = 0
    if scenes:
        narration = [str(s.get("narration", "")).strip() for s in scenes if isinstance(s, dict)]
        coverage = sum(bool(x) for x in narration) / max(1, len(scenes))
        story_score = 60 * coverage
        loops = script.get("open_loops")
        if isinstance(loops, list) and loops:
            story_score += 20
        if len(scenes) >= 12:
            story_score += 20
        story_score = _clamp(story_score)

    if assets:
        licensed = sum(a.get("license_status") in {
            "provider_terms", "allowed_public_domain", "allowed_attribution", "original_generated"
        } and bool(a.get("source_url")) and bool(a.get("license")) for a in assets)
        relevant = sum(bool(a.get("context_fallback")) or int(a.get("match_score", 0) or 0) >= 1
                       for a in assets)
        visual_score = 50 * licensed / len(assets) + 50 * relevant / len(assets)
    else:
        visual_score = 0

    editing_score = _clamp(100 * (1 - max(0.0, float(reuse) - 0.20) / 0.80))
    low, high = map(float, duration_range)
    pacing_score = 100 if low <= float(duration) <= high else 0
    audio_score = 0
    if audio_review:
        try:
            loudness = float(audio_review.get("input_i"))
            peak = float(audio_review.get("input_tp"))
            audio_score = 100 if abs(loudness + 14.0) <= 1.5 and peak <= -0.7 else 60
        except (TypeError, ValueError):
            audio_score = 0

    export_score = 0 if media_issues else 100
    scores = {
        "evidence": evidence_score,
        "story": story_score,
        "visuals_and_rights": visual_score,
        "editing": editing_score,
        "audio": audio_score,
        "pacing": pacing_score,
        "captions": 100 if captions_ok else 0,
        "packaging": 100 if packaging_ok else 0,
        "export": export_score,
    }
    weighted = round(sum(_clamp(scores[key]) * weight for key, weight in WEIGHTS.items()) / 100, 1)
    blockers = []
    if evidence_score == 0:
        blockers.append("claim-level search-linked evidence is missing")
    if assets and visual_score < 100:
        blockers.append("one or more assets need relevance or rights review")
    if media_issues:
        blockers.extend(str(issue) for issue in media_issues)
    return {
        "score": weighted,
        "weights": dict(WEIGHTS),
        "dimensions": {key: round(_clamp(value), 1) for key, value in scores.items()},
        "hard_blockers": blockers,
        "publishable_by_score_alone": False,
        "note": "Internal diagnostic only; hard publishing gates and human editorial review take precedence.",
    }
