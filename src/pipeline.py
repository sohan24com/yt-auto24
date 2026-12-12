"""One run = one finished documentary: topic -> script -> fact-check -> voice -> footage -> edit
-> quality gate -> thumbnails -> Drive -> YouTube -> Short -> memory."""
import datetime as dt, hashlib, json, os, re, shutil, subprocess, tempfile, traceback
from pathlib import Path
from . import topic as T, script as S, voice as V, footage as F, edit as E, explain as EX, focus as FOCUS, mapview as MAPS, diagram as DIAG, evidence_frame as EVID, icons as ICONS, panels as PANELS, relevance as RELEVANCE, split as SPLIT, report as REPORT
from . import thumbnail as TH, shorts as SH, drive as D, youtube as Y
from .common import cfg, now, load_videos, save_video, notify
from . import quality, quality_score as QS, story as STORY, three_d as THREE_D, edl as EDL
from .evidence import evidence_record, manifest_rows
from . import director as DR, toolchain as TC
from . import vision as VISION
from . import portrait as PT
from . import illustrate as ILL, captions as CAP

CHECKPOINT_VERSION = 3
SHORT_RETRY_LIMIT = 3


def _state_path(wd):
    return Path(wd) / "checkpoint.json"


def _load_state(wd):
    try:
        state = json.loads(_state_path(wd).read_text(encoding="utf-8"))
        if isinstance(state, dict) and state.get("version") == CHECKPOINT_VERSION:
            return state
    except (OSError, ValueError, TypeError):
        pass
    return {"version": CHECKPOINT_VERSION}


def _save_state(wd, state):
    path = _state_path(wd)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _query_fields(row):
    """(q, alt, real, draw) from a stored shot query; older saved rows only have (q, alt)."""
    row = list(row) + ["", ""]
    return row[0], row[1], row[2], row[3]


def _asset_to_json(asset):
    result = dict(asset)
    result["path"] = str(asset["path"])
    result["match_words"] = sorted(asset.get("match_words", set()))
    return result


def _asset_from_json(asset):
    return {**asset, "path": Path(asset["path"]), "match_words": set(asset.get("match_words", []))}


def _state_fingerprint(config, today, job_id=None):
    return hashlib.sha256(json.dumps({"date": today.isoformat(), "job_id": job_id, "config": config},
                                    sort_keys=True, default=str).encode()).hexdigest()


def run_window_expired(today, start_date, days):
    """A zero or negative day count means the scheduled production has no end date."""
    limit = int(days)
    return limit > 0 and (today - dt.date.fromisoformat(str(start_date))).days + 1 > limit


def stamp(t):
    t = int(t)
    return f"{t // 60}:{t % 60:02d}"


def media_problems(path, expected_duration=None, portrait=False, min_bytes=1 << 20,
                    expected_fps=None, deep=False):
    """Compatibility wrapper around the shared FFmpeg/FFprobe quality checker."""
    issues = quality.validate_video(path, expected_duration=expected_duration, portrait=portrait,
                                    min_bytes=min_bytes, expected_fps=expected_fps, deep=deep)
    # Resolution, frame rate, codec, decode, timing and audio failures all block publication.
    return issues


def gate(final, total, reuse, asset_manifest=None, music_path=None, voice_path=None, script=None, word_timings=None):
    c = cfg()["video"]
    bad = []
    audio_review = {}
    caption_issues = []
    if not (c["min_seconds"] <= total <= c["max_seconds"]):
        bad.append(f"duration {total:.0f}s outside {c['min_seconds']}-{c['max_seconds']}")
    if reuse > c["max_footage_reuse"]:
        bad.append(f"footage reuse {reuse:.0%}")
    bad.extend(media_problems(final, expected_duration=total, min_bytes=20 << 20,
                              expected_fps=30, deep=True))
    caption_issues = quality.validate_ass(Path(final).parent / "subs.ass", total)
    bad.extend(caption_issues)
    try:
        audio = E.audio_quality_review(final, total)
        audio_review = audio
        target = float(cfg().get("audio", {}).get("target_lufs", -14.0))
        peak_limit = float(cfg().get("audio", {}).get("true_peak_dbtp", -1.0))
        if abs(float(audio["input_i"]) - target) > 1.5:
            bad.append(f"integrated loudness {float(audio['input_i']):.1f} LUFS outside target {target:.1f} ±1.5")
        if float(audio["input_tp"]) > peak_limit + 0.3:
            bad.append(f"true peak {float(audio['input_tp']):.1f} dBTP exceeds {peak_limit:.1f} dBTP")
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        bad.append(f"audio loudness review failed: {type(exc).__name__}")
    if music_path is not None:
        try:
            music_review = E.music_quality_review(music_path, mixed_path=final, voice_path=voice_path)
            if not music_review.get("ok"):
                message = ("Music audibility/dialogue-balance warning: " +
                           str(music_review.get("reason", "level outside recommended range")))
        except Exception as exc:
            # This advisory must never prevent a publishable, otherwise valid master.
            message = f"Music audibility/dialogue-balance review unavailable ({type(exc).__name__})"
        else:
            if music_review.get("ok"):
                message = ""
        if message:
            print("WARNING:", message)
            notify(message)
    vision_review = (script or {}).get("_vision_review", {})
    vision_required = bool(cfg().get("publishing", {}).get("require_vision_review", True))
    render_only = os.environ.get("YT_AUTO24_RENDER_ONLY", "").strip() == "1"
    vision_rows = vision_review.get("shots", []) if isinstance(vision_review, dict) else []
    if vision_required and not render_only:
        incomplete = [row for row in vision_rows if row.get("status") != "verified"]
        if incomplete:
            bad.append(f"semantic visual review incomplete: {len(incomplete)}/{len(vision_rows)} shots need review")
    allowed = {"provider_terms", "allowed_public_domain", "allowed_attribution", "original_generated"}
    for row in asset_manifest or []:
        label = row.get("asset_id") or row.get("source") or "unknown asset"
        if not row.get("context_fallback") and int(row.get("match_score", 0) or 0) < 1:
            bad.append(f"footage relevance is unverified: {label}")
        if row.get("license_status") not in allowed:
            bad.append(f"asset license needs review: {label}")
        if not row.get("source_url") or not row.get("license"):
            bad.append(f"asset provenance is incomplete: {label}")
        if row.get("license_status") != "original_generated" and not row.get("license_url"):
            bad.append(f"asset license URL is missing: {label}")
    try:
        report = QS.score_documentary(
            script=script, asset_manifest=asset_manifest, reuse=reuse, duration=total,
            duration_range=(c["min_seconds"], c["max_seconds"]), media_issues=bad,
            audio_review=audio_review, captions_ok=not caption_issues,
        )
        report["visual_semantic_match"] = vision_review
        report["word_timing"] = V.word_timing_report(
            Path(final).parent, (script or {}).get("scenes", []), timings=word_timings)
        if report["word_timing"]["warning"]:
            print("CAPTION TIMING WARNING:", report["word_timing"]["warning"])
        try:
            report["visual_continuity"] = quality.visual_continuity_report(
                final, total, Path(final).parent / "visual_review.jpg")
            if report["visual_continuity"]["flagged_transitions"]:
                print("VISUAL REVIEW WARNING:", len(report["visual_continuity"]["flagged_transitions"]),
                      "large sampled shot changes; inspect visual_review.jpg")
        except Exception as visual_exc:
            report["visual_continuity"] = {"status": "unavailable",
                                           "warning": type(visual_exc).__name__}
        try:
            report["three_d"] = json.loads(
                (Path(final).parent / "three_d_report.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            report["three_d"] = {"status": "not_run"}
        report_path = Path(final).parent / "quality_report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("DOCUMENTARY QUALITY SCORE:", report["score"], "/ 100")
        for name, value in report["dimensions"].items():
            print(f"  {name}: {value}/100")
        for blocker in report["hard_blockers"]:
            print("  QUALITY BLOCKER:", blocker)
    except Exception as exc:
        bad.append(f"quality score report failed: {type(exc).__name__}")
    return bad


_RENDER_MEDIA_MARKERS = (
    "long black section", "frozen section", "loudness", "audio/video duration",
    "output duration", "audio peak", "true peak", "wrong resolution", "wrong frame rate",
    "wrong video codec", "wrong pixel format", "wrong audio codec",
    "full-file ffmpeg decode failed", "missing or undersized output file",
    "subtitle file", "subtitle event", "malformed subtitle", "invalid subtitle",
    "asset license needs review", "asset provenance is incomplete", "asset license url is missing",
    "footage reuse",
)


def _audit_relevance(flat, contexts, regather, replaced, make_card=None):
    """Fail closed if the mandatory deterministic footage relevance audit cannot complete."""
    try:
        return RELEVANCE.audit(flat, contexts, regather, replaced, make_card=make_card)
    except Exception as exc:
        raise RuntimeError(
            f"publish held: mandatory footage relevance audit failed ({type(exc).__name__})"
        ) from exc


def _is_render_media_feedback(problems):
    """Only classify a retry as render-only when every issue is a media-gate issue."""
    return bool(problems) and all(
        any(marker in str(problem).casefold() for marker in _RENDER_MEDIA_MARKERS)
        for problem in problems
    )


def _shots_for_media_feedback(problems, plans):
    """Map black/frozen timestamps in the rendered timeline to flattened shot indices."""
    target_times = []
    for problem in problems or []:
        if "black section" not in str(problem).casefold() and "frozen section" not in str(problem).casefold():
            continue
        match = re.search(r"(?:black|frozen) section at ([0-9.]+)s", str(problem), re.I)
        if match:
            target_times.append(float(match.group(1)))
    shot_index, cursor, targets = 0, 0.0, {}
    for scene_plan in plans:
        for duration in scene_plan:
            end = cursor + float(duration)
            for moment in target_times:
                if cursor <= moment < end:
                    targets.setdefault(shot_index, []).append(moment)
            cursor = end
            shot_index += 1
    return targets


def _narration_budget_feedback(script, limits, reported_count=None):
    """Give the retry prompt a corrective instruction that matches the deficit."""
    current = (int(reported_count) if reported_count is not None else
               S.words(script.get("scenes", [])) if isinstance(script, dict) else 0)
    target = (int(limits["words_min"]) + int(limits["words_max"])) // 2
    minimum = int(limits["words_min"] * 0.9)
    if current < minimum:
        return (
            f"Narration budget is under length: current {current}; minimum {minimum}; target {target}. "
            f"Add at least {minimum - current} substantive, evidence-supported words across scenes 2-17. "
            "Expand context, evidence, consequences, and causal links; preserve the short opening and outro. "
            "Do not compress."
        )
    return (
        f"Narration budget is over length: current {current}; target {target}; "
        f"hard maximum {limits['words_max']}. Remove repeated exposition and decorative filler across scenes "
        "while preserving evidence, causality, uncertainty, and payoffs."
    )


def _expand_short_script(topic, script, issues, limits, passes=3):
    """When a draft is only too short, add to it instead of regenerating everything."""
    minimum = int(limits["words_min"] * 0.9)
    for _ in range(passes):
        scenes = script.get("scenes") if isinstance(script, dict) else None
        if not scenes or not any(str(issue).startswith("word count ") for issue in issues):
            break
        try:
            before = S.words(scenes)
            if before >= minimum:
                break
            longer = S.expand_script(topic, script)
            after = S.words(longer.get("scenes", []))
        except Exception as exc:
            print("script expansion unavailable:", type(exc).__name__)
            break
        if after <= before:
            break
        print(f"script expanded: {before} -> {after} words (minimum {minimum})")
        script = longer
        issues = list(S.valid(script))
    return script, issues


def _fact_check_and_attach(script, enabled=True):
    """Run live claim checks when enabled and preserve the generated story plan."""
    if not enabled:
        checked = dict(script)
        checked["_fact_check"] = evidence_record([], "disabled by publishing config")
    else:
        try:
            checked = S.fact_check(script)
        except Exception as exc:
            print("WARNING: fact_check failed; continuing without verified evidence:", type(exc).__name__)
            checked = dict(script)
            checked["_fact_check"] = evidence_record([], type(exc).__name__)
    checked = STORY.preserve_planning(script, checked)
    checked = STORY.align_visual_anchors(checked)
    checked = STORY.reconcile_loop_references(checked)
    for key in ("setting", "wiki_terms", "hook_text"):
        checked[key] = script.get(key) or checked.get(key) or ([] if key == "wiki_terms" else "")
    return STORY.attach_evidence(checked, checked.get("_fact_check", {}))


def _same_scene_narration(left, right):
    """Return whether two drafts have identical scene narration suitable for voice reuse."""
    if not isinstance(left, dict) or not isinstance(right, dict):
        return False
    left_scenes, right_scenes = left.get("scenes"), right.get("scenes")
    if not isinstance(left_scenes, list) or not isinstance(right_scenes, list):
        return False
    return (len(left_scenes) == len(right_scenes)
            and all(isinstance(a, dict) and isinstance(b, dict)
                    and str(a.get("narration", "")).strip() == str(b.get("narration", "")).strip()
                    for a, b in zip(left_scenes, right_scenes)))


def _script_repair_feedback(problems):
    """Add precise repair directions for common structured-story failures."""
    feedback = list(problems or [])
    hook_issues = (
        "retention: opening hook must create a specific question",
        "retention: scene 1 field 'opens_loop' must be a non-empty list of registered loop IDs",
    )
    if any(issue in feedback for issue in hook_issues):
        feedback.append(
            "Hook-loop repair: set scenes[0]['opens_loop'] to ['L1']; add an open_loops entry "
            "with id='L1', a specific question, opened_scene=1, and payoff_scene between 2 and 17; "
            "the payoff scene must include 'L1' in pays_off."
        )
    for issue in tuple(feedback):
        timing_issue = re.search(
            r"retention: actual scene (\d+) progression interval is ([\d.]+)s, outside ([\d.]+)-([\d.]+)s",
            str(issue),
        )
        if timing_issue:
            scene, actual, minimum, maximum = timing_issue.groups()
            if float(actual) < float(minimum):
                feedback.append(
                    f"Timing repair: expand scene {scene}'s narration with substantive, evidence-supported "
                    f"context or causal detail until its measured voice duration reaches at least {minimum} "
                    f"seconds (target range {minimum}-{maximum} seconds); do not add filler."
                )
            else:
                feedback.append(
                    f"Timing repair: trim scene {scene}'s narration while preserving evidence and causality "
                    f"until its measured voice duration is at most {maximum} seconds."
                )
        if issue in ("missing documentary outro/payoff",
                     "ending: final scene needs a satisfying resolution and natural outro"):
            feedback.append(
                "Outro repair: scene 18 narration must contain 20-30 words and end with a concise, natural "
                "viewer invitation; scene 17 must deliver the evidence-bounded resolution."
            )
        if issue == "ending: no story loop is resolved before the outro":
            feedback.append(
                "Payoff repair: choose an open_loops ID and include it in pays_off in its registered payoff "
                "scene 2-17; keep payoff_scene aligned with that scene number."
            )
    return feedback


def _requested_topic():
    """Return a validated one-run topic override, or None for automatic selection."""
    value = os.environ.get("DOCUMENTARY_TOPIC", "").strip()
    if len(value) > 240:
        raise ValueError("DOCUMENTARY_TOPIC must be 240 characters or fewer")
    return value or None


def build_once(wd, validation_feedback=None):
    wd = Path(wd)
    state = _load_state(wd)
    F.reset()
    require_evidence = bool(cfg().get("publishing", {}).get("require_search_linked_fact_check", False))
    # A manual topic is optional; an empty input preserves the curated automatic topic queue.
    requested_topic = _requested_topic()
    topic = state.get("topic") or (requested_topic if requested_topic else T.choose_topic())
    state["topic"] = topic
    _save_state(wd, state)
    print("TOPIC:", topic)
    script = None
    fact_checked_this_run = False
    problems = list(validation_feedback or [])
    script = state.get("script")
    if not isinstance(script, dict):
        script = state.get("script_draft")
    previous_script = script if isinstance(script, dict) else None
    render_only_retry = _is_render_media_feedback(validation_feedback)
    if render_only_retry:
        print("QUALITY GATE media-only repair: reusing checkpointed script and voice; no LLM calls")
    needs_script = not isinstance(script, dict)
    if not needs_script and not render_only_retry:
        needs_script = bool(S.valid(script)) or bool(validation_feedback)
    if needs_script:
        if validation_feedback and not render_only_retry:
            state.pop("geometry", None)
            state.pop("assets", None)
            for artifact in ("final.mp4", "audio_report.json", "subs.ass"):
                (wd / artifact).unlink(missing_ok=True)
        previous_draft = state.get("script_draft")
        if not isinstance(previous_draft, dict):
            previous_draft = script if isinstance(script, dict) else None
        repair_guidance = list(state.get("script_feedback") or validation_feedback or [])
        max_attempts = 4
        for attempt in range(1, max_attempts + 1):
            script = S.write_script(topic, validation_feedback=repair_guidance,
                                    previous_draft=previous_draft)
            script, validation_issues = _expand_short_script(
                topic, script, list(S.valid(script)), cfg()["video"])
            problems = _script_repair_feedback(validation_issues)
            if not validation_issues:
                if isinstance(script, dict):
                    state["script_draft"] = script
                    state["script_feedback"] = []
                    _save_state(wd, state)
                break
            print(f"script rejected (draft {attempt}/{max_attempts}):", problems)
            previous_draft = script if isinstance(script, dict) else None
            limits = cfg()["video"]
            word_count_issue = next((str(issue) for issue in validation_issues
                                     if str(issue).startswith("word count ")), None)
            if word_count_issue:
                try:
                    reported_count = int(word_count_issue.split()[2])
                except (IndexError, ValueError):
                    reported_count = None
                problems.append(_narration_budget_feedback(script, limits, reported_count))
            # Word counts from older drafts would contradict the newest one.
            repair_guidance = [item for item in repair_guidance
                               if not str(item).startswith(("word count ", "Narration budget is "))]
            repair_guidance = list(dict.fromkeys(repair_guidance + problems))
            if isinstance(script, dict):
                state["script_draft"] = script
                state["script_feedback"] = list(repair_guidance)
                _save_state(wd, state)
        else:
            raise RuntimeError(f"could not produce a valid script: {problems}")
        script = _fact_check_and_attach(script, enabled=require_evidence)
        narration_unchanged = _same_scene_narration(previous_script, script)
        if validation_feedback and not render_only_retry and not narration_unchanged:
            state.pop("voice", None)
            (wd / "voice.wav").unlink(missing_ok=True)
            print("QUALITY GATE script repair: narration changed; rebuilding voice audio")
        elif validation_feedback and not render_only_retry and narration_unchanged:
            print("QUALITY GATE script repair: narration unchanged; reusing voice audio")
        fact_checked_this_run = True
        state.pop("script_draft", None)
        state.pop("script_feedback", None)
        state["script"] = script
        _save_state(wd, state)
    if (require_evidence
            and script.get("_fact_check", {}).get("status") != "search_linked"
            and not fact_checked_this_run):
        # An interrupted/failed run may have checkpointed a valid script with an
        # unavailable fact-check provider. Reuse the script, but retry grounded
        # research instead of treating a not_verified result as a completed stage.
        script = _fact_check_and_attach(script)
        state["script"] = script
        _save_state(wd, state)
    checked = script
    fact_status = checked.get("_fact_check", {}).get("status")
    if require_evidence and fact_status != "search_linked":
        raise RuntimeError("publish held: this run has no valid search-linked claim evidence")
    story_issues = STORY.validate_blueprint(checked, require_evidence=require_evidence)
    if story_issues:
        raise RuntimeError("publish held by story quality checks: " + "; ".join(story_issues[:12]))
    checked["story_quality"] = STORY.quality_score(checked, require_evidence=require_evidence)
    script = checked
    scenes = script["scenes"]

    voice_state = state.get("voice", {})
    voice_wav = wd / "voice.wav"
    if voice_wav.is_file() and voice_state.get("durations") and voice_state.get("engine"):
        durs, engine = voice_state["durations"], voice_state["engine"]
    else:
        voice_wav, durs, engine = V.build_voice(scenes, wd)
        state["voice"] = {"durations": durs, "engine": engine}
        _save_state(wd, state)
    durs, refitted = V.fit_timing(wd, durs)
    if refitted:
        voice_wav = wd / "voice.wav"
        state["voice"] = {"durations": durs, "engine": engine}
        state.pop("geometry", None)
        state.pop("assets", None)
        for artifact in ("final.mp4", "audio_report.json", "subs.ass"):
            (wd / artifact).unlink(missing_ok=True)
        _save_state(wd, state)
    total = sum(durs)
    print(f"voice {total:.0f}s ({engine})")
    limits = cfg()["video"]
    timing = cfg().get("story", {})
    timing_issues = STORY.validate_timing(
        script, durs,
        min_scene=float(timing.get("min_progression_seconds", 20)),
        max_scene=float(timing.get("max_progression_seconds", 45)),
        max_hook=float(timing.get("hook_max_seconds", 5)),
        max_total=float(limits["max_seconds"]),
        min_outro=float(timing.get("min_outro_seconds", 5)),
        max_outro=float(timing.get("max_outro_seconds", 20)),
        min_scene_17=float(timing.get("scene_17_min_seconds", 10)),
    )
    if timing_issues:
        print("QUALITY GATE failed before footage:", timing_issues)
        return topic, script, scenes, durs, [], Path(wd) / "final.mp4", total, timing_issues
    if not (limits["min_seconds"] <= total <= limits["max_seconds"]):
        problem = f"voice duration {total:.0f}s outside {limits['min_seconds']}-{limits['max_seconds']}s"
        print("QUALITY GATE failed before footage:", problem)
        return topic, script, scenes, durs, [], Path(wd) / "final.mp4", total, [problem]

    for i, scene in enumerate(scenes):
        scene["role"] = DR.scene_role(i, len(scenes))
        scene["category"] = topic.get("category", "") if isinstance(topic, dict) else ""
        scene["setting"] = script.get("setting") or ""
    geometry = state.get("geometry")
    spoken_timings = None
    if geometry:
        plans, queries, beats_ = geometry["plans"], geometry["queries"], geometry["beats"]
    else:
        plans = [E.plan_shots(d, fast=10.0 if i == 0 else 0.0, scene=scenes[i],
                              scene_index=i, scene_count=len(scenes)) for i, d in enumerate(durs)]
        F.set_historical(S.is_historical(topic, script))
        F.set_topic(topic)
        if F.historical():
            print("historical topic: modern stock footage is off; archives and period illustrations only")
        beats_ = S.beats(scenes, durs, plans)
        try:
            spoken_timings = V.word_times(wd, scenes)
            if any(spoken_timings):
                plans, beats_ = S.snap_plans(scenes, durs, plans, spoken_timings)
                print(f"shots aligned to spoken phrases in {sum(1 for t in spoken_timings if t)}/{len(scenes)} scenes")
            else:
                print("word timings unavailable; shots use proportional timing")
        except Exception as exc:
            print(f"phrase alignment skipped ({type(exc).__name__})")
            plans = [E.plan_shots(d, fast=10.0 if i == 0 else 0.0, scene=scenes[i],
                                  scene_index=i, scene_count=len(scenes)) for i, d in enumerate(durs)]
            beats_ = S.beats(scenes, durs, plans)
        queries = S.shot_queries(topic, script, scenes, beats_)
        state["geometry"] = {"plans": plans, "queries": queries, "beats": beats_}
        state["assets"] = []
        _save_state(wd, state)
    # Older resumable checkpoints may contain a legacy fictional-character prompt suffix.
    queries = [[(q, alt, real, re.sub(
        r"\s*Recurring fictional character appearance \(keep identical\):.*$", "", draw,
        flags=re.IGNORECASE)) for q, alt, real, draw in (_query_fields(item) for item in row)]
        for row in queries]
    media_shots = _shots_for_media_feedback(validation_feedback, plans) if render_only_retry else {}
    wiki_terms = list(dict.fromkeys(
        [str(t) for t in script.get("wiki_terms", []) if t]
        + [str(topic.get("topic", ""))[:70] if isinstance(topic, dict) else "", str(script.get("setting") or "")[:70]]))
    wiki = F.wiki_pool([t for t in wiki_terms if t.strip()], wd) if not render_only_retry or media_shots else []
    n_shots = sum(len(p) for p in plans)
    flat = [_asset_from_json(a) for a in state.get("assets", [])]
    used = set()
    if any(not a["path"].is_file() for a in flat):
        flat = []
    for asset in flat:
        if asset.get("source"):
            F.credits.add(asset["source"])
        if asset.get("license_status") == "allowed_attribution" and asset.get("credit"):
            F.attributions.append(asset["credit"])
        if not asset.get("reused"):
            used.add(asset["path"].stem)
            F._all.append(asset)
            if asset.get("content_hash"):
                F._content_hashes[asset["content_hash"]] = asset["path"].stem
    restored_wiki = {str(asset["path"]) for asset in flat
                     if asset.get("source") == "Wikimedia Commons"}
    for item in wiki:
        if str(item["path"]) in restored_wiki:
            item["used"] = True
            F._wiki_used[0] += 1
    rejected_assets = set(str(value) for value in state.get("rejected_assets", []))
    assets, asset_index = [], 0
    for si in range(len(scenes)):
        row = []
        for bi in range(len(plans[si])):
            q, alt, real, _draw = _query_fields(queries[si][bi])
            is_new_asset = asset_index >= len(flat)
            replace_failed_shot = asset_index in media_shots
            if is_new_asset:
                asset = F.gather_shot(q, alt, beats_[si][bi], script.get("setting", ""), used, wd, wiki,
                                      total_shots=n_shots, rejected=rejected_assets, real=real)
                flat.append(asset)
            else:
                asset = flat[asset_index]
            if replace_failed_shot and not is_new_asset:
                old_asset = asset
                rejection_keys = [old_asset.get("asset_id", ""), old_asset.get("path", Path()).stem,
                                  old_asset.get("content_hash", "")]
                rejection_keys = [str(key) for key in rejection_keys if key]
                rejected_assets.update(rejection_keys)
                used.update(rejection_keys)
                state["rejected_assets"] = sorted(rejected_assets)
                asset = F.gather_shot(q, alt, beats_[si][bi], script.get("setting", ""),
                                      used, wd, wiki, total_shots=n_shots,
                                      rejected=rejected_assets, real=real)
                flat[asset_index] = asset
                shot_path = wd / f"shot{asset_index:04d}.mp4"
                shot_path.unlink(missing_ok=True)
                moments = ", ".join(f"{moment:.1f}s" for moment in media_shots[asset_index])
                print(f"Replacing failed footage for shot {asset_index} at {moments}: "
                      f"{old_asset.get('asset_id', old_asset.get('source', 'unknown'))} -> "
                      f"{asset.get('asset_id', asset.get('source', 'fallback'))}")
            elif replace_failed_shot:
                shot_path = wd / f"shot{asset_index:04d}.mp4"
                shot_path.unlink(missing_ok=True)
                print(f"Refreshing footage for failed shot {asset_index} at "
                      f"{', '.join(f'{moment:.1f}s' for moment in media_shots[asset_index])}")
            if is_new_asset or replace_failed_shot:
                state["assets"] = [_asset_to_json(a) for a in flat]
                _save_state(wd, state)
            row.append(asset)
            asset_index += 1
        assets.append(row)
        print(f"scene {si + 1}/{len(scenes)} footage ready", flush=True)
    # Optional picture-versus-narration check; any failure keeps the footage above.
    positions = [(si, bi) for si, plan in enumerate(plans) for bi in range(len(plan))]

    def regather(index, bad_assets):
        si, bi = positions[index]
        for bad in bad_assets:
            keys = [bad.get("asset_id", ""), Path(bad.get("path", "")).stem, bad.get("content_hash", "")]
            keys = [str(key) for key in keys if key]
            rejected_assets.update(keys)
            used.update(keys)
        before = set(F.credits)
        q, alt, real, _draw = _query_fields(queries[si][bi])
        new = F.gather_shot(q, alt, beats_[si][bi], script.get("setting") or "", used, wd, wiki,
                            total_shots=n_shots, rejected=rejected_assets, real=real)
        if str(new.get("source", "")).startswith("Generated"):
            F.credits.intersection_update(before)   # an unused card must not be credited
        return new

    def replaced(index):
        (wd / f"shot{index:04d}.mp4").unlink(missing_ok=True)
        (wd / "final.mp4").unlink(missing_ok=True)

    contexts = [" ".join((str(beats_[si][bi]), str(scenes[si].get("narration", "")),
                          str(topic.get("topic", "") if isinstance(topic, dict) else topic), str(script.get("setting") or ""),
                          *_query_fields(queries[si][bi])[:3]))
                for si, bi in positions]
    _audit_relevance(
        flat, contexts, regather, replaced,
        make_card=lambda i: F._context_card(_query_fields(queries[positions[i][0]][positions[i][1]])[0],
                                           beats_[positions[i][0]][positions[i][1]],
                                           script.get("setting") or "", wd, variant=i + 50),
    )
    vision_summary = {"checked": 0, "poor": 0, "replaced": 0, "still_poor": 0}
    try:
        vision_summary = VISION.review_footage(
            flat, [beats_[si][bi] for si, bi in positions], regather, replaced,
            topic=topic.get("topic", "") if isinstance(topic, dict) else str(topic))
    except Exception as exc:
        print(f"vision check skipped after an internal error ({type(exc).__name__})")
    fcfg = cfg().get("footage", {})
    try:
        if fcfg.get("illustrations", True):
            vf = VISION.Verifier(topic=topic.get("topic", "") if isinstance(topic, dict) else str(topic),
                                 max_calls=40)
            ILL.fill_weak(flat, [beats_[si][bi] for si, bi in positions],
                          [_query_fields(queries[si][bi])[3] for si, bi in positions], wd,
                          script.get("setting") or "", replaced, verifier=vf,
                          cap=int(fcfg.get("historical_illustration_cap", 50) if F.historical()
                                    else fcfg.get("illustration_cap", 40)))
    except Exception as exc:
        print(f"illustrations skipped after an internal error ({type(exc).__name__})")
    try:
        F.rescue_cards(flat, wiki, replaced)
    except Exception as exc:
        print(f"card rescue skipped after an internal error ({type(exc).__name__})")
    # Recheck any illustration or rescued card introduced after the first vision pass.
    try:
        if any(a.get("vision_score") is None for a in flat):
            extra = VISION.review_footage(
                flat, [beats_[si][bi] for si, bi in positions], regather, replaced,
                topic=topic.get("topic", "") if isinstance(topic, dict) else str(topic))
            for key in ("checked", "poor", "replaced", "still_poor"):
                vision_summary[key] = vision_summary.get(key, 0) + extra.get(key, 0)
    except Exception as exc:
        print(f"final visual semantic review skipped ({type(exc).__name__})")
    vision_rows = []
    for index, ((scene_index, beat_index), asset) in enumerate(zip(positions, flat)):
        score = asset.get("vision_score")
        vision_rows.append({
            "shot": index + 1, "scene": scene_index + 1, "beat": beat_index + 1,
            "narration_excerpt": str(scenes[scene_index].get("narration", ""))[:220],
            "asset_source": asset.get("source", "unknown"),
            "asset_id": asset.get("asset_id", ""),
            "vision_score": score,
            "status": "verified" if isinstance(score, int) and score >= VISION.PASS_SCORE
                      else "needs_review" if isinstance(score, int) else "not_checked",
        })
    script["_vision_review"] = {"summary": vision_summary, "shots": vision_rows,
                                "model_check_enabled": bool(os.environ.get("GEMINI_VISION_KEY")
                                                             or os.environ.get("GEMINI_API_KEY"))}
    if any(a.get("is_illustration") for a in flat):
        F.credits.add("Generated illustrations")
    card_share = sum(1 for a in flat if a.get("is_context_fallback")) / max(1, len(flat))
    max_cards = float(fcfg.get("max_card_share", 0.45))
    print(f"graphic cards: {card_share:.0%} of shots (limit {max_cards:.0%})")
    for line in F.provider_report():
        print(line)
    if card_share > max_cards:
        raise RuntimeError(f"publish held: {card_share:.0%} of shots have no real footage or illustration "
                           "(free image quota or archives exhausted). Retry later.")
    cursor = iter(flat)
    assets = [[next(cursor) for _ in plan] for plan in plans]
    state["assets"] = [_asset_to_json(a) for a in flat]
    state["rejected_assets"] = sorted(rejected_assets)
    _save_state(wd, state)
    all_assets = [a for sc in assets for a in sc]
    reuse = sum(a["reused"] for a in all_assets) / len(all_assets)
    script["_asset_manifest"] = manifest_rows(all_assets)
    REPORT.write(scenes, assets, wd)

    final = Path(wd) / "final.mp4"
    audio_ready = (final.is_file() and (wd / "audio_report.json").is_file()
                   and (wd / "voice_normalized.wav").is_file()
                   and (wd / "music_normalized.wav").is_file()
                   and E.render_profile_matches(wd, flat)
                   and not media_problems(final, expected_duration=total, min_bytes=20 << 20,
                                          expected_fps=30, deep=False))
    if audio_ready:
        starts, cursor = [], 0.0
        for duration in durs:
            starts.append(cursor)
            cursor += duration
    else:
        EX.plan(scenes, topic)
        MAPS.attach(scenes, wd)
        DIAG.attach(scenes, wd)
        EX.limit_heavy(scenes)
        PANELS.attach(scenes, wd)
        EVID.attach(scenes, assets, wd)
        ICONS.attach(scenes, wd)
        if (cfg().get("before_after") or {}).get("enabled", True):
            SPLIT.apply(scenes, assets, wd)
        marks = cfg().get("focus") or {}
        if marks.get("enabled", True) and int(marks.get("max_marks", 6)) > 0:
            FOCUS.plan(flat, [beats_[si][bi] for si, bi in positions],
                       VISION.Verifier(topic=topic.get("topic", "") if isinstance(topic, dict) else str(topic),
                                       max_calls=8, time_budget=300),
                       limit=int(marks.get("max_marks", 6)))
        starts = E.assemble(scenes, durs, plans, assets, voice_wav, wd, final,
                             hook_text=script.get("hook_text", ""), shot_decisions=queries,
                             category=(topic.get("category", "") if isinstance(topic, dict) else ""))
    try:
        title_for_3d = topic.get("topic", "") if isinstance(topic, dict) else str(topic)
        three_d_report = THREE_D.apply_intro(final, title_for_3d, wd)
        (wd / "three_d_report.json").write_text(
            json.dumps(three_d_report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("3D title:", three_d_report.get("status"), three_d_report.get("reason", ""), flush=True)
    except Exception as exc:
        print(f"optional 3D title skipped ({type(exc).__name__})", flush=True)
    problems = gate(final, total, reuse, script["_asset_manifest"],
                    music_path=Path(wd) / "music_normalized.wav",
                    voice_path=Path(wd) / "voice_normalized.wav", script=script,
                    word_timings=spoken_timings if spoken_timings is not None else V.word_times(wd, scenes))
    state["audio_review"] = E.audio_quality_review(final, total) if final.is_file() and not problems else {}
    _save_state(wd, state)
    return topic, script, scenes, durs, starts, final, total, problems



def _job_dir():
    path = Path(__file__).resolve().parent.parent / "memory" / "jobs"
    path.mkdir(parents=True, exist_ok=True)
    return path


DELIVERY_PROGRESS = {
    "upload_pending": 80,
    "long_uploaded": 90,
    "short_pending": 95,
    "short_failed": 95,
    "complete": 100,
}


def _write_job_state(payload):
    """Atomically persist delivery state and a machine-readable delivery-stage progress marker."""
    path = _job_dir() / f"{payload['job_id']}.json"
    state = str(payload.get("state", "unknown"))
    payload["updated_at"] = now().isoformat()
    if state in DELIVERY_PROGRESS:
        payload["progress"] = {
            "scope": "delivery",
            "stage": state,
            "percent": DELIVERY_PROGRESS[state],
            "updated_at": payload["updated_at"],
        }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _queued_jobs():
    """Return resumable delivery jobs in priority order, then oldest-created-first."""
    queued = []
    active_states = ("upload_pending", "long_uploaded", "short_pending", "short_failed")
    for path in sorted(_job_dir().glob("*.json")):
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        state = job.get("state")
        if (state in ("short_pending", "short_failed")
                and int(job.get("short_attempts", 0) or 0) >= SHORT_RETRY_LIMIT):
            _abandon_short(job, "retry limit reached")
            continue
        if state in active_states:
            try:
                priority = int(job.get("priority", 0) or 0)
            except (TypeError, ValueError):
                priority = 0
            queued.append((priority, str(job.get("created", "")), str(job.get("job_id", "")), job))
    queued.sort(key=lambda row: (-row[0], row[1], row[2]))
    return [row[3] for row in queued]


def _pending_job():
    queued = _queued_jobs()
    return queued[0] if queued else None


def _begin_short_attempt(job):
    job["short_attempts"] = int(job.get("short_attempts", 0) or 0) + 1
    job["short_status"] = "pending"
    job["state"] = "short_pending"
    job.pop("last_error", None)
    _write_job_state(job)


def _abandon_short(job, reason):
    record = job.setdefault("record", {})
    record["short_status"] = "abandoned"
    job["short_status"] = "abandoned"
    job["short_abandoned_reason"] = str(reason)[:240]
    job["state"] = "complete"
    job["completed"] = now().isoformat()
    _write_job_state(job)
    if record.get("video_id"):
        save_video(record)
    notify(f"Short abandoned after {job.get('short_attempts', 0)} attempts for job "
           f"{job.get('job_id', 'unknown')}; full video remains published. "
           f"Reason: {reason}")


def _record_short_failure(job, error):
    job["last_error"] = type(error).__name__
    if int(job.get("short_attempts", 0) or 0) >= SHORT_RETRY_LIMIT:
        _abandon_short(job, type(error).__name__)
        return True
    job["state"] = "short_failed"
    job["short_status"] = "retrying"
    if job.get("record") is not None:
        job["record"]["short_status"] = "retrying"
    _write_job_state(job)
    return False


def youtube_optional_ops_enabled(config=None):
    """Optional YouTube API operations are enabled only when quota mode is explicitly extended."""
    config = cfg() if config is None else config
    return str(config.get("youtube", {}).get("quota_mode", "minimal")).strip().lower() != "minimal"


def _short_tag(job_id):
    return f"yt-auto24-id-{job_id}-short1"


def _publish_short(record, final_path, wd, tags, title, seconds):
    scenes = record.get("scenes", [])
    starts = [float(scene["start"]) for scene in scenes]
    durs = [float(scene.get("duration", 0)) for scene in scenes]
    if not scenes or not all(scene.get("narration") for scene in scenes):
        raise RuntimeError("saved scene narration is missing; cannot safely resume the Short")
    out = Path(wd) / "short.mp4"
    start, duration, scene_index = SH.choose_moment(scenes, starts, durs, seconds)
    cues = []
    try:                                                   # spoken words inside the Short window, on its own clock
        for a, b, text in CAP.cue_list(scenes, durs, []):
            if b > start and a < start + duration:
                cues.append((max(0.0, a - start), min(duration, b - start), text))
    except Exception as e:
        print("Short captions skipped (non-fatal):", type(e).__name__)
    clean_path = Path(wd) / "short_clean.mp4"
    use_clean = SH.clean_clip(wd, start, duration, clean_path)
    print("Short source:", "clean footage (no burned-in text)" if use_clean else "final video",
          "- whole frame always kept, never cropped")
    SH.make_short(clean_path if use_clean else final_path, 0.0 if use_clean else start, duration, out, cues=cues,
                  clean=False, title_text=SH.short_headline(title),
                  hook_text=SH.short_hook_text(scenes[scene_index].get("narration", "")))
    problems = media_problems(out, expected_duration=duration, portrait=True,
                              expected_fps=30, deep=True)
    if problems:
        raise RuntimeError("Short quality check failed: " + "; ".join(problems))
    video_url = record["url"]
    short_title, description, short_tags = SH.short_metadata(
        title, scenes[scene_index].get("narration", ""), tags, video_url)
    tag = _short_tag(record["job_id"])
    existing = Y.find_upload_by_tag(tag)
    if existing:
        short_id = existing
    else:
        short_id = Y.upload(out, short_title, description, short_tags or ["documentary", "shorts"],
                            idempotency_tag=tag)
    if not existing and youtube_optional_ops_enabled():   # optional vertical cover when quota is extended
        try:
            from PIL import Image
            frame = Path(wd) / "short_frame.jpg"
            TH.grab_frame(final_path, start + min(2.0, duration / 3), frame)
            cover = Path(wd) / "short_cover.jpg"
            TH.short_cover(Image.open(frame),
                           SH.short_hook_text(scenes[scene_index].get("narration", ""))).save(
                cover, "JPEG", quality=92, optimize=True)
            Y.set_thumbnail(short_id, cover)
            print("short cover set")
        except Exception as e:
            print("Short cover not set (non-fatal):", type(e).__name__)
    record["short_scene"] = scenes[scene_index].get("title", "")
    record["short_id"] = short_id
    if youtube_optional_ops_enabled():
        try:
            Y.add_comment(short_id, f"Full documentary: {video_url}")
        except Exception as e:
            print("Short comment not posted (non-fatal):", type(e).__name__)
    save_video(record)
    return short_id


def _resume_pending_job(job):
    """Resume the publish/Short stages from Drive artifacts without rendering/uploading a duplicate."""
    wd = Path(tempfile.mkdtemp(prefix="doc_resume_"))
    try:
        record = job["record"]
        metadata = job["metadata"]
        video_tag = f"yt-auto24-id-{job['job_id']}-long"
        if not record.get("video_id"):
            existing = Y.find_upload_by_tag(video_tag)
            if existing:
                video_id = existing
            else:
                final_path = wd / "final.mp4"
                D.download(job["drive_video_id"], final_path)
                thumb_path = wd / "thumb.jpg"
                if job.get("thumb_ids"):
                    D.download(job["thumb_ids"][0], thumb_path)
                video_id = Y.upload(final_path, metadata["title"], metadata["description"],
                                    metadata["tags"], thumb=thumb_path if thumb_path.exists() else None,
                                    idempotency_tag=video_tag, category_id=metadata.get("category_id"))
            record["video_id"] = video_id
            record["url"] = f"https://youtu.be/{video_id}"
            record["created"] = job.get("created", now().isoformat())
            save_video(record)
            job["state"] = "long_uploaded"
            job["record"] = record
            _write_job_state(job)
            if youtube_optional_ops_enabled():
                Y.strip_internal_tags(video_id)

        if job.get("shorts_enabled") and not record.get("short_id"):
            _begin_short_attempt(job)
            try:
                final_path = wd / "final.mp4"
                D.download(job["drive_video_id"], final_path)
                _publish_short(record, final_path, wd, metadata.get("tags", []),
                               metadata["title"], float(job.get("short_seconds", 50)))
            except Exception as short_error:
                if _record_short_failure(job, short_error):
                    return
                raise
        job["state"] = "complete"
        job["record"] = record
        job["completed"] = now().isoformat()
        _write_job_state(job)
        notify(f"Resumed production job {job['job_id']}: {record.get('url', '')}")
    except Exception as e:
        job["last_error"] = type(e).__name__
        _write_job_state(job)
        raise
    finally:
        shutil.rmtree(wd, ignore_errors=True)

def main():
    media_tools = TC.detect_media_tools()
    print("Post-production tools:", json.dumps({"media": media_tools,
          "optional_editors": TC.software_inventory()}, ensure_ascii=False))
    if not media_tools.get("ready"):
        raise RuntimeError("FFmpeg/ffprobe or required audio filters are unavailable")
    print("code version:", (Path(__file__).resolve().parent.parent / "VERSION.txt").read_text().strip())
    c = cfg()
    force = os.environ.get("FORCE") == "1"
    render_only_mode = os.environ.get("YT_AUTO24_RENDER_ONLY", "").strip() == "1"
    pending = None if render_only_mode else _pending_job()
    if pending:
        print("Resuming saved production job:", pending["job_id"])
        _resume_pending_job(pending)
        return
    today = now().date()
    run_days = int(c.get("days", 0))
    day = (today - dt.date.fromisoformat(str(c["start_date"]))).days + 1
    if run_window_expired(today, c["start_date"], run_days) and not force:
        print(f"{run_days}-day run finished (day {day}). Nothing to do.")
        return
    made_today = sum(1 for v in load_videos() if v["created"][:10] == today.isoformat())
    if force:
        run_id = os.environ.get("GITHUB_RUN_ID") or str(int(now().timestamp()))
        job_id = f"{today:%Y%m%d}-force-{run_id}"
    else:
        job_id = f"{today:%Y%m%d}-slot-{made_today + 1}"
    os.environ["YT_AUTO24_JOB_ID"] = job_id
    os.environ["YT_AUTO24_SLOT"] = str(made_today + 1)
    if made_today >= c["videos_per_day"] and not force:
        print("daily quota already met")
        return
    # If an upload exists but its saved job manifest is missing, stop instead of
    # attaching that existing video ID to newly generated content.
    orphan_tag = f"yt-auto24-id-{job_id}-long"
    if (os.environ.get("YT_AUTO24_RENDER_ONLY", "").strip() != "1"
            and Y.find_upload_by_tag(orphan_tag)):
        raise RuntimeError("matching YouTube upload exists but its saved job state is missing; refusing a duplicate or mismatched record")

    root = Path(__file__).resolve().parent.parent
    checkpoint_root = Path(os.environ.get("CHECKPOINT_DIR", root / ".work" / "checkpoint")).resolve()
    fingerprint = _state_fingerprint(c, today, job_id)
    wd = checkpoint_root / f"{job_id}-{fingerprint[:10]}"
    checkpoint = _load_state(wd)
    wd.mkdir(parents=True, exist_ok=True)
    checkpoint["fingerprint"] = fingerprint
    checkpoint["run_date"] = today.isoformat()
    _save_state(wd, checkpoint)
    try:
        validation_feedback = []
        for attempt in range(1, 4):
            if attempt > 1:
                if _is_render_media_feedback(validation_feedback):
                    checkpoint = _load_state(wd)
                    plans = checkpoint.get("geometry", {}).get("plans", [])
                    bad_shots = sorted(_shots_for_media_feedback(validation_feedback, plans))
                    shots_text = f"; replacing shot(s) {bad_shots}" if bad_shots else ""
                    script_reused = isinstance(checkpoint.get("script"), dict)
                    voice_state = checkpoint.get("voice", {})
                    voice_reused = ((wd / "voice.wav").is_file()
                                    and bool(voice_state.get("durations"))
                                    and bool(voice_state.get("engine")))
                    llm_call = "NO" if script_reused else "YES (no script checkpoint)"
                    print(f"QUALITY GATE retry plan: media-only; script={'REUSED' if script_reused else 'MISSING'}, "
                          f"voice={'REUSED' if voice_reused else 'MISSING'}, LLM={llm_call}{shots_text}")
                else:
                    print("QUALITY GATE retry plan: script/story repair; script=REGENERATED, "
                          "voice=REUSED if narration is unchanged")
            topic, script, scenes, durs, starts, final, total, problems = build_once(
                wd, validation_feedback=validation_feedback)
            if not problems:
                break
            validation_feedback = list(problems)
            print(f"QUALITY GATE failed (attempt {attempt}):", problems)
            (Path(wd) / "final.mp4").unlink(missing_ok=True)
            _load_state(wd).pop("audio_review", None)
        else:
            raise RuntimeError(f"quality gate failed 3x: {problems}")

        # Export an editable, source-attributed timeline sidecar for review and future NLE handoff.
        timeline_plans = _load_state(wd).get("geometry", {}).get("plans", [])
        timeline_report = EDL.write_timeline(
            scenes, starts, durs, timeline_plans, script.get("_asset_manifest", []), wd, final)
        print("TIMELINE EDL:", json.dumps({
            "clips": timeline_report["clip_count"],
            "duration_seconds": timeline_report["duration_seconds"],
            "json": str(timeline_report["json"]),
            "csv": str(timeline_report["csv"]),
        }, ensure_ascii=False), flush=True)

        # A manual full-length render-review run must never touch YouTube or Drive.
        # It exits after the complete master and quality gate are ready.
        if os.environ.get("YT_AUTO24_RENDER_ONLY", "").strip() == "1":
            report = {
                "status": "rendered_not_published",
                "topic": topic.get("topic", "") if isinstance(topic, dict) else str(topic),
                "duration_seconds": round(float(total), 3),
                "video_path": str(final),
                "video_size_bytes": final.stat().st_size if final.is_file() else 0,
                "quality_gate": "passed",
                "forced_alignment_enabled": os.environ.get("YT_AUTO24_FORCED_ALIGNMENT") == "1",
                "subject_tracking_enabled": os.environ.get("YT_AUTO24_SUBJECT_TRACKING") == "1",
                "word_timing": V.word_timing_report(
                    wd, scenes, timings=V.word_times(wd, scenes)),
                "semantic_visual_review": script.get("_vision_review", {}),
                "timeline_edl": str(timeline_report["json"]),
                "timeline_edl_csv": str(timeline_report["csv"]),
                "three_d": json.loads((Path(wd) / "three_d_report.json").read_text(encoding="utf-8"))
                           if (Path(wd) / "three_d_report.json").is_file() else {"status": "not_run"},
                "published_to_youtube": False,
                "uploaded_to_drive": False,
            }
            (Path(wd) / "render_only_report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print("RENDER ONLY: full documentary passed the technical gate; no YouTube/Drive upload performed.")
            print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
            return

        # Rendering may take tens of minutes; replace any pre-render YouTube
        # transport so the idempotency lookup/upload starts on a live connection.
        Y.refresh_yt_client()
        plans = _load_state(wd)["geometry"]["plans"]
        meta = S.make_metadata(topic, [(stamp(st), s) for st, s in zip(starts, scenes)],
                               script.get("sources", []), F.credit_line(),
                               fact_check=script.get("_fact_check"), story_blueprint=script)
        packaging_issues = STORY.validate_packaging(script, meta)
        if packaging_issues:
            raise RuntimeError("publish held by story packaging checks: " + "; ".join(packaging_issues))
        shots = sorted(Path(wd).glob("shot*.mp4"))          # clean shots have no burned subtitles
        frame_paths = []
        # Thumbnails use real footage first, illustrations second, and never context cards.
        manifest = script.get("_asset_manifest", [])

        def _shot_kind(i):
            row = manifest[i] if i < len(manifest) else {}
            source = str(row.get("source", ""))
            if row.get("context_fallback") or source.startswith("Generated context"):
                return "card"
            return "illustration" if source.startswith("Generated") else "real"

        kinds = {i: _shot_kind(i) for i in range(len(shots))}
        pool = [i for i in kinds if kinds[i] == "real"] or [i for i in kinds if kinds[i] == "illustration"]
        if len(pool) > 6:
            pool = [pool[round(k * (len(pool) - 1) / 5)] for k in range(6)]
        picks = sorted(set(pool))
        frame_paths = []
        for n, idx in enumerate(picks):
            frame = Path(wd) / f"frame_{n}.jpg"
            TH.grab_frame(shots[idx], 0.8, frame)
            frame_paths.append(frame)
        shot_scenes = [scene for scene, plan in zip(scenes, plans) for _ in plan]
        frame_info = []
        for frame, index in zip(frame_paths, picks):
            frame_info.append({"path": frame, "scene": shot_scenes[index], "kind": kinds[index]})
        print(f"thumbnail frames: {len(frame_info)} usable ({sum(1 for k in kinds.values() if k == 'card')} cards skipped)")
        try:
            portraits, real_people = PT.find_portraits(topic, scenes)
        except Exception as exc:
            print("thumbnail portraits unavailable:", type(exc).__name__)
            portraits, real_people = [], True
        thumbnail_package = TH.generate_thumbnail_package(
            frame_info, scenes, {**topic, "topic": topic.get("topic", "")}, meta, wd,
            portraits=portraits, real_people=real_people)
        thumbs = thumbnail_package["exports"]
        thumb_report = thumbnail_package["report"]
        if thumb_report.get("credits"):
            block = ("\n\nTHUMBNAIL PHOTOS:\n" + "\n".join(thumb_report["credits"]))[:1200]
            meta["description"] = meta["description"][:4900 - len(block)] + block
        thumb_candidates = {item["id"]: item for item in thumb_report.get("candidates", [])}
        selected_thumbs = [thumb_candidates[i] for i in thumb_report.get("selected", [])
                           if i in thumb_candidates]
        for thumb in thumbs:
            thumb_issues = quality.validate_thumbnail(thumb)
            if thumb_issues:
                raise RuntimeError("thumbnail quality check failed: " + "; ".join(thumb_issues))

        manifest_path = Path(wd) / "asset_manifest.json"
        manifest_path.write_text(json.dumps(script.get("_asset_manifest", []), indent=2), encoding="utf-8")
        story_path = Path(wd) / "story_blueprint.json"
        story_artifact = {
            "schema_version": script.get("story_schema_version", 1),
            "title": meta["title"], "title_promise": script.get("title_promise", ""),
            "central_question": script.get("central_question", ""),
            "acts": script.get("acts", []), "open_loops": script.get("open_loops", []),
            "research_dossier": script.get("research_dossier", []),
            "fact_check": script.get("_fact_check", {}),
            "quality": script.get("story_quality", {}),
            "scenes": script.get("scenes", []),
        }
        story_path.write_text(json.dumps(story_artifact, indent=2), encoding="utf-8")
        drive_video = D.upload(final, f"{today}_{meta['title'][:40]}.mp4")
        manifest_drive_id = D.upload(manifest_path, f"{today}_asset_manifest.json")
        story_drive_id = D.upload(story_path, f"{today}_story_blueprint.json")
        timeline_edl_drive_id = D.upload(timeline_report["json"], f"{today}_timeline_edl.json")
        timeline_edl_csv_drive_id = D.upload(timeline_report["csv"], f"{today}_timeline_edl.csv")
        quality_report_path = Path(wd) / "quality_report.json"
        visual_review_path = Path(wd) / "visual_review.jpg"
        quality_report_drive_id = (D.upload(quality_report_path, f"{today}_quality_report.json")
                                   if quality_report_path.is_file() else None)
        visual_review_drive_id = (D.upload(visual_review_path, f"{today}_visual_review.jpg")
                                  if visual_review_path.is_file() else None)
        thumb_ids = [D.upload(t, f"{today}_{t.name}") for t in thumbs]

        rec = {"video_id": None, "url": "", "created": now().isoformat(),
               "job_id": job_id, "day": day, "topic": topic["topic"], "angle": topic["angle"], "category": topic["category"],
               "title": meta["title"], "title_b": meta["title_b"], "thumb_ids": thumb_ids,
               "thumbnail_options": [{"drive_id": drive_id, "score": item.get("score", {}),
                                      "concept": item.get("concept", "")}
                                     for drive_id, item in zip(thumb_ids, selected_thumbs)],
               "drive_video_id": drive_video, "asset_manifest_drive_id": manifest_drive_id,
               "story_blueprint_drive_id": story_drive_id,
               "timeline_edl_drive_id": timeline_edl_drive_id,
               "timeline_edl_csv_drive_id": timeline_edl_csv_drive_id,
               "quality_report_drive_id": quality_report_drive_id,
               "visual_review_drive_id": visual_review_drive_id,
               "story_quality": script.get("story_quality", {}),
               "central_question": script.get("central_question", ""),
               "title_promise": script.get("title_promise", ""),
               "asset_manifest": script.get("_asset_manifest", []),
               "fact_check": script.get("_fact_check", {}),
               "duration": round(total), "short_id": None,
               "scenes": [{"title": scene["title"], "start": round(st), "duration": round(dur, 3),
                           "narration": scene.get("narration", ""), "emotion": scene.get("emotion", "")}
                          for st, dur, scene in zip(starts, durs, scenes)],
               "fact_check_changes": script.get("changes", []), "swapped": False, "snapshots": {}}
        job = {"job_id": job_id, "state": "upload_pending", "created": rec["created"],
               "record": rec, "metadata": meta, "drive_video_id": drive_video,
               "thumb_ids": thumb_ids, "manifest_drive_id": manifest_drive_id,
               "shorts_enabled": bool(c["shorts"]["enabled"]),
               "short_seconds": c["shorts"]["seconds"]}
        _write_job_state(job)
        video_tag = f"yt-auto24-id-{job_id}-long"
        existing_video = Y.find_upload_by_tag(video_tag)
        if existing_video:
            vid = existing_video
        else:
            vid = Y.upload(final, meta["title"], meta["description"], meta["tags"],
                           thumb=thumbs[0], idempotency_tag=video_tag,
                           category_id=meta.get("category_id"))
            if youtube_optional_ops_enabled(c):
                try:                                           # caption tracks are deferred in minimal quota mode
                    srt = CAP.build_srt(scenes, durs, V.word_times(wd, scenes), Path(wd) / "captions_en.srt")
                    if srt:
                        english_ok = Y.upload_captions(vid, srt)
                        langs = list((c.get("captions") or {}).get("languages") or [])[:int((c.get("captions") or {}).get("max_tracks", 2))]
                        if english_ok and langs:
                            cues = CAP.cue_list(scenes, durs, V.word_times(wd, scenes))
                            tracks = CAP.translate_cues(cues, langs, lambda prompt: S.gemini(prompt, temperature=0.2, tries=2, total_timeout=120))
                            for code, texts in tracks.items():
                                path = CAP.write_srt(cues, texts, Path(wd) / f"captions_{code}.srt")
                                Y.upload_captions(vid, path, language=code, name=CAP.LANGUAGE_NAMES.get(code, code))
                            print(f"subtitle tracks: en + {', '.join(tracks) or 'none'}")
                except Exception as exc:
                    print(f"captions skipped ({type(exc).__name__})")
        rec["video_id"] = vid
        rec["url"] = f"https://youtu.be/{vid}"
        job["state"] = "long_uploaded"
        job["record"] = rec
        _write_job_state(job)
        save_video(rec)
        if youtube_optional_ops_enabled(c):
            Y.strip_internal_tags(vid)
        if youtube_optional_ops_enabled(c) and (c.get("playlists") or {}).get("enabled", True):
            label = str(topic.get("category") or "documentary").replace("_", " ").title()
            pl = Y.add_to_playlist(vid, f"{label} Documentaries",
                                   f"Evidence-based {label.lower()} documentaries from the channel.")
            print("playlist:", pl or "not updated")

        if youtube_optional_ops_enabled(c) and c.get("localization", {}).get("enabled"):
            try:
                intro = meta["description"].split("\n\nCHAPTERS")[0]
                tail = meta["description"][len(intro):]
                tr = S.translate_meta(meta["title"], intro, c["localization"]["languages"])
                Y.localize(vid, {k: {"title": v["title"][:100], "description": (v["description"] + tail)[:4900]}
                                 for k, v in tr.items()})
                rec["localized"] = sorted(tr)
                save_video(rec)
            except Exception as e:
                print("localization failed (non-fatal):", e)

        if c["shorts"]["enabled"]:
            try:
                _begin_short_attempt(job)
                _publish_short(rec, final, wd, meta["tags"], meta["title"], c["shorts"]["seconds"])
                job["short_status"] = "published"
                rec["short_status"] = "published"
                job["record"] = rec
                job["state"] = "complete"
                job["completed"] = now().isoformat()
                _write_job_state(job)
            except Exception as e:
                job["record"] = rec
                abandoned = _record_short_failure(job, e)
                message = "abandoned" if abandoned else "saved for a later retry"
                print(f"short failed; {message}:", type(e).__name__)
        else:
            job["state"] = "complete"
            job["record"] = rec
            job["completed"] = now().isoformat()
            _write_job_state(job)
        notify(f"Published day {day}: {meta['title']}\nhttps://youtu.be/{vid}")
    except Exception as e:
        notify(f"PIPELINE FAILED: {e}\n{traceback.format_exc()[-1200:]}")
        raise
    finally:
        # Keep checkpoints and validated render artifacts for a later run/resume.
        pass


if __name__ == "__main__":
    main()



