"""English subtitle (SRT) file built from the narration and its measured word timings."""
import json
import re
from pathlib import Path

MAX_CHARS, MAX_SECONDS = 84, 6.0     # two lines of ~42 characters


def _stamp(t):
    t = max(0.0, t)
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def _cues(words, times, offset, duration):
    """Group words into cues; ``times`` is [(start, end)] per word or None (even spread)."""
    n = len(words)
    if not times or len(times) != n:
        step = duration / max(1, n)
        times = [(i * step, (i + 1) * step) for i in range(n)]
    cues, cur, start = [], [], None
    for w, (a, b) in zip(words, times):
        if start is None:
            start = a
        cur.append(w)
        text = " ".join(cur)
        if len(text) >= MAX_CHARS or b - start >= MAX_SECONDS or re.search(r"[.?!]$", w):
            cues.append((offset + start, offset + b, text))
            cur, start = [], None
    if cur:
        cues.append((offset + start, offset + times[-1][1], " ".join(cur)))
    return cues


def _wrap(text):
    if len(text) <= 42:
        return text
    mid = len(text) // 2
    cut = min((i for i, ch in enumerate(text) if ch == " "), key=lambda i: abs(i - mid), default=None)
    return text if cut is None else text[:cut] + "\n" + text[cut + 1:]


def cue_list(scenes, durs, word_times):
    rows, offset = [], 0.0
    for i, scene in enumerate(scenes):
        words = re.sub(r"[*_#`]", "", scene.get("narration", "")).split()
        times = word_times[i] if i < len(word_times) else None
        rows += _cues(words, times, offset, float(durs[i]))
        offset += float(durs[i])
    return rows


LANGUAGE_NAMES = {"bn": "Bangla", "hi": "Hindi", "es": "Spanish", "ar": "Arabic", "pt": "Portuguese", "fr": "French",
                  "de": "German", "id": "Indonesian", "ru": "Russian", "ja": "Japanese", "tr": "Turkish", "ur": "Urdu"}


def translate_cues(cues, languages, ask, chunk=70):
    """{language: [translated text per cue]} - a language is dropped unless every cue came back."""
    result = {}
    texts = [c[2] for c in cues]
    for code in languages:
        name = LANGUAGE_NAMES.get(code, code)
        out = []
        for start in range(0, len(texts), chunk):
            part = texts[start:start + chunk]
            prompt = (f"Translate these {len(part)} English subtitle lines into natural, easy {name} for a documentary. "
                      "Keep each line short, keep names, numbers and dates exactly, add no facts. "
                      f"Return ONLY JSON: {{\"lines\": [exactly {len(part)} strings in the same order]}}\n"
                      + json.dumps(part, ensure_ascii=False))
            try:
                lines = ask(prompt).get("lines")
            except Exception:
                lines = None
            if not isinstance(lines, list) or len(lines) != len(part) or not all(isinstance(x, str) and x.strip() for x in lines):
                out = None
                break
            out += [x.strip() for x in lines]
        if out and len(out) == len(texts):
            result[code] = out
    return result


def write_srt(cues, texts, path):
    out = []
    for n, ((a, b, _), text) in enumerate(zip(cues, texts), 1):
        b = max(b, a + 0.4)
        out.append(f"{n}\n{_stamp(a)} --> {_stamp(b)}\n{_wrap(text)}\n")
    Path(path).write_text("\n".join(out), encoding="utf-8")
    return Path(path)


def build_srt(scenes, durs, word_times, path):
    """Write the SRT file and return its path (None if there is nothing to write)."""
    rows, offset = [], 0.0
    for i, scene in enumerate(scenes):
        words = re.sub(r"[*_#`]", "", scene.get("narration", "")).split()
        times = word_times[i] if i < len(word_times) else None
        rows += _cues(words, times, offset, float(durs[i]))
        offset += float(durs[i])
    if not rows:
        return None
    out = []
    for n, (a, b, text) in enumerate(rows, 1):
        b = max(b, a + 0.4)
        out.append(f"{n}\n{_stamp(a)} --> {_stamp(b)}\n{_wrap(text)}\n")
    Path(path).write_text("\n".join(out), encoding="utf-8")
    return Path(path)
