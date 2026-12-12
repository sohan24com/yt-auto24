"""Export a portable, source-attributed JSON/CSV edit decision list for each documentary."""
import csv
import json
from pathlib import Path


def build_timeline(scenes, starts, scene_durations, shot_plans, asset_manifest=None,
                   workdir=None, master_path=None):
    if not (len(scenes) == len(starts) == len(scene_durations) == len(shot_plans)):
        raise ValueError("scene timing and shot plan lengths must match")
    root = Path(workdir).resolve() if workdir else None
    shots = sorted(root.glob("shot*.mp4")) if root else []
    assets = list(asset_manifest or [])
    clips, cursor, shot_index = [], 0.0, 0
    for scene_index, (scene, scene_start, scene_duration, plan) in enumerate(
            zip(scenes, starts, scene_durations, shot_plans), 1):
        local = 0.0
        for shot_duration in plan:
            duration = float(shot_duration)
            asset = assets[shot_index] if shot_index < len(assets) and isinstance(assets[shot_index], dict) else {}
            shot_file = shots[shot_index].name if shot_index < len(shots) else None
            clips.append({
                "clip_id": f"v{shot_index + 1:04d}",
                "track": "V1",
                "scene": scene_index,
                "scene_title": str(scene.get("title", "")),
                "timeline_start": round(float(scene_start) + local, 3),
                "timeline_end": round(float(scene_start) + local + duration, 3),
                "duration": round(duration, 3),
                "rendered_shot": shot_file,
                "source": str(asset.get("source", "")),
                "source_url": str(asset.get("source_url", "")),
                "license": str(asset.get("license", "")),
                "license_url": str(asset.get("license_url", "")),
                "attribution": str(asset.get("credit") or asset.get("attribution") or ""),
                "asset_kind": "illustration" if str(asset.get("source", "")).startswith("Generated") else
                              ("graphic" if asset.get("context_fallback") else "footage"),
                "narration": str(scene.get("narration", "")),
                "emotion": str(scene.get("emotion", "")),
            })
            local += duration
            shot_index += 1
        cursor = max(cursor, float(scene_start) + float(scene_duration))
    return {
        "schema": "yt-auto24.timeline-edl.v1",
        "master": Path(master_path).name if master_path else None,
        "duration_seconds": round(cursor, 3),
        "tracks": [{"id": "V1", "kind": "video", "clips": clips}],
        "notes": [
            "Portable editorial reference; not a native Premiere/DaVinci project.",
            "Source/license fields are preserved where available; verify rights before reuse.",
            "Narration and soundtrack are rendered into the master; this EDL does not separate mixed stems.",
        ],
    }


def write_timeline(scenes, starts, scene_durations, shot_plans, asset_manifest,
                   workdir, master_path=None):
    root = Path(workdir)
    root.mkdir(parents=True, exist_ok=True)
    data = build_timeline(scenes, starts, scene_durations, shot_plans, asset_manifest,
                          root, master_path)
    json_path = root / "timeline_edl.json"
    csv_path = root / "timeline_edl.csv"
    temp = json_path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(json_path)
    with csv_path.open("w", newline="", encoding="utf-8-sig") as stream:
        fields = list(data["tracks"][0]["clips"][0]) if data["tracks"][0]["clips"] else [
            "clip_id", "track", "scene", "scene_title", "timeline_start", "timeline_end",
            "duration", "rendered_shot", "source", "source_url", "license", "license_url",
            "attribution", "asset_kind", "narration", "emotion"]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(data["tracks"][0]["clips"])
    return {"json": json_path, "csv": csv_path, "clip_count": len(data["tracks"][0]["clips"]),
            "duration_seconds": data["duration_seconds"]}
