"""Feedback loop with confidence-gated thumbnail changes and retention learning."""
import datetime as dt, tempfile
from pathlib import Path
from . import drive as D, youtube as Y
from .common import cfg, now, load_videos, save_video, load_insights, save_insights, gemini, notify

SNAPS = {"24h": 24, "72h": 72, "7d": 168}


def age_h(rec):
    return (now() - dt.datetime.fromisoformat(rec["created"])).total_seconds() / 3600


def biggest_drop(rec):
    s = now().date()
    curve = Y.retention_curve(rec["video_id"], rec["created"][:10], s.isoformat())
    if len(curve) < 10:
        return None
    worst = max(range(1, len(curve)), key=lambda i: curve[i - 1][1] - curve[i][1])
    t = curve[worst][0] * rec["duration"]
    scene = [sc for sc in rec["scenes"] if sc["start"] <= t][-1]["title"] if rec["scenes"] else ""
    return {"at_ratio": round(curve[worst][0], 2), "scene": scene}


def score(r):
    return r.get("views", 0) * (0.5 + r.get("averageViewPercentage", 0) / 100)


def next_thumbnail_option(rec):
    """Return the next exported concept, preserving compatibility with old records."""
    options = rec.get("thumbnail_options") or []
    if options:
        active = rec.get("active_thumbnail_drive_id") or options[0].get("drive_id")
        return next((row for row in options if row.get("drive_id") and row.get("drive_id") != active), None)
    ids = rec.get("thumb_ids") or []
    return {"drive_id": ids[1], "concept": "বিকল্প thumbnail", "score": None} if len(ids) > 1 else None


def thumbnail_test_eligible(report, config):
    """Require an actual CTR and enough impressions; never infer CTR from low view counts."""
    try:
        impressions = int(report.get("videoThumbnailImpressions", 0) or 0)
        ctr = float(report.get("videoThumbnailImpressionsClickRate"))
        if ctr > 1:
            ctr /= 100
        minimum = max(1, int(config.get("min_impressions_for_thumbnail_swap", 1000)))
        threshold = float(config.get("ctr_threshold", 0.04))
    except (TypeError, ValueError):
        return False
    return impressions >= minimum and 0 <= ctr < threshold


def main():
    c = cfg()["optimize"]
    videos = [v for v in load_videos() if v.get("video_id")]
    if not videos:
        return
    st = Y.stats([v["video_id"] for v in videos])
    today = now().date().isoformat()

    for rec in videos:
        a = age_h(rec)
        rep = Y.video_report(rec["video_id"], rec["created"][:10], today)
        rep["public_views"] = st.get(rec["video_id"], {}).get("viewCount", 0)
        for k, h in SNAPS.items():
            if a >= h and k not in rec["snapshots"]:
                rec["snapshots"][k] = rep
        rec["latest"] = rep

        # Change one packaging variable only after a meaningful impression sample.
        # Missing CTR is not evidence of poor performance; title and thumbnail are not changed together.
        ctr = rep.get("videoThumbnailImpressionsClickRate")
        if ctr is not None:
            try:
                ctr = float(ctr) / 100 if float(ctr) > 1 else float(ctr)
            except (TypeError, ValueError):
                ctr = None
        weak = thumbnail_test_eligible(rep, c)
        option = next_thumbnail_option(rec)
        if a >= c["thumb_swap_after_hours"] and weak and not rec.get("swapped", False) and option:
            try:
                with tempfile.TemporaryDirectory() as td:
                    p = Path(td) / "alt.jpg"
                    D.download(option["drive_id"], p)
                    if Y.set_thumbnail(rec["video_id"], p) is False:
                        raise RuntimeError("YouTube did not accept the alternate thumbnail")
                rec["active_thumbnail_drive_id"] = option["drive_id"]
                rec["active_thumbnail_candidate_id"] = option.get("candidate_id")
                rec["active_thumbnail_concept"] = option.get("concept")
                rec["active_thumbnail_heuristic_score"] = option.get("score")
                rec["swapped"] = True
                rec["thumbnail_experiment"] = {
                    "baseline_impressions": int(rep.get("videoThumbnailImpressions", 0) or 0),
                    "baseline_ctr": ctr,
                    "variant_concept": option.get("concept"),
                    "changed_at": now().isoformat(),
                    "title_unchanged": True,
                }
                notify(f"Swapped thumbnail only for {rec['video_id']} (CTR {ctr}; "
                       f"concept {option.get('concept')}, design score {option.get('score')})")
            except Exception as e:
                print("swap failed:", e)
        if "7d" in rec["snapshots"] and "drop" not in rec:
            rec["drop"] = biggest_drop(rec)
        save_video(rec)

    # ---- learn: category weights + lessons ----
    done = [v for v in videos if "7d" in v["snapshots"]]
    ins = load_insights()
    if len(done) >= 3:
        by = {}
        for v in done:
            by.setdefault(v["category"], []).append(score(v["snapshots"]["7d"]))
        prior = cfg()["category_mix"]
        avg = {k: sum(x) / len(x) for k, x in by.items()}
        tot = sum(avg.values()) or 1
        w = {k: 0.5 * prior.get(k, 0.1) + 0.5 * avg.get(k, 0) / tot for k in prior}
        w = {k: max(x, 0.08) for k, x in w.items()}   # keep exploring every category
        s = sum(w.values())
        ins["weights"] = {k: round(x / s, 3) for k, x in w.items()}
    if len(done) >= 4:
        rows = "\n".join(f"- [{v['category']}] \"{v['title']}\" views={v['snapshots']['7d'].get('views')} "
                         f"avg_view%={v['snapshots']['7d'].get('averageViewPercentage')} "
                         f"ctr={v['snapshots']['7d'].get('videoThumbnailImpressionsClickRate')} "
                         f"drop={v.get('drop')}" for v in done[-30:])
        try:
            ins["lessons"] = gemini(
                "Analyse these documentary videos (best and worst). Return 6 concrete, short rules to improve the "
                "NEXT videos' topics, titles, hooks and pacing. Mention where viewers drop off.\n" + rows +
                '\nReturn JSON: {"lessons":["..."]}')["lessons"][:8]
        except Exception as e:
            print("lessons failed:", e)
    save_insights(ins)
    print("insights:", ins)


if __name__ == "__main__":
    main()
