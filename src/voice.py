"""Narration with emotion.
Engine 1: Gemini TTS - style is steered by a plain-English direction ("Say in a hushed, suspenseful tone: ...").
Engine 2 (fallback, free, always works): edge-tts with rate/pitch/volume changed per scene emotion.
All scenes of one video use ONE engine so the voice never changes mid-video."""
import asyncio, base64, hashlib, json, os, re, shutil, subprocess, time, unicodedata, wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import requests
from .common import cfg, env

PAUSE = 0.35


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def _clean(t):
    return re.sub(r"[*_#`]", "", t).strip()


# ---------------- emotion -> edge-tts prosody ----------------
def _wobble(seed, span):
    """Small repeatable variation (-span..+span) so scene after scene does not sound identical."""
    if seed is None:
        return 0
    return (hash_int(f"wobble-{seed}") % (2 * span + 1)) - span


def hash_int(text):
    import hashlib
    return int(hashlib.sha1(str(text).encode("utf-8")).hexdigest()[:8], 16)


def prosody(emotion, base_rate, seed=None):
    """(rate, pitch, volume) for edge-tts from a free-text emotion like 'hushed, suspenseful'."""
    e = (emotion or "").lower()
    base = int(str(base_rate).replace("%", "").replace("+", "") or 0)
    rate, pitch, vol = base, 0, 0
    table = [(("whisper", "hush", "secret", "suspens", "myster", "eerie", "ominous"), (-10, -3, -8)),
             (("somber", "sad", "grief", "tragic", "mourn", "heavy", "solemn"), (-12, -5, -4)),
             (("awe", "wonder", "marvel", "reveal", "epic", "triumph"), (-4, +2, +2)),
             (("urgent", "tense", "panic", "danger", "frantic", "dread"), (+6, +1, +4)),
             (("excit", "thrill", "shock", "astonish"), (+4, +3, +4)),
             (("warm", "reflect", "gentle", "tender", "hope"), (-6, 0, -2))]
    for keys, (dr, dp, dv) in table:
        if any(k in e for k in keys):
            rate, pitch, vol = base + dr, dp, dv
            break
    rate += _wobble(seed, 2)
    pitch += _wobble(None if seed is None else f"p{seed}", 1)
    return f"{rate:+d}%", f"{pitch:+d}Hz", f"{vol:+d}%"


async def _edge_stream(text, voice, rate, pitch, vol, out, timings=True):
    """Save the audio and return the word timings [(start_s, end_s, text)] edge-tts reports."""
    import edge_tts
    if not timings:
        await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=vol).save(str(out))
        return []
    try:
        comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=vol, boundary="WordBoundary")
    except TypeError:                       # older edge-tts: word boundaries are the default
        comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=vol)
    if not hasattr(comm, "stream"):
        await comm.save(str(out))
        return []
    words = []
    with open(out, "wb") as fh:
        async for chunk in comm.stream():
            if chunk.get("type") == "audio":
                fh.write(chunk["data"])
            elif chunk.get("type") == "WordBoundary":
                start = float(chunk.get("offset", 0)) / 1e7
                words.append((start, start + float(chunk.get("duration", 0)) / 1e7, str(chunk.get("text", ""))))
    return words


EDGE_REQUEST_TIMEOUT = 30    # seconds; a hung connection counts as a failed attempt
EDGE_BUDGET_SECONDS = 1500   # if edge-tts is still not done after this, switch to the Gemini voice
EDGE_WORKERS = 3             # scenes spoken in parallel (about 3x faster when the connection is flaky)


def _edge(text, out, emotion):
    v = cfg()["video"]
    rate, pitch, vol = prosody(emotion, v["rate"], seed=str(text)[:40])
    voices = [v["voice"]] + [x for x in (v.get("voice_fallbacks") or []) if x != v["voice"]]
    words_file = Path(str(out) + ".words.json")
    words_file.unlink(missing_ok=True)
    for i in range(4):
        try:
            words = asyncio.run(asyncio.wait_for(
                _edge_stream(_clean(text), voices[min(len(voices) - 1, i * len(voices) // 4)],
                             rate, pitch, vol, str(out),
                             timings=i < 3),               # last try: plain save, no word timings
                EDGE_REQUEST_TIMEOUT))
            if Path(out).stat().st_size > 2000:
                try:
                    words_file.write_text(json.dumps(words))
                except OSError:
                    pass
                return
            print(f"edge-tts attempt {i + 1}/4 returned an empty audio file")
        except Exception as e:
            print(f"edge-tts attempt {i + 1}/4 failed ({type(e).__name__})")
        Path(out).unlink(missing_ok=True)
        if i < 3:
            time.sleep(min(2 ** i, 8))
    raise RuntimeError("edge-tts failed")


def _espeak(text, out, emotion=None):
    """Offline, free last-resort narration using espeak-ng."""
    cleaned = _clean(text)
    if not cleaned:
        raise RuntimeError("empty narration for espeak-ng")
    subprocess.run(
        ["espeak-ng", "-v", "en-us", "-s", "165", "-w", str(out), cleaned],
        check=True, capture_output=True, text=True, timeout=120,
    )
    if not Path(out).exists() or Path(out).stat().st_size <= 1000:
        raise RuntimeError("espeak-ng produced no usable audio")


# ---------------- Gemini TTS ----------------
def _find_audio(obj):
    """Longest base64 string stored under a 'data' key anywhere in the JSON response."""
    best = ""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "data" and isinstance(v, str) and len(v) > len(best):
                best = v
            else:
                sub = _find_audio(v)
                if len(sub) > len(best):
                    best = sub
    elif isinstance(obj, list):
        for v in obj:
            sub = _find_audio(v)
            if len(sub) > len(best):
                best = sub
    return best


def _write_audio(b64, out):
    raw = base64.b64decode(b64)
    if raw[:4] == b"RIFF":
        Path(out).write_bytes(raw)
        return
    with wave.open(str(out), "wb") as wf:        # raw 16-bit mono PCM at 24 kHz (Gemini TTS default)
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(raw)


def _gemini(text, out, emotion, keys):
    v = cfg()["video"]
    direction = emotion or "calm and cinematic"
    prompt = f"Say in a {direction} documentary narrator voice, with natural pauses and expressive emphasis:\n\n{_clean(text)}"
    for attempt, key in enumerate(keys):
        try:   # 1) Interactions API (current docs)
            r = requests.post("https://generativelanguage.googleapis.com/v1beta/interactions",
                              headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                              json={"model": v["gemini_tts_model"], "input": prompt, "stream": False,
                                    "response_format": {"type": "audio"},
                                    "generation_config": {"speech_config": [{"voice": v["gemini_voice"]}]}},
                              timeout=180)
            if r.status_code == 200 and _find_audio(r.json()):
                _write_audio(_find_audio(r.json()), out)
                return True
            print("Gemini TTS interactions:", _tts_status(r.status_code))
            if r.status_code in (401, 403, 429):
                # Authentication, permission, and quota failures do not improve by
                # retrying another endpoint or key. The caller will use another engine.
                return False
        except Exception as e:
            print("gemini tts (interactions) error:", repr(e)[:140])
        try:   # 2) classic generateContent TTS
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{v['gemini_tts_fallback_model']}:generateContent"
            r = requests.post(url, params={"key": key}, timeout=180, json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": v["gemini_voice"]}}}}})
            if r.status_code == 200 and _find_audio(r.json()):
                _write_audio(_find_audio(r.json()), out)
                return True
            print("Gemini TTS generateContent:", _tts_status(r.status_code))
            if r.status_code in (400, 401, 403, 404, 429):
                # The same configured request/model will fail with another key too.
                return False
        except Exception as e:
            print("gemini tts (generateContent) error:", repr(e)[:140])
        if attempt + 1 < len(keys):
            time.sleep(6 * (attempt + 1))
    return False


def _tts_status(status):
    kinds = {
        400: "request format or audio generation failure",
        401: "API key authentication",
        403: "project permission or free-tier access",
        404: "model or endpoint configuration",
        429: "quota or rate limit",
    }
    return f"HTTP {status} ({kinds.get(status, 'temporary service failure' if status >= 500 else 'HTTP error')})"


def _sentences(text):
    """Split narration into sentences; fragments under three words stay with the previous one."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p.strip()]
    out = []
    for p in parts:
        if out and len(p.split()) < 3:
            out[-1] += " " + p
        else:
            out.append(p)
    return out


def _gap_after(sentence, is_last, hook):
    """Seconds of breathing room after a sentence: more for questions and short punchy lines."""
    if is_last:
        return 0.0
    words = len(sentence.split())
    gap = 0.45 if sentence.rstrip().endswith("?") else 0.4 if words <= 5 else 0.18
    return gap * (0.5 if hook else 1.0)


def _edge_scene(text, out, emotion, hook=False):
    """Speak a scene sentence by sentence with natural pauses and slight delivery variation.

    Falls back to one piece of audio per scene if anything goes wrong, so a build never fails here.
    """
    sentences = _sentences(_clean(text))
    if len(sentences) < 2 or not cfg()["video"].get("sentence_pauses", True):
        return _edge(text, out, emotion)
    out = Path(out)
    try:
        wavs, words, offset = [], [], 0.0
        for k, sentence in enumerate(sentences):
            part = Path(f"{out}.s{k}")
            _edge(sentence, part, emotion)
            wav = Path(f"{out}.s{k}.wav")
            gap = _gap_after(sentence, k == len(sentences) - 1, hook)
            subprocess.run(["ffmpeg", "-y", "-i", str(part), "-ar", "44100", "-ac", "2",
                            "-af", f"apad=pad_dur={gap:.3f}", str(wav)], check=True, capture_output=True)
            try:
                rows = json.loads(Path(str(part) + ".words.json").read_text())
            except (OSError, ValueError):
                rows = []
            words += [(a + offset, b + offset, t) for a, b, t in rows]
            offset += probe(wav)
            wavs.append(wav)
        lst = Path(f"{out}.parts.txt")
        lst.write_text("".join(f"file '{w.name}'\n" for w in wavs))
        subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
                        "-f", "wav", str(out)], check=True, capture_output=True)
        spoken_words = sum(len(x.split()) for x in sentences)
        words_file = Path(str(out) + ".words.json")
        words_file.unlink(missing_ok=True)
        if len(words) >= 0.8 * spoken_words:
            words_file.write_text(json.dumps(words))
        for w in wavs:
            w.unlink(missing_ok=True)
        return None
    except Exception as exc:
        print(f"sentence pauses skipped for one scene ({type(exc).__name__})")
        Path(out).unlink(missing_ok=True)
        return _edge(text, out, emotion)


def _to_wav(src, wav):
    subprocess.run(["ffmpeg", "-y", "-i", str(src), "-ar", "44100", "-ac", "2",
                    "-af", f"apad=pad_dur={PAUSE}", str(wav)], check=True, capture_output=True)


def _join(wd, wavs):
    lst = wd / "voices.txt"
    lst.write_text("".join(f"file '{w.name}'\n" for w in wavs))
    out = wd / "voice.wav"
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out)],
                   check=True, capture_output=True)
    return out


# Largest tempo changes that still sound natural.
MIN_TEMPO, MAX_TEMPO = 0.88, 1.20
HOOK_MAX_TEMPO = 1.25  # a punchier hook may be sped up a little more than other scenes


def _rescale_words(wd, index, factor):
    """After a tempo change, stretch one scene's saved word timings by ``factor``."""
    f = Path(wd) / f"v{index:02d}.src.words.json"
    try:
        rows = json.loads(f.read_text())
        f.write_text(json.dumps([[a * factor, b * factor, t] for a, b, t in rows]))
    except (OSError, ValueError):
        f.unlink(missing_ok=True)


def _norm(word):
    """Normalize spoken tokens across Latin and non-Latin scripts without dropping letters."""
    value = unicodedata.normalize("NFKC", str(word)).casefold()
    return "".join(ch for ch in value if ch.isalnum())


_WHISPER_MODEL = None
_WHISPERX_ALIGNERS = {}


def _forced_align_boundaries(audio_path, narration, cache_path=None):
    """Optional true transcript-to-audio forced alignment using WhisperX's language aligner.

    This aligns the supplied script; it does not replace fact-checking or ASR.
    Model downloads and CPU cost are opt-in because they are large on free runners.
    """
    if os.environ.get("YT_AUTO24_FORCED_ALIGNMENT", "").strip() != "1":
        return None
    if not Path(audio_path).is_file() or not str(narration).strip():
        return None
    cache = Path(cache_path) if cache_path else None
    if cache and cache.is_file():
        try:
            rows = json.loads(cache.read_text(encoding="utf-8"))
            if isinstance(rows, list) and rows:
                return rows
        except (OSError, ValueError, TypeError):
            pass
    try:
        import whisperx
        language = (os.environ.get("YT_AUTO24_FORCED_ALIGNMENT_LANGUAGE")
                    or os.environ.get("YT_AUTO24_WHISPER_LANGUAGE") or "en").strip()
        device = "cpu"
        if language not in _WHISPERX_ALIGNERS:
            _WHISPERX_ALIGNERS[language] = whisperx.load_align_model(
                language_code=language, device=device)
        align_model, metadata = _WHISPERX_ALIGNERS[language]
        audio = whisperx.load_audio(str(audio_path))
        duration = len(audio) / 16000.0
        segments = [{"start": 0.0, "end": duration, "text": _clean(narration)}]
        aligned = whisperx.align(segments, align_model, metadata, audio, device,
                                 return_char_alignments=False)
        rows = []
        for segment in aligned.get("segments", []):
            for word in segment.get("words", []):
                start, end = word.get("start"), word.get("end")
                token = str(word.get("word") or "").strip()
                if token and start is not None and end is not None:
                    start, end = float(start), float(end)
                    if start >= 0 and end > start:
                        rows.append((start, end, token))
        if rows and cache:
            cache.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return rows or None
    except ImportError:
        print("optional forced aligner unavailable: install requirements-forced-alignment.txt")
    except Exception as exc:
        print(f"optional forced alignment skipped ({type(exc).__name__})")
    return None


def _whisper_boundaries(audio_path):
    """Optional CPU-only faster-whisper word timestamps; disabled unless explicitly opted in."""
    global _WHISPER_MODEL
    if os.environ.get("YT_AUTO24_WHISPER_ALIGNMENT", "").strip() != "1":
        return None
    if not Path(audio_path).is_file():
        return None
    try:
        from faster_whisper import WhisperModel
        if _WHISPER_MODEL is None:
            model_name = os.environ.get("YT_AUTO24_WHISPER_MODEL", "tiny").strip() or "tiny"
            _WHISPER_MODEL = WhisperModel(model_name, device="cpu", compute_type="int8",
                                           cpu_threads=2, num_workers=1)
        language = os.environ.get("YT_AUTO24_WHISPER_LANGUAGE", "").strip() or None
        segments, _info = _WHISPER_MODEL.transcribe(
            str(audio_path), language=language, beam_size=1,
            word_timestamps=True, vad_filter=False,
        )
        rows = []
        for segment in segments:
            for word in getattr(segment, "words", None) or []:
                start, end = float(word.start), float(word.end)
                token = str(word.word or "").strip()
                if token and start >= 0 and end > start:
                    rows.append((start, end, token))
        return rows or None
    except ImportError:
        print("optional word aligner unavailable: install requirements-alignment.txt")
    except Exception as exc:
        print(f"optional word alignment skipped ({type(exc).__name__})")
    return None


def _match_word_boundaries(words, spoken):
    """Match engine/ASR word events to script tokens; return None below 80% confidence."""
    if not isinstance(spoken, list) or not spoken:
        return None
    times, j = [], 0
    for word in words:
        key = _norm(word)
        if not key:
            times.append(None)
            continue
        hit = None
        for k in range(j, min(j + 4, len(spoken))):
            row = spoken[k]
            if not isinstance(row, (list, tuple)) or len(row) < 3:
                continue
            try:
                start, end = float(row[0]), float(row[1])
            except (TypeError, ValueError, OverflowError):
                continue
            if start < 0 or end <= start:
                continue
            if _norm(row[2]) == key:
                hit = k
                break
        if hit is None:
            times.append(None)
            continue
        times.append((float(spoken[hit][0]), float(spoken[hit][1])))
        j = hit + 1
    known = sum(value is not None for value in times)
    if known < 0.8 * max(1, len(words)):
        return None
    for index, value in enumerate(times):
        if value is None:
            previous = next((times[k] for k in range(index - 1, -1, -1) if times[k]),
                            (0.0, 0.0))
            following = next((times[k] for k in range(index + 1, len(times)) if times[k]),
                             previous)
            midpoint = (previous[1] + following[0]) / 2
            times[index] = (midpoint, midpoint)
    return times


def word_times(wd, scenes):
    """Per scene: [(start, end)] for script words, or None when no timing source is usable.

    Edge TTS word-boundary events are preferred. If they are absent or cannot be matched,
    an explicitly enabled optional faster-whisper CPU pass can provide ASR word timestamps.
    """
    out = []
    for i, scene in enumerate(scenes):
        words = scene["narration"].split()
        path = Path(wd) / f"v{i:02d}.src.words.json"
        try:
            spoken = json.loads(path.read_text())
        except (OSError, ValueError):
            spoken = None
        audio_path = Path(wd) / f"v{i:02d}.wav"
        forced_path = Path(wd) / f"v{i:02d}.forced.words.json"
        times = _match_word_boundaries(words, spoken)
        if times is None:
            forced = _forced_align_boundaries(audio_path, scene.get("narration", ""), forced_path)
            times = _match_word_boundaries(words, forced)
        if times is None:
            fallback = _whisper_boundaries(audio_path)
            times = _match_word_boundaries(words, fallback)
        out.append(times)
    return out



def word_timing_report(wd, scenes, timings=None):
    """Return honest per-scene measured word-timing coverage; zero-width fills are not counted."""
    wd = Path(wd)
    timings = word_times(wd, scenes) if timings is None else timings
    rows, total_words, measured_words = [], 0, 0
    for index, scene in enumerate(scenes):
        words = str(scene.get("narration", "")).split()
        values = timings[index] if isinstance(timings, list) and index < len(timings) else None
        valid = []
        for item in values or []:
            try:
                start, end = float(item[0]), float(item[1])
                valid.append(start >= 0 and end > start)
            except (TypeError, ValueError, IndexError, OverflowError):
                valid.append(False)
        count = min(len(words), len(valid))
        measured = sum(valid[:count])
        source = "estimated_scene_spread"
        if measured:
            source = "asr_word_timestamps"
            forced_path = wd / f"v{index:02d}.forced.words.json"
            path = wd / f"v{index:02d}.src.words.json"
            try:
                forced = json.loads(forced_path.read_text(encoding="utf-8"))
                if _match_word_boundaries(words, forced) is not None:
                    source = "whisperx_forced_alignment"
            except (OSError, ValueError, TypeError):
                pass
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if _match_word_boundaries(words, raw) is not None:
                    source = "tts_word_boundary"
            except (OSError, ValueError, TypeError):
                pass
        rows.append({"scene": index + 1, "word_count": len(words),
                     "measured_word_count": measured,
                     "coverage": round(measured / max(1, len(words)), 4),
                     "source": source})
        total_words += len(words)
        measured_words += measured
    coverage = measured_words / max(1, total_words)
    return {"method": "tts_boundaries_or_optional_whisperx_forced_alignment_or_asr_with_estimated_fallback",
            "word_count": total_words, "measured_word_count": measured_words,
            "coverage": round(coverage, 4), "coverage_percent": round(coverage * 100, 1),
            "status": "measured" if coverage >= 0.95 else "partial" if measured_words else "estimated",
            "warning": "" if coverage >= 0.95 else
                       "Some caption timing is estimated; review subtitle sync before publication.",
            "scenes": rows}



def fit_timing(wd, durations):
    """Nudge the speed (not the pitch) of scenes that narrowly miss the timing gate.

    Uses the same per-scene windows as story.validate_timing. Scenes that would need
    a larger change are left alone, so the gate still rejects them.
    Returns (durations, changed).
    """
    wd = Path(wd)
    t = cfg().get("story", {})
    durs = [float(value) for value in durations]
    count, changed = len(durs), False
    wavs = [wd / f"v{i:02d}.wav" for i in range(count)]
    if not all(w.is_file() for w in wavs):
        return durs, False
    for i, dur in enumerate(durs):
        if i == 0:
            low, high = 0.0, float(t.get("hook_max_seconds", 5))
        elif i == count - 1:
            low, high = float(t.get("min_outro_seconds", 5)), float(t.get("max_outro_seconds", 20))
        else:
            low = float(t.get("scene_17_min_seconds", 10) if i == 16
                        else t.get("min_progression_seconds", 20))
            high = float(t.get("max_progression_seconds", 45))
        if dur <= 0 or low <= dur <= high:
            continue
        margin = min(0.5, high * 0.04)
        target = high - margin if dur > high else low + margin
        tempo = min(max(dur / target, MIN_TEMPO), HOOK_MAX_TEMPO if i == 0 else MAX_TEMPO)
        if not low <= dur / tempo <= high - 0.05:
            print(f"voice fit: scene {i + 1} is {dur:.2f}s, too far from {low:.0f}-{high:.0f}s to adjust")
            continue
        fitted = wd / f"v{i:02d}.fit.wav"
        subprocess.run(["ffmpeg", "-y", "-i", str(wavs[i]), "-af", f"atempo={tempo:.4f}",
                        "-ar", "44100", "-ac", "2", str(fitted)], check=True, capture_output=True)
        fitted.replace(wavs[i])
        _rescale_words(wd, i, 1.0 / tempo)
        durs[i] = probe(wavs[i])
        changed = True
        print(f"voice fit: scene {i + 1} {dur:.2f}s -> {durs[i]:.2f}s (speed x{tempo:.2f})")
    if changed:
        _join(wd, wavs)
    return durs, changed


def build_voice(scenes, wd):
    """Returns (voice.wav, [scene durations incl. pause], engine name)."""
    wd = Path(wd)
    keys = [k.strip() for k in (
        [env("GEMINI_API_KEY", False)] + [env(f"GEMINI_API_KEY_{n}", False) for n in range(2, 8)]
    ) if k and k.strip()]
    # Fail before publication if free natural-voice providers are unavailable.
    prefer_gemini = bool(cfg()["video"].get("gemini_tts") and keys)
    # Gemini is the backup when edge-tts is unreachable; edge then gets one more go and
    # only redoes the scenes that are still missing (finished scenes are kept per engine).
    engines = ((["gemini"] if prefer_gemini else []) + ["edge"]
               + (["gemini"] if keys and not prefer_gemini else [])
               + (["edge"] if keys and not prefer_gemini else []))

    def mark(i, engine):
        return wd / f"v{i:02d}.{engine}.done"

    def stamp(engine, text):
        return f"{engine}:{hashlib.sha1(str(text).encode()).hexdigest()[:12]}"

    def files(engine, i):
        return (wd / f"v{i:02d}.{engine}.src", wd / f"v{i:02d}.{engine}.wav")

    def make_scene(engine, i, s, started):
        src, wav = files(engine, i)
        if wav.is_file() and mark(i, engine).is_file() and mark(i, engine).read_text() == stamp(engine, s["narration"]):
            return                                           # finished by this engine earlier
        mark(i, engine).unlink(missing_ok=True)
        if engine == "gemini":
            if not _gemini(s["narration"], src, s.get("emotion"), keys):
                raise RuntimeError("gemini tts failed")
        else:
            if time.time() - started > EDGE_BUDGET_SECONDS:
                raise RuntimeError(f"edge-tts too slow (over {EDGE_BUDGET_SECONDS}s)")
            _edge_scene(s["narration"], src, s.get("emotion"), hook=(i == 0))
        _to_wav(src, wav)
        mark(i, engine).write_text(stamp(engine, s["narration"]))
        print(f"voice {engine}: scene {i + 1}/{len(scenes)} done ({time.time() - started:.0f}s)", flush=True)

    def adopt(engine):
        """One engine finished every scene: make its files the ones the rest of the pipeline reads."""
        for i in range(len(scenes)):
            src, wav = files(engine, i)
            shutil.copyfile(wav, wd / f"v{i:02d}.wav")
            shutil.copyfile(src, wd / f"v{i:02d}.src") if src.is_file() else None
            words, target = Path(str(src) + ".words.json"), wd / f"v{i:02d}.src.words.json"
            if words.is_file():
                shutil.copyfile(words, target)
            else:
                target.unlink(missing_ok=True)

    for engine in engines:
        try:
            started = time.time()
            if engine == "edge":
                with ThreadPoolExecutor(max_workers=EDGE_WORKERS) as pool:
                    for future in [pool.submit(make_scene, engine, i, s, started) for i, s in enumerate(scenes)]:
                        future.result()
            else:
                for i, s in enumerate(scenes):
                    make_scene(engine, i, s, started)
            adopt(engine)
            wavs = [wd / f"v{i:02d}.wav" for i in range(len(scenes))]
            durs = [probe(w) for w in wavs]
            out = _join(wd, wavs)
            print(f"voice engine: {engine}")
            return out, durs, engine
        except Exception as e:
            print(f"voice engine '{engine}' failed ({e}); trying next")
    raise RuntimeError("no voice engine worked")
