"""One real ~80 second sample of the full visual design system: real licensed footage and archive images from the
normal free sources, real voice, music, subtitles, and the explainer / panel layer. Nothing is uploaded or published.

Run from the 'cinematic-sample' workflow (needs the same secrets as generate-video). The result is
.work/sample/sample.mp4 plus sample_report.txt. Anything that cannot be found is reported, never faked.
"""
import json
import os
import sys
from pathlib import Path

from . import edit as E, evidence_frame as EVID, explain as EX, footage as F, mapview as MAPS, diagram as DIAG
from . import panels as PANELS, relevance as RELEVANCE, voice as V

TOPIC = "The sinking of the Titanic"
SETTING = "North Atlantic, April 1912"
SCENES = [
    ("The voyage", "In April 1912 the Titanic left Southampton on her first voyage to New York. "
     "She was the largest ship afloat, and 2,224 people were aboard.", "Titanic leaving Southampton 1912", "Southampton docks 1912"),
    ("The speed", "She cruised at about 22 knots. At that speed, in 10 hours she covered 22 times 10, which is 220 nautical miles, "
     "crossing the cold North Atlantic.", "North Atlantic ocean liner", "ocean liner at sea"),
    ("The night", "She left on 10 April 1912, struck an iceberg on 14 April 1912, and sank on 15 April 1912. "
     "Why did she sink? The iceberg tore open her hull below the waterline.", "iceberg North Atlantic", "iceberg ocean"),
    ("The lifeboats", "The lifeboats could carry only 1,178 people, while 2,224 were aboard. "
     "That was a serious drawback, but the rules of the time had not required more.", "Titanic lifeboats", "lifeboat ship 1912"),
    ("What changed", "After 1912 every ship had to carry lifeboats for everyone aboard and keep its radio on day and night. "
     "Those rules still protect travellers today.", "ship radio operator 1912", "ocean liner safety"),
]


def main():
    wd = Path(os.environ.get("SAMPLE_DIR", ".work/sample")).resolve()
    wd.mkdir(parents=True, exist_ok=True)
    report = []
    scenes = [{"title": t, "narration": n, "emotion": "calm", "setting": SETTING} for t, n, *_ in SCENES]
    voice_wav, durs, engine = V.build_voice(scenes, wd)
    durs, refit = V.fit_timing(wd, durs)
    if refit:
        voice_wav = wd / "voice.wav"
    total = sum(durs)
    report.append(f"voice {total:.0f}s ({engine})")
    F.reset()
    F.set_historical(True)
    F.set_topic(TOPIC)
    plans = [E.plan_shots(d, fast=10.0 if i == 0 else 0.0, scene=scenes[i], scene_index=i, scene_count=len(scenes))
             for i, d in enumerate(durs)]
    wiki = F.wiki_pool([TOPIC, SETTING], wd)
    used, assets, n_shots = set(), [], sum(len(p) for p in plans)
    for si, plan in enumerate(plans):
        row = []
        for bi, _ in enumerate(plan):
            q, alt = SCENES[si][2], SCENES[si][3]
            row.append(F.gather_shot(q if bi % 2 == 0 else alt, alt if bi % 2 == 0 else q, scenes[si]["narration"], SETTING,
                                     used, wd, wiki, total_shots=n_shots))
        assets.append(row)
    flat = [a for row in assets for a in row]
    positions = [(si, bi) for si, row in enumerate(assets) for bi, _ in enumerate(row)]
    contexts = [" ".join((scenes[si]["narration"], TOPIC, SETTING, SCENES[si][2], SCENES[si][3])) for si, _ in positions]
    kept = set(RELEVANCE.audit(flat, contexts,
                               lambda i, bad: F.gather_shot(SCENES[positions[i][0]][3], SCENES[positions[i][0]][2],
                                                            scenes[positions[i][0]]["narration"], SETTING, used, wd, wiki,
                                                            total_shots=n_shots, rejected={a.get("asset_id", "") for a in bad}),
                               lambda i: None,
                               make_card=lambda i: F._context_card(SCENES[positions[i][0]][2], scenes[positions[i][0]]["narration"],
                                                                   SETTING, wd, variant=i + 50)))
    it = iter(flat)
    assets = [[next(it) for _ in row] for row in assets]       # the audit edited `flat` in place
    cards = sum(1 for a in flat if a.get("is_context_fallback"))
    real = sum(1 for a in flat if not a.get("is_context_fallback") and not a.get("is_illustration"))
    report.append(f"shots {len(flat)}: real footage/photos {real}, illustrations {sum(1 for a in flat if a.get('is_illustration'))}, "
                  f"graphic cards {cards}")
    EX.plan(scenes, TOPIC)
    MAPS.attach(scenes, wd)
    DIAG.attach(scenes, wd)
    EX.limit_heavy(scenes)
    PANELS.attach(scenes, wd)
    EVID.attach(scenes, assets, wd)
    out = wd / "sample.mp4"
    E.assemble(scenes, durs, plans, assets, voice_wav, wd, out, hook_text="THE NIGHT THE TITANIC SANK", category="history")
    report.append(f"explainers kept: " + json.dumps({k: sum(1 for s in scenes if (s.get('explain') or {}).get(k))
                                                      for k in ("board", "chart", "timeline", "panel_pngs", "takeaways", "casefile",
                                                                "map_png", "evidence_png", "context", "scale")}))
    report.append("credits: " + "; ".join(sorted(F.credits)))
    (wd / "sample_report.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    print(f"sample written: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
