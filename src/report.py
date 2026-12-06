"""Verification report: which scenes rest on weak footage or on claims without a source (printed + saved as JSON)."""
import json
from pathlib import Path


def build(scenes, assets_by_scene):
    rows = []
    for i, (scene, assets) in enumerate(zip(scenes, assets_by_scene), 1):
        n = max(1, len(assets))
        illu = sum(1 for a in assets if a.get("is_illustration"))
        cards = sum(1 for a in assets if a.get("is_context_fallback"))
        reused = sum(1 for a in assets if a.get("reused"))
        weak = sum(1 for a in assets if a.get("vision_score") is not None and a["vision_score"] < 2)
        notes = []
        if cards:
            notes.append(f"{cards} graphic card shot(s), no real footage")
        if illu / n >= 0.5:
            notes.append("mostly AI illustration (disclosed in the description)")
        if reused / n >= 0.5:
            notes.append("mostly reused footage")
        if weak:
            notes.append(f"{weak} shot(s) the vision check rated weak")
        if not scene.get("evidence_ids"):
            notes.append("no evidence IDs attached to this scene's claims")
        rows.append({"scene": i, "shots": len(assets), "illustrations": illu, "cards": cards, "reused": reused,
                     "weak": weak, "warnings": notes})
    return rows


def write(scenes, assets_by_scene, wd):
    """Never raises; returns the list of scenes that carry warnings."""
    try:
        rows = build(scenes, assets_by_scene)
        flagged = [r for r in rows if r["warnings"]]
        Path(wd, "verification_report.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
        print(f"VERIFICATION REPORT: {len(flagged)} of {len(rows)} scenes have warnings")
        for r in flagged[:12]:
            print(f"  scene {r['scene']}: " + "; ".join(r["warnings"]))
        return flagged
    except Exception as exc:
        print(f"verification report skipped ({type(exc).__name__})")
        return []
