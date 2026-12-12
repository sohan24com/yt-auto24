import json

import pytest

from src import edl


def test_build_timeline_preserves_scene_timing_and_rights():
    data = edl.build_timeline(
        [{"title": "Opening", "narration": "A mystery.", "emotion": "suspense"},
         {"title": "Evidence", "narration": "Records show." , "emotion": "serious"}],
        [0, 4], [4, 6], [[2, 2], [3, 3]],
        [{"source": "Archive", "source_url": "https://example.org/a",
          "license": "CC BY", "license_url": "https://creativecommons.org/licenses/by/4.0/",
          "credit": "Archive credit"},
         {"source": "Generated illustration"},
         {"source": "Wikimedia Commons", "license": "CC0"},
         {"source": "Generated context card", "context_fallback": True}],
        master_path="/tmp/final.mp4")
    clips = data["tracks"][0]["clips"]
    assert data["schema"] == "yt-auto24.timeline-edl.v1"
    assert [(c["timeline_start"], c["timeline_end"]) for c in clips] == [
        (0.0, 2.0), (2.0, 4.0), (4.0, 7.0), (7.0, 10.0)]
    assert clips[0]["license_url"].startswith("https://")
    assert clips[0]["attribution"] == "Archive credit"
    assert clips[1]["asset_kind"] == "illustration"
    assert clips[3]["asset_kind"] == "graphic"


def test_write_timeline_creates_json_and_csv(tmp_path):
    result = edl.write_timeline(
        [{"title": "One", "narration": "Hello", "emotion": "calm"}],
        [0], [2], [[2]], [{"source": "Stock", "license": "CC0"}],
        tmp_path, "final.mp4")
    assert result["clip_count"] == 1
    payload = json.loads(result["json"].read_text(encoding="utf-8"))
    assert payload["master"] == "final.mp4"
    assert result["csv"].is_file()


def test_build_timeline_rejects_misaligned_inputs():
    with pytest.raises(ValueError):
        edl.build_timeline([], [0], [], [])
