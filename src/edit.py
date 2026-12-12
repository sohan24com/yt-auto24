import json, re, shutil, subprocess
from pathlib import Path
from PIL import Image
from . import director
from . import audio_director
from .common import cfg

FPS = 30
GRADE = "eq=contrast=1.1:saturation=1.1:brightness=-0.03:gamma_r=1.04:gamma_b=0.96,vignette=PI/5"   # warm highlights / cool shadows, cheap to render
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-r", str(FPS), "-an"]


def run(cmd, cwd=None):
    # Low CPU priority: on the 2-core hosted runner a long ffmpeg render at full priority starved the runner agent
    # (GitHub then reported "runner received a shutdown signal", exit 143). Niced, the agent keeps answering.
    if cmd and cmd[0] == "ffmpeg" and shutil.which("nice"):
        cmd = ["nice", "-n", "15"] + list(cmd)
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if r.returncode:
        raise RuntimeError("ffmpeg failed:\n" + r.stderr[-1500:])


CATEGORY_STYLE = {
    # fade colour, fade-in / fade-out seconds at scene boundaries, film grain strength (0 = none)
    "history": {"color": "black", "fade_in": 0.5, "fade_out": 0.35, "grain": 7},
    "mystery": {"color": "black", "fade_in": 0.55, "fade_out": 0.4, "grain": 8},
    "science": {"color": "black", "fade_in": 0.25, "fade_out": 0.2, "grain": 0},
    "technology": {"color": "black", "fade_in": 0.25, "fade_out": 0.2, "grain": 0},
    "space": {"color": "black", "fade_in": 0.4, "fade_out": 0.3, "grain": 3},
    "nature": {"color": "black", "fade_in": 0.35, "fade_out": 0.3, "grain": 0},
    "natural": {"color": "black", "fade_in": 0.35, "fade_out": 0.3, "grain": 3},
    "geography": {"color": "black", "fade_in": 0.3, "fade_out": 0.25, "grain": 0},
    "biography": {"color": "black", "fade_in": 0.45, "fade_out": 0.35, "grain": 5},
    "business": {"color": "black", "fade_in": 0.3, "fade_out": 0.25, "grain": 2},
}
CATEGORY_MOVES = {            # camera rhythm per topic type when the shot plan names no movement
    "history": ["push_in", "hold", "drift_left", "push_in"],
    "mystery": ["pull_out", "push_in", "hold", "push_in"],
    "science": ["drift_right", "push_in", "drift_left", "hold"],
    "technology": ["drift_right", "push_in", "drift_left", "hold"],
    "space": ["push_in", "pull_out", "push_in", "hold"],
    "nature": ["drift_left", "drift_right", "push_in", "pull_out"],
    "natural": ["push_in", "drift_left", "pull_out", "push_in"],
    "geography": ["drift_right", "drift_left", "push_in", "hold"],
    "biography": ["push_in", "hold", "push_in", "pull_out"],
    "business": ["push_in", "drift_right", "hold", "push_in"],
}


def moves_for(category):
    c = str(category or "").lower()
    for key, moves in CATEGORY_MOVES.items():
        if key in c:
            return moves
    return ["push_in", "drift_left", "hold", "drift_right"]


DEFAULT_STYLE = {"color": "black", "fade_in": 0.35, "fade_out": 0.25, "grain": 3}


def style_for(category):
    c = str(category or "").lower()
    for key, style in CATEGORY_STYLE.items():
        if key in c:
            return style
    return DEFAULT_STYLE


def _post_fx(vf, d, fade_in=0.0, fade_out=0.0, grain=0, color="black"):
    """Optional film grain and dip-through-colour at scene boundaries (timing never changes)."""
    if grain:
        vf += f",noise=alls={int(grain)}:allf=t"
    if fade_in > 0:
        vf += f",fade=t=in:st=0:d={min(fade_in, d / 3):.2f}:color={color}"
    if fade_out > 0 and d > 1.0:
        fo = min(fade_out, d / 3)
        vf += f",fade=t=out:st={max(0.0, d - fo):.2f}:d={fo:.2f}:color={color}"
    return vf


def grade_for(emotion):
    """Restrained scene-aware grade variation with no added runtime dependencies."""
    e = (emotion or "").lower()
    if any(k in e for k in ("suspense", "mystery", "ominous", "eerie", "tense", "dread")):
        return "eq=contrast=1.14:saturation=0.88:brightness=-0.045:gamma_r=0.98:gamma_b=1.06,vignette=PI/5"
    if any(k in e for k in ("warm", "reflect", "tender", "hope", "emotional")):
        return "eq=contrast=1.08:saturation=1.12:brightness=0.015:gamma_r=1.08:gamma_b=0.94,vignette=PI/5"
    if any(k in e for k in ("awe", "wonder", "discovery", "triumph", "marvel")):
        return "eq=contrast=1.12:saturation=1.16:brightness=0.005:gamma_r=1.04:gamma_b=0.98,vignette=PI/5"
    return GRADE


def _shot_is_complete(path, duration):
    path = Path(path)
    if not path.is_file() or path.stat().st_size < 50_000:
        return False
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                 "-of", "default=nw=1:nk=1", str(path)],
                                capture_output=True, text=True, timeout=20)
        return result.returncode == 0 and abs(float(result.stdout.strip()) - float(duration)) < 0.35
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False


def plan_shots(d, fast=0.0, scene=None, scene_index=0, scene_count=10):
    """Plan reproducible shot rhythm from narration density, emotional direction and story position."""
    scene = scene or {}
    planned = director.plan_shots(d, scene, scene_index=scene_index,
                                  scene_count=scene_count,
                               cold_open_seconds=fast)
    return planned


def render_shot(asset, d, out, n, punch=False, emotion="", movement="push_in", camera_movement=None, post=None):
    p = str(asset["path"])
    focus = asset.get("focus") if isinstance(asset.get("focus"), dict) and asset.get("kind") != "video" else None
    if camera_movement:
        requested = str(camera_movement).lower().replace("-", "_").replace(" ", "_")
        movement = {"pan_left": "drift_left", "pan_right": "drift_right",
                    "pan_up": "drift_up", "pan_down": "drift_down",
                    "slow_push_in": "push_in", "slow_pull_out": "pull_out",
                    "static": "hold"}.get(requested, requested)
    if movement not in director.MOVEMENTS:
        movement = "hold"
    grade = grade_for(emotion)
    if asset["kind"] == "video":
        # Preserve real camera movement in footage; do not add a synthetic zoom to every clip.
        vf = (f"scale=2400:1350:force_original_aspect_ratio=increase,crop=2400:1350,"
              f"scale=1920:1080,fps={FPS},{grade}")
        vf = _post_fx(vf, d, **(post or {}))
        run(["ffmpeg", "-y", "-stream_loop", "-1", "-i", p, "-t", f"{d}", "-vf", vf, *X264, str(out)])
    else:
        try:
            with Image.open(p) as probe:
                probe.load()
        except Exception:
            # A damaged picture must not stop the whole render: use a text-free backdrop for this shot.
            fallback = Path(str(out) + ".fallback.png")
            backdrop = Image.new("RGB", (1920, 1080))
            for y in range(1080):
                shade = int(18 + 30 * y / 1080)
                backdrop.paste((shade, shade + 6, shade + 18), (0, y, 1920, y + 1))
            backdrop.save(fallback)
            print(f"damaged image replaced by a backdrop: {Path(p).name}", flush=True)
            p = str(fallback)
        frames = int(d * FPS) + 2
        if punch:
            movement = "push_in"
        if focus:
            movement = "zoom_focus" if focus.get("style") == "zoom" else "hold"
        zoom = 1.08 if movement in ("pull_out", "drift_left", "drift_right", "drift_up", "drift_down") else 1.0
        fx, fy = 0.5, 0.5
        if movement == "zoom_focus":
            from . import focus as FOCUS
            fx, fy, zmax = FOCUS.zoom_target(focus["box"])
            z = f"1+{zmax - 1:.3f}*min(on/{max(1, int(frames * 0.85))},1)"
        elif movement == "pull_out":
            z = f"max({zoom}-on*{(zoom-1.0)/frames:.8f},1.0)"
        elif movement == "push_in":
            z = f"min(1+on*{0.08/frames:.8f},1.08)"
        else:
            z = f"{zoom}"
        if movement == "drift_left":
            x = f"(iw-iw/zoom)*(1-on/{max(1,frames-1)})"
        elif movement == "drift_right":
            x = f"(iw-iw/zoom)*on/{max(1,frames-1)}"
        elif movement == "zoom_focus":
            x = f"min(max({fx:.4f}*iw-iw/zoom/2,0),iw-iw/zoom)"
        else:
            x = "iw/2-(iw/zoom/2)"
        if movement == "drift_up":
            y = f"(ih-ih/zoom)*(1-on/{max(1,frames-1)})"
        elif movement == "drift_down":
            y = f"(ih-ih/zoom)*on/{max(1,frames-1)}"
        elif movement == "zoom_focus":
            y = f"min(max({fy:.4f}*ih-ih/zoom/2,0),ih-ih/zoom)"
        else:
            y = "ih/2-(ih/zoom/2)"
        vf = (f"scale=2400:1350:force_original_aspect_ratio=increase,crop=2400:1350,"
              f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s=1920x1080:fps={FPS},{grade}")
        vf = _post_fx(vf, d, **(post or {}))
        run(["ffmpeg", "-y", "-i", p, "-t", f"{d}", "-vf", vf, *X264, str(out)])
        if focus and focus.get("style") in ("ring", "arrow") and d >= 3.0:
            _overlay_mark(out, focus, d)


def _overlay_mark(out, focus, d):
    """Fade a ring/arrow onto an already rendered shot. A failure keeps the plain shot."""
    from . import focus as FOCUS
    out = Path(out)
    png, tmp = Path(str(out) + ".mark.png"), Path(str(out) + ".marked.mp4")
    try:
        FOCUS.mark_png(focus["box"], focus["style"], png, focus.get("label", ""))
        start = min(0.9, d / 3)
        run(["ffmpeg", "-y", "-i", str(out), "-loop", "1", "-i", str(png), "-filter_complex",
             f"[1:v]format=rgba,fade=t=in:st={start:.2f}:d=0.45:alpha=1,"
             f"fade=t=out:st={max(start + 1, d - 0.5):.2f}:d=0.4:alpha=1[m];"
             "[0:v][m]overlay=0:0:shortest=1,format=yuv420p", "-t", f"{d}", *X264, str(tmp)])
        tmp.replace(out)
    except Exception as exc:
        print(f"highlight mark skipped ({type(exc).__name__})", flush=True)
        tmp.unlink(missing_ok=True)


def ass_time(t):
    h, m, s = int(t // 3600), int(t % 3600 // 60), t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _caption_chunks(narration, max_chars=52, max_words=8):
    """Break narration at clauses into short phrases (without invented word sync)."""
    words = re.sub(r"\s+", " ", str(narration)).strip().split()
    chunks, current = [], []
    for word in words:
        candidate = " ".join(current + [word])
        if current and (len(candidate) > max_chars or len(current) >= max_words):
            chunks.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
        if word.endswith((".", "?", "!", ";", ":")) and current:
            chunks.append(" ".join(current))
            current = []
    if current:
        chunks.append(" ".join(current))
    return chunks


def _caption_lines(text, width=40):
    """Wrap short phrases to two lines in the lower safe area."""
    rows, row = [], ""
    for word in text.split():
        candidate = (row + " " + word).strip()
        if len(candidate) > width and row:
            rows.append(row)
            row = word
        else:
            row = candidate
    if row:
        rows.append(row)
    if len(rows) > 2:
        midpoint = (len(rows) + 1) // 2
        rows = [" ".join(rows[:midpoint]), " ".join(rows[midpoint:])]
    return "\\N".join(rows)


def _karaoke_caption(text, duration, width=40):
    """Highlight each word using ASS karaoke timing within its phrase cue."""
    words = str(text).split()
    if not words:
        return ""
    rows, current = [], []
    for word in words:
        if current and len(" ".join(current + [word])) > width:
            rows.append(current)
            current = [word]
        else:
            current.append(word)
    if current:
        rows.append(current)
    while len(rows) > 2:
        rows[-2].extend(rows.pop())
    flat = [word for row in rows for word in row]
    weights = [max(1, len(re.sub(r"[^A-Za-z0-9]", "", word))) for word in flat]
    total = sum(weights)
    centiseconds = max(len(flat), int(float(duration) * 100))
    tags, used = [], 0
    for index, (word, weight) in enumerate(zip(flat, weights)):
        allot = (centiseconds - used if index == len(flat) - 1
                 else max(1, round(centiseconds * weight / total)))
        used += allot
        tags.append(f"{{\\kf{allot}}}{word}")
    iterator = iter(tags)
    return "\\N".join(" ".join(next(iterator) for _ in row) for row in rows)


def caption_schedule(narration, duration, start=0.0):
    """Estimate phrase-level cue times inside a scene; this is not forced alignment."""
    chunks = _caption_chunks(narration)
    if not chunks:
        return []
    speech = max(0.1, float(duration) - 0.35)
    while len(chunks) > 1:
        weights = [max(1, len(text.replace(" ", ""))) for text in chunks]
        required = sum(max(speech * weight / sum(weights), 0.82) for weight in weights)
        if required <= speech + 1e-6:
            break
        pair = min(range(len(chunks) - 1),
                   key=lambda i: len(chunks[i]) + len(chunks[i + 1]))
        chunks[pair:pair + 2] = [chunks[pair] + " " + chunks[pair + 1]]
    weights = [max(1, len(text.replace(" ", ""))) for text in chunks]
    total_weight = sum(weights)
    cues, cursor = [], float(start)
    for text, weight in zip(chunks, weights):
        allocated = speech * weight / total_weight
        cue_duration = min(speech, max(0.82, allocated))
        cues.append((text, cursor, cursor + cue_duration))
        cursor += cue_duration
    return cues


def _ass_safe(text):
    return str(text).replace("{", "(").replace("}", ")").replace("\n", " ")


def _wrap(text, width):
    words, lines, cur = str(text).split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return "\\N".join(lines[:3])


def _limit_overlays(ex):
    """At most two of timeline / scale / chain / context per scene so the picture never gets crowded."""
    keep, out = 0, dict(ex)
    for key in ("board", "chart", "timeline", "scale", "chain", "context"):
        if out.get(key):
            keep += 1
            if keep > 2:
                out.pop(key)
    return out


def _circle(x, y, r):
    k = r * 0.5523
    return (f"m {x - r:.0f} {y:.0f} b {x - r:.0f} {y - k:.0f} {x - k:.0f} {y - r:.0f} {x:.0f} {y - r:.0f} "
            f"b {x + k:.0f} {y - r:.0f} {x + r:.0f} {y - k:.0f} {x + r:.0f} {y:.0f} "
            f"b {x + r:.0f} {y + k:.0f} {x + k:.0f} {y + r:.0f} {x:.0f} {y + r:.0f} "
            f"b {x - k:.0f} {y + r:.0f} {x - r:.0f} {y + k:.0f} {x - r:.0f} {y:.0f}")


SAFE_L, SAFE_R, SAFE_T, SAFE_B = 96, 1824, 54, 1026          # 5% title-safe margins of a 1920x1080 frame


def fit_size(text, size, width, minimum=14):
    """Largest font size <= size at which `text` fits `width` pixels (DejaVu Sans Bold, as rendered)."""
    from .mapview import _font
    while size > minimum and _font(size).getlength(str(text)) > width:
        size -= 1
    return size


def _timeline_lines(events, begin, end):
    """Animated timeline: a line, then one dot + date + label per event as it is reached."""
    n = len(events)
    x0, x1, y = 330, 1590, 720
    years = []
    for ev in events:
        m = re.search(r"\b(\d{4})\b", ev["date"])
        years.append(int(m.group(1)) if m else None)
    if all(years) and years == sorted(years) and years[-1] > years[0]:
        xs = [x0 + (x1 - x0) * (v - years[0]) / (years[-1] - years[0]) for v in years]
        if min(b - a for a, b in zip(xs, xs[1:])) < 420:             # keep labels from touching
            xs = [x0 + (x1 - x0) * k / (n - 1) for k in range(n)]
    else:
        xs = [x0 + (x1 - x0) * k / (n - 1) for k in range(n)]
    out = [f"Dialogue: 2,{ass_time(begin)},{ass_time(end)},Event,,0,0,0,,"
           "{\\fad(300,300)\\an7\\pos(0,0)\\bord0\\shad0\\1c&HCCFFFFFF&\\p1}"
           f"m {x0 - 20} {y - 3} l {x1 + 20} {y - 3} l {x1 + 20} {y + 3} l {x0 - 20} {y + 3}{{\\p0}}"]
    step = (end - begin) / n
    for k, (ev, x) in enumerate(zip(events, xs)):
        start = begin + step * k * 0.9
        out.append(f"Dialogue: 3,{ass_time(start)},{ass_time(end)},Event,,0,0,0,,"
                   "{\\fad(200,300)\\an7\\pos(0,0)\\bord2\\3c&H000000&\\1c&H00D6FF&\\p1}"
                   + _circle(x, y, 15) + "{\\p0}")
        out.append(f"Dialogue: 3,{ass_time(start)},{ass_time(end)},Event,,0,0,0,,"
                   f"{{\\fad(200,300)\\an2\\pos({x:.0f},{y - 28})\\fs{fit_size(ev['label'], 36, 380)}}}" + _ass_safe(ev["label"]))
        out.append(f"Dialogue: 3,{ass_time(start)},{ass_time(end)},Event,,0,0,0,,"
                   f"{{\\fad(200,300)\\an8\\pos({x:.0f},{y + 26})\\fs{fit_size(ev['date'], 40, 380)}\\c&H00D6FF&}}" + _ass_safe(ev["date"]))
    return out


BOARD_X, BOARD_Y, BOARD_W = 96, 230, 640


def _board_lines(board, begin, end):
    """A teacher's blackboard: the panel wipes in, then one numbered line is written at a time, the last one
    (the answer) in yellow with an underline that is drawn after it. Maths boards are larger."""
    from .explain import icon_for
    from .mapview import _font
    lines_in = board["lines"]
    n = len(lines_in)
    big = bool(board.get("math"))
    bw = 780 if big else BOARD_W
    row, fs = (74, 40) if big else (58, 30)
    height = 100 + row * n
    x, y = BOARD_X, BOARD_Y
    t = lambda a: ass_time(a)
    out = []
    frame = (f"m {x - 8} {y - 8} l {x + bw + 8} {y - 8} l {x + bw + 8} {y + height + 8} l {x - 8} {y + height + 8}")
    panel = f"m {x} {y} l {x + bw} {y} l {x + bw} {y + height} l {x} {y + height}"
    out.append(f"Dialogue: 1,{t(begin)},{t(end)},Board,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\1c&H3C5A7A&\\fad(300,300)\\p1}}{frame}")
    out.append(f"Dialogue: 1,{t(begin)},{t(end)},Board,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\1c&H33402A&\\1a&H18&\\fad(300,300)"
               f"\\clip({x},{y},{x},{y + height})\\t(0,500,\\clip({x},{y},{x + bw},{y + height}))\\p1}}{panel}")
    title = icon_for(board["title"], " ".join(lines_in)) + "  " + board["title"].upper()
    out.append(f"Dialogue: 2,{t(begin + 0.3)},{t(end)},Board,,0,0,0,,{{\\an7\\pos({x + 24},{y + 14})\\fs{fit_size(title, fs + 4, bw - 48)}\\b1\\c&H00D6FF&\\fad(250,300)}}"
               + _ass_safe(title))
    step = max(1.4, (end - begin - 0.8) / (n + 0.5))
    for k, text in enumerate(lines_in):
        at = begin + 0.8 + step * k
        if at >= end - 0.6:
            break
        last = k == n - 1
        color = "\\c&H00D6FF&" if last else "\\c&HFFFFFF&"
        prefix = "\u2192 " if last else f"{k + 1}.  "
        size = fit_size(prefix + text, fs, bw - 48)
        ly = y + 84 + row * k
        out.append(f"Dialogue: 2,{t(at)},{t(end)},Board,,0,0,0,,{{\\an7\\pos({x + 24},{ly})\\fs{size}{color}\\fad(150,300)"
                   f"\\clip({x + 24},{ly - 4},{x + 24},{ly + row - 6})\\t(0,450,\\clip({x + 24},{ly - 4},{x + bw - 10},{ly + row - 6}))}}"
                   + prefix + _ass_safe(text))
        if last:
            w = min(bw - 50, int(_font(size).getlength(prefix + text)) + 10)
            ul = f"m {x + 24} {ly + row - 14} l {x + 24 + w} {ly + row - 14} l {x + 24 + w} {ly + row - 11} l {x + 24} {ly + row - 11}"
            out.append(f"Dialogue: 2,{t(at + 0.5)},{t(end)},Board,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\1c&H00D6FF&"
                       f"\\clip({x + 24},{ly + row - 18},{x + 24},{ly + row - 8})\\t(0,400,\\clip({x + 24},{ly + row - 18},{x + 24 + w},{ly + row - 8}))\\p1}}{ul}")
    return out


CHART_X, CHART_Y, CHART_W, CHART_H = 1176, 200, 648, 520
BAR_COLOURS = ("&H00D6FF&", "&HFFD24A&", "&H5AA0FF&", "&H8CE06A&")        # yellow, sky, orange, green (BGR)


def _chart_lines(chart, begin, end):
    """Animated bar chart on the right: panel wipes in, bars grow one after another, values fade in on top."""
    from .explain import icon_for
    items = chart["items"]
    n = len(items)
    t = lambda a: ass_time(a)
    x, y, w, h = CHART_X, CHART_Y, CHART_W, CHART_H
    out = []
    panel = f"m {x} {y} l {x + w} {y} l {x + w} {y + h} l {x} {y + h}"
    out.append(f"Dialogue: 1,{t(begin)},{t(end)},Board,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\1c&H33281C&\\1a&H20&\\fad(300,300)"
               f"\\clip({x},{y},{x},{y + h})\\t(0,500,\\clip({x},{y},{x + w},{y + h}))\\p1}}{panel}")
    out.append(f"Dialogue: 2,{t(begin + 0.3)},{t(end)},Board,,0,0,0,,{{\\an7\\pos({x + 24},{y + 14})\\fs{fit_size(chart['title'].upper(), 36, w - 100)}\\b1\\c&H00D6FF&\\fad(250,300)}}"
               + icon_for(chart["title"], " ".join(i["label"] for i in items)) + "  " + _ass_safe(chart["title"].upper()))
    base = y + h - 72                                   # baseline of the bars
    top = y + 130                                       # tallest bar reaches here (leaves room for the value)
    slot = (w - 48) / n
    bar_w = min(150, slot * 0.66)
    peak = max(i["number"] for i in items)
    out.append(f"Dialogue: 2,{t(begin + 0.5)},{t(end)},Board,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\1c&HC8C8C8&\\fad(200,300)\\p1}}"
               f"m {x + 20} {base} l {x + w - 20} {base} l {x + w - 20} {base + 3} l {x + 20} {base + 3}")
    for k, it in enumerate(items):
        bx = x + 24 + slot * k + (slot - bar_w) / 2
        height = max(14.0, (base - top) * it["number"] / peak)
        at = begin + 0.9 + 0.55 * k
        if at >= end - 0.8:
            break
        bar = f"m {bx:.0f} {base} l {bx + bar_w:.0f} {base} l {bx + bar_w:.0f} {base - height:.0f} l {bx:.0f} {base - height:.0f}"
        out.append(f"Dialogue: 2,{t(at)},{t(end)},Board,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\1c{BAR_COLOURS[k % 4]}"
                   f"\\clip({bx:.0f},{base},{bx + bar_w:.0f},{base})\\t(0,700,\\clip({bx:.0f},{base - height:.0f},{bx + bar_w:.0f},{base}))\\p1}}{bar}")
        cx = bx + bar_w / 2
        out.append(f"Dialogue: 3,{t(at + 0.6)},{t(end)},Board,,0,0,0,,{{\\an2\\pos({cx:.0f},{base - height - 6:.0f})\\fs40\\b1\\c&HFFFFFF&"
                   f"\\fad(200,300)\\fscx70\\fscy70\\t(0,250,\\fscx100\\fscy100)}}" + _ass_safe(it["value"]))
        out.append(f"Dialogue: 2,{t(at)},{t(end)},Board,,0,0,0,,{{\\an8\\pos({cx:.0f},{base + 10})\\fs{fit_size(it['label'], 30, slot - 6)}\\c&HDDDDDD&\\fad(200,300)}}"
                   + _ass_safe(it["label"]))
    return out


CASE_X, CASE_Y, CASE_W = 1240, 90, 584
CASE_ROW = 74
GOLD = "&H0AD6FF&"                                         # BGR of #FFD60A


def _casefile_lines(rows, begin, end):
    """The documentary case file: a black panel with a gold frame on the right; each fact is written in turn
    (gold label over white text). Black, gold and white only."""
    n = len(rows)
    height = 66 + CASE_ROW * n + 14
    x, y = CASE_X, CASE_Y
    t = ass_time
    out = []
    box = lambda x0, y0, x1, y1: f"m {x0} {y0} l {x1} {y0} l {x1} {y1} l {x0} {y1}"
    out.append(f"Dialogue: 1,{t(begin)},{t(end)},Board,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\1c{GOLD}\\fad(300,300)\\p1}}"
               + box(x - 5, y - 5, x + CASE_W + 5, y + height + 5))
    out.append(f"Dialogue: 1,{t(begin)},{t(end)},Board,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\1c&H000000&\\1a&H10&\\fad(300,300)"
               f"\\clip({x},{y},{x},{y + height})\\t(0,500,\\clip({x},{y},{x + CASE_W},{y + height}))\\p1}}"
               + box(x, y, x + CASE_W, y + height))
    out.append(f"Dialogue: 2,{t(begin)},{t(end)},Board,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\1c{GOLD}\\fad(300,300)\\p1}}"
               + box(x, y, x + CASE_W, y + 54))
    out.append(f"Dialogue: 3,{t(begin + 0.2)},{t(end)},Board,,0,0,0,,{{\\an8\\pos({x + CASE_W // 2},{y + 8})\\fs30\\b1\\c&H000000&\\fad(250,300)}}"
               "DOCUMENTARY CASE FILE")
    step = max(0.9, min(1.6, (end - begin - 1.5) / (n + 1)))
    for k, (label, value) in enumerate(rows):
        at = begin + 0.8 + step * k
        if at >= end - 0.8:
            break
        ry = y + 66 + CASE_ROW * k
        out.append(f"Dialogue: 3,{t(at)},{t(end)},Board,,0,0,0,,{{\\an7\\pos({x + 24},{ry})\\fs24\\b1\\c{GOLD}\\fad(150,300)}}"
                   + _ass_safe(label + ":"))
        out.append(f"Dialogue: 3,{t(at)},{t(end)},Board,,0,0,0,,{{\\an7\\pos({x + 24},{ry + 26})\\fs{fit_size(value, 31, CASE_W - 48)}\\b1\\c&HFFFFFF&\\fad(150,300)"
                   f"\\clip({x + 24},{ry + 22},{x + 24},{ry + 66})\\t(0,400,\\clip({x + 24},{ry + 22},{x + CASE_W - 10},{ry + 66}))}}"
                   + _ass_safe(value))
        if k < n - 1:
            out.append(f"Dialogue: 2,{t(at)},{t(end)},Board,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\1c{GOLD}\\1a&H80&\\p1}}"
                       + box(x + 20, ry + 68, x + CASE_W - 20, ry + 70))
    return out


def _takeaway_lines(points, begin, end):
    """Closing summary: a black panel with a gold frame on the left, 'KEY TAKEAWAYS', then one line per point."""
    n = len(points)
    row = 66
    height = 80 + row * n
    x, y, w = BOARD_X, 220, 880
    t = ass_time
    box = lambda x0, y0, x1, y1: f"m {x0} {y0} l {x1} {y0} l {x1} {y1} l {x0} {y1}"
    out = [f"Dialogue: 1,{t(begin)},{t(end)},Board,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\1c{GOLD}\\fad(300,300)\\p1}}"
           + box(x - 5, y - 5, x + w + 5, y + height + 5),
           f"Dialogue: 1,{t(begin)},{t(end)},Board,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\1c&H000000&\\1a&H10&\\fad(300,300)"
           f"\\clip({x},{y},{x},{y + height})\\t(0,500,\\clip({x},{y},{x + w},{y + height}))\\p1}}" + box(x, y, x + w, y + height),
           f"Dialogue: 3,{t(begin + 0.3)},{t(end)},Board,,0,0,0,,{{\\an7\\pos({x + 28},{y + 16})\\fs38\\b1\\c{GOLD}\\fad(250,300)}}KEY TAKEAWAYS"]
    step = max(1.2, min(2.6, (end - begin - 1.2) / (n + 0.5)))
    for k, text in enumerate(points):
        at = begin + 0.9 + step * k
        if at >= end - 0.8:
            break
        ly = y + 80 + row * k
        out.append(f"Dialogue: 3,{t(at)},{t(end)},Board,,0,0,0,,{{\\an7\\pos({x + 28},{ly})\\fs32\\b1\\c{GOLD}\\fad(150,300)}}{k + 1}")
        out.append(f"Dialogue: 3,{t(at)},{t(end)},Board,,0,0,0,,{{\\an7\\pos({x + 78},{ly})\\fs{fit_size(text, 34, w - 100)}\\c&HFFFFFF&\\fad(150,300)"
                   f"\\clip({x + 70},{ly - 4},{x + 70},{ly + 50})\\t(0,450,\\clip({x + 70},{ly - 4},{x + w - 10},{ly + 50}))}}"
                   + _ass_safe(text))
    return out


BUSY_KEYS = ("board", "chart", "timeline", "scale", "chain", "context", "route", "flow", "takeaways",
             "panel_pngs", "science", "pie", "line", "qa", "proscons", "risk", "cutaway")
MAP_SECONDS = 7.0


def _scene_busy(sc):
    ex = sc.get("explain") if isinstance(sc.get("explain"), dict) else {}
    vp = sc.get("visual_plan") if isinstance(sc.get("visual_plan"), dict) else {}
    return bool(any(ex.get(k) for k in BUSY_KEYS)
                or (str(sc.get("information_reveal", "")).strip() and vp.get("animation")))


def right_panel_plan(scenes, durs, case_rows=None):
    """One schedule for everything that lives in the right column (location map, case file, evidence frames), so
    no two ever overlap each other or sit on a scene's timeline / board / chart / chain. Order inside a scene:
    map first, then the case file or evidence frame once the map has gone.
    -> {"case": (scene, begin, end) | None, "evidence": [(png, begin, end, x, y)]}"""
    plan, t0 = {"case": None, "evidence": []}, 0.0
    for i, (sc, d) in enumerate(zip(scenes, durs)):
        ex = sc.get("explain") if isinstance(sc.get("explain"), dict) else {}
        after_map = t0 + 0.8 + MAP_SECONDS + 0.6 if ex.get("map_png") else t0 + 0.9
        if i >= 1 and not _scene_busy(sc):
            if case_rows and not plan["case"]:
                end = min(t0 + d - 0.4, after_map + 6.0 + 1.4 * len(case_rows))
                if end - after_map >= 3.0 + 1.0 * len(case_rows):
                    plan["case"] = (i, after_map, end)
                    t0 += d
                    continue
            png = ex.get("evidence_png")
            if png and Path(png).is_file():
                end = min(t0 + d - 0.4, after_map + 6.0)
                if end - after_map >= 3.0:
                    plan["evidence"].append((str(png), after_map, end, 1240, 130))
        t0 += d
    return plan


PANEL_X, PANEL_Y = 1148, 170


def panel_windows(scenes, durs):
    """[(png, start, end, x, y)] for pie / line / Q&A / pros-cons / risk / cutaway / 3D panels. A panel with several
    stages (Q then A, pros then cons, risks one by one) swaps to the next image in the same place."""
    from .explain import _key
    out, t0 = [], 0.0
    for i, (sc, d) in enumerate(zip(scenes, durs)):
        ex = sc.get("explain") if isinstance(sc.get("explain"), dict) else {}
        pngs = [p for p in (ex.get("panel_pngs") or []) if Path(str(p)).is_file()]
        if pngs and not ex.get("takeaways"):
            begin = t0 + (5.6 if i == 0 else 2.5)
            sci = ex.get("science") if isinstance(ex.get("science"), dict) else None
            if sci and sci.get("cue"):                # appear when the narrator says the subject word
                want = f" {_key(sci['cue'])} "
                hit = next((c for c in caption_schedule(sc.get("narration", ""), d, t0) if want in f" {_key(c[0])} "), None)
                if hit:
                    begin = max(begin, hit[1] - 0.2)
            end = t0 + d - 0.5
            if end - begin >= 3.0 + 2.0 * len(pngs):
                span = (end - begin) / (len(pngs) + 0.6)
                for k, png in enumerate(pngs):
                    out.append((str(png), begin + span * k, end, PANEL_X, PANEL_Y))
        t0 += d
    return out


CHIP_X, CHIP_Y, CHIP_SECONDS = 84, 676, 4.2


def chip_windows(scenes, durs):
    """[(png, start, end, x, y)] for the icon chips: each pops in when its keyword is spoken, one at a time, never
    over a takeaways scene, never before the hook title has gone."""
    from .explain import _key
    out, t0, free = [], 0.0, 0.0
    for i, (sc, d) in enumerate(zip(scenes, durs)):
        ex = sc.get("explain") if isinstance(sc.get("explain"), dict) else {}
        board = ex.get("board") if isinstance(ex.get("board"), dict) else {}
        if ex.get("takeaways") or not ex.get("chips") or ex.get("math") or len(board.get("lines") or []) >= 5:
            t0 += d
            continue
        cues = caption_schedule(sc.get("narration", ""), d, t0)
        for item in ex["chips"]:
            if not Path(str(item["png"])).is_file():
                continue
            start = t0 + (5.6 if i == 0 else 0.8)
            if item.get("cue"):
                want = f" {_key(item['cue'])} "
                hit = next((c for c in cues if want in f" {_key(c[0])} "), None)
                if hit:
                    start = max(start, hit[1] - 0.15)
            start = max(start, free)
            end = min(start + CHIP_SECONDS, t0 + d - 0.3)
            if end - start >= 2.2:
                out.append((str(item["png"]), start, end, CHIP_X, CHIP_Y))
                free = end + 0.5
        t0 += d
    return out


def evidence_windows(scenes, durs):
    """[(png, start, end, x, y)] for the evidence frames, scheduled together with map and case file."""
    case_rows = next((sc["explain"]["casefile"] for sc in scenes
                      if isinstance(sc.get("explain"), dict) and sc["explain"].get("casefile")), None)
    return right_panel_plan(scenes, durs, case_rows)["evidence"]


NUM_RE = re.compile(r"\d[\d,]*\.?\d*")


def counter_steps(text, start, end, count_seconds=1.3, fps=20):
    """ASS lines that count the first number in `text` up from 0 to its exact value (ease-out), then hold it.
    Returns [] when the text has no number or the number is not a plain figure. The final frame shows the number
    exactly as spoken in the narration; nothing is rounded or estimated."""
    m = NUM_RE.search(str(text))
    if not m:
        return []
    raw = m.group(0)
    try:
        target = float(raw.replace(",", ""))
    except ValueError:
        return []
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    commas = "," in raw
    if not commas and decimals == 0 and 1000 <= target <= 2100:
        return []                           # a year, not a quantity: showing 0 -> 1912 would be nonsense
    if target <= 0 or target > 1e12 or end - start < count_seconds + 0.6:
        return []
    def shown(v):
        body = f"{v:,.{decimals}f}" if commas else f"{v:.{decimals}f}"
        return str(text)[:m.start()] + body + str(text)[m.end():]
    out, n = [], max(6, int(count_seconds * fps))
    for k in range(n):
        t0, t1 = start + count_seconds * k / n, start + count_seconds * (k + 1) / n
        frac = 1 - (1 - (k + 1) / n) ** 3                    # ease-out cubic
        value = target if k == n - 1 else target * frac
        fx = "{\\fad(120,0)\\fscx90\\fscy90\\t(0,200,\\fscx100\\fscy100)}" if k == 0 else ""
        out.append(f"Dialogue: 3,{ass_time(t0)},{ass_time(t1)},Callout,,0,0,0,,{fx}{_ass_safe(shown(value).upper())}")
    out.append(f"Dialogue: 3,{ass_time(start + count_seconds)},{ass_time(end)},Callout,,0,0,0,,{{\\fad(0,350)}}{_ass_safe(str(text).upper())}")
    return out


def explain_events(scenes, durs, hook_text=""):
    """ASS lines for the place/date label, spoken-number callouts and cause->effect chains."""
    from .explain import _key
    lines, t0, last_place = [], 0.0, None
    case_rows = next((sc["explain"]["casefile"] for sc in scenes
                      if isinstance(sc.get("explain"), dict) and sc["explain"].get("casefile")), None)
    plan = right_panel_plan(scenes, durs, case_rows)
    for i, (sc, d) in enumerate(zip(scenes, durs)):
        ex = sc.get("explain") if isinstance(sc.get("explain"), dict) else {}
        points = ex.get("takeaways")
        if points and len(points) >= 3 and d >= 7.0:
            lines += _takeaway_lines(points, t0 + 1.0, t0 + d - 0.5)
            t0 += d                       # the summary runs alone: no board, chart, map, callout or term beside it
            continue
        if plan["case"] and plan["case"][0] == i:
            lines += _casefile_lines(case_rows, plan["case"][1], plan["case"][2])
        place = " · ".join(x for x in (ex.get("place"), ex.get("date")) if x)
        if place and place != last_place:
            lines.append(f"Dialogue: 2,{ass_time(t0 + 0.6)},{ass_time(min(t0 + d, t0 + 6.0))},Place,,0,0,0,,"
                         "{\\fad(250,400)}" + _ass_safe(place.upper()))
            last_place = place
        for callout in ex.get("callouts") or []:
            wanted = f" {_key(callout)} "
            for text, cue_start, cue_end in caption_schedule(sc.get("narration", ""), d, t0):
                if wanted in f" {_key(text)} ":
                    shown_at = max(cue_start, 5.2) if i == 0 else cue_start   # keep clear of the hook title
                    end = min(t0 + d, shown_at + 3.4)
                    if end - shown_at > 0.5:
                        steps = counter_steps(callout, shown_at, end)
                        if steps:                       # numbers count up to the spoken value (percent, money, plain)
                            lines += steps
                        else:
                            lines.append(f"Dialogue: 3,{ass_time(shown_at)},{ass_time(end)},Callout,,0,0,0,,"
                                         "{\\fad(120,350)\\fscx80\\fscy80\\t(0,260,\\fscx100\\fscy100)}"
                                         + _ass_safe(callout.upper()))
                    break
        ex = _limit_overlays(ex)
        board = ex.get("board") if isinstance(ex.get("board"), dict) else None
        if board and len(board.get("lines") or []) >= 3:
            begin = t0 + (5.6 if i == 0 else 3.9)
            end = t0 + d - 0.4
            if end - begin >= 2.4 * len(board["lines"]):
                lines += _board_lines(board, begin, end)
        chart = ex.get("chart") if isinstance(ex.get("chart"), dict) else None
        if chart and len(chart.get("items") or []) >= 2:
            begin = t0 + (5.6 if i == 0 else 3.9)
            end = t0 + d - 0.4
            if end - begin >= 2.0 + 0.55 * len(chart["items"]) + 1.5:
                lines += _chart_lines(chart, begin, end)
        ctx = ex.get("context") if isinstance(ex.get("context"), dict) else None
        if ctx and not ex.get("scale"):
            begin = t0 + (5.6 if i == 0 else 1.2)
            if ctx.get("title") == "KEY TERM":            # appear when the narrator actually says the word
                term = _key(str(ctx["text"]).split(":")[0])
                for text, cue_start, cue_end in caption_schedule(sc.get("narration", ""), d, t0):
                    if term and f" {term} " in f" {_key(text)} ":
                        begin = max(cue_start - 0.2, t0 + 0.3)
                        break
            if d - 2.0 > 5.0 and t0 + d - 0.5 - begin >= 3.0:
                lines.append(f"Dialogue: 3,{ass_time(begin)},{ass_time(min(t0 + d - 0.5, begin + 7.5))},Context,,0,0,0,,"
                             "{\\fad(300,400)}{\\c&H00D6FF&\\b1}" + _ass_safe(ctx["title"].upper()) + "{\\r}\\N"
                             + _ass_safe(_wrap(ctx["text"], 30)))
        scale = ex.get("scale") if isinstance(ex.get("scale"), dict) else None
        if scale:
            wanted = f" {_key(scale['value'])} "
            for text, cue_start, cue_end in caption_schedule(sc.get("narration", ""), d, t0):
                if wanted in f" {_key(text)} ":
                    shown_at = max(cue_start, 5.2) if i == 0 else cue_start
                    end = min(t0 + d, shown_at + 4.8)
                    if end - shown_at > 0.8:
                        lines.append(f"Dialogue: 3,{ass_time(shown_at)},{ass_time(end)},Scale,,0,0,0,,"
                                     "{\\fad(200,400)}" + _ass_safe(scale["value"].upper()) + "\\N{\\fs30\\c&HFFFFFF&}"
                                     + _ass_safe(scale["note"]))
                    break
        events = ex.get("timeline") or []
        if 2 <= len(events) <= 4:
            begin = t0 + (5.4 if i == 0 else 3.9)
            end = t0 + d - 0.4
            if end - begin >= 2.0 * len(events):
                lines += _timeline_lines(events, begin, end)
        chain = [] if ex.get("flow") else (ex.get("chain") or [])
        if 2 <= len(chain) <= 4:
            begin = t0 + (5.4 if i == 0 else 3.9)
            end = t0 + d - 0.4
            if end - begin >= 2.0 * len(chain):
                step = (end - begin) / len(chain)
                for k in range(len(chain)):
                    shown = [_ass_safe(x) for x in chain[:k + 1]]
                    text = "  →  ".join(shown[:-1] + ["{\\c&H0000D6FF&}" + shown[-1]])
                    lines.append(f"Dialogue: 2,{ass_time(begin + step * k)},{ass_time(end if k == len(chain) - 1 else begin + step * (k + 1))},"
                                 "Chain,,0,0,0,,{\\fad(200,0)}" + text)
        t0 += d
    return lines


CAPPED_STYLES = ("Callout", "Scale", "Reveal", "Chain", "Context", "Chapter")   # highest priority first
MAX_CONCURRENT_OVERLAYS = 2


def _parse_ass_time(text):
    h, m, sec = text.split(":")
    return int(h) * 3600 + int(m) * 60 + float(sec)


def cap_overlays(lines, limit=MAX_CONCURRENT_OVERLAYS):
    """Never show more than `limit` explainer texts at once: lower-priority ones that would crowd the frame are dropped."""
    parsed = {}
    for idx, line in enumerate(lines):
        parts = line.split(",", 9)
        if line.startswith("Dialogue:") and len(parts) > 9 and parts[3] in CAPPED_STYLES:
            try:
                parsed[idx] = (CAPPED_STYLES.index(parts[3]), _parse_ass_time(parts[1]), _parse_ass_time(parts[2]))
            except ValueError:
                pass
    kept = []
    for idx in sorted(parsed, key=lambda i: (parsed[i][0], parsed[i][1])):
        _, a, b = parsed[idx]
        points = [a] + [x for _, x, _ in (parsed[k] for k in kept) if a <= x < b]
        if all(sum(1 for k in kept if parsed[k][1] <= t < parsed[k][2]) < limit for t in points):
            kept.append(idx)
    dropped = set(parsed) - set(kept)
    if dropped:
        print(f"overlay cap: dropped {len(dropped)} of {len(parsed)} explainer texts to keep the frame uncluttered")
    return [l for i, l in enumerate(lines) if i not in dropped]


def make_ass(scenes, durs, path, hook_text="", shot_labels=None):
    head = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Main,DejaVu Sans,62,&H00FFFFFF,&H0000D6FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,4,1,2,120,120,90,1
Style: Hook,DejaVu Sans,150,&H0000D6FF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,2,0,1,9,2,5,120,120,60,1
Style: Chapter,DejaVu Sans,34,&H00FFFFFF,&H000000FF,&HB0000000,&H80000000,1,0,0,0,100,100,1,0,3,10,0,7,96,96,110,1
Style: Reveal,DejaVu Sans,42,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,4,2,8,260,260,120,1
Style: Place,DejaVu Sans,30,&H00FFFFFF,&H000000FF,&HB0000000,&H80000000,1,0,0,0,100,100,1,0,3,10,0,9,60,60,36,1
Style: Callout,DejaVu Sans,66,&H0000D6FF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,2,0,1,6,2,8,120,120,290,1
Style: Chain,DejaVu Sans,42,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,1,0,1,4,2,8,120,120,400,1
Style: Event,DejaVu Sans,36,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,1,0,1,4,1,7,0,0,0,1
Style: Scale,DejaVu Sans,48,&H0000D6FF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,1,0,1,4,2,4,90,90,0,1
Style: Context,DejaVu Sans,42,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,4,2,4,90,90,0,1
Style: Board,DejaVu Sans,28,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,2,0,7,0,0,0,1
Style: Source,DejaVu Sans,24,&H00FFFFFF,&H000000FF,&HA0000000,&H80000000,1,0,0,0,100,100,0,0,3,8,0,7,96,96,54,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    lines, t0 = [], 0.0
    for s, d in zip(scenes, durs):
        for text, cue_start, cue_end in caption_schedule(s["narration"], d, t0):
            safe = text.replace("{", "(").replace("}", ")")
            lines.append(f"Dialogue: 0,{ass_time(cue_start)},{ass_time(cue_end)},Main,,0,0,0,,"
                         + _karaoke_caption(safe, cue_end - cue_start))
        t0 += d
    # kinetic hook title (first seconds) + chapter labels at each scene start
    if hook_text.strip():
        words = hook_text.upper().split()
        k = (len(words) + 1) // 2 if len(words) > 2 else len(words)
        txt = " ".join(words[:k]) + ("\\N" + " ".join(words[k:]) if words[k:] else "")
        lines.append(f"Dialogue: 1,{ass_time(0.25)},{ass_time(5.0)},Hook,,0,0,0,,"
                     "{\\fad(200,500)\\fscx60\\fscy60\\t(0,400,\\fscx100\\fscy100)}" + txt.replace("{", "(").replace("}", ")"))
    t0 = 0.0
    for i, (sc, d) in enumerate(zip(scenes, durs)):
        if i > 0:
            title = sc.get("title", "").upper().replace("{", "(").replace("}", ")")
            lines.append(f"Dialogue: 1,{ass_time(t0 + 0.3)},{ass_time(t0 + 3.6)},Chapter,,0,0,0,,"
                         "{\\fad(300,500)}" + f"{i + 1:02d}  |  {title}")
        reveal = str(sc.get("information_reveal", "")).strip()
        visual_plan = sc.get("visual_plan") if isinstance(sc.get("visual_plan"), dict) else {}
        if reveal and visual_plan.get("animation"):
            # Restrained callouts are reserved for explicit, story-grounded reveals.
            reveal = _ass_safe(_wrap(reveal, 44))
            if i == 0:
                reveal_start = t0 + 5.2                      # after the hook title
            elif d > 10:
                reveal_start = t0 + 3.8                      # after the chapter label has gone
            else:
                reveal_start = t0 + max(0.2, d * 0.45)
            reveal_end = min(t0 + d - 0.3, reveal_start + 4.5)
            if reveal_end - reveal_start > 1.0:
                lines.append(f"Dialogue: 2,{ass_time(reveal_start)},{ass_time(reveal_end)},Reveal,,0,0,0,,"
                             "{\\fad(150,400)}" + reveal)
        t0 += d
    lines += explain_events(scenes, durs, hook_text)
    for start, end, label in (shot_labels or []):
        safe = str(label).replace("{", "(").replace("}", ")")
        if safe:
            lines.append(f"Dialogue: 2,{ass_time(start)},{ass_time(end)},Source,,0,0,0,,{safe}")
    lines = cap_overlays(lines)
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


CHORDS = [[110.0, 130.81, 164.81, 220.0, 261.63, 329.63],    # Am
          [87.31, 130.81, 174.61, 220.0, 261.63, 349.23],    # F
          [130.81, 164.81, 196.0, 261.63, 329.63, 392.0],    # C
          [98.0, 146.83, 196.0, 246.94, 293.66, 392.0]]      # G


def _chord_expr(freqs):
    t = []
    for i, f in enumerate(freqs):
        a = 0.11 / (1 + i * 0.25)
        t.append(f"{a:.3f}*sin(2*PI*{f}*t)*(0.65+0.35*sin(2*PI*{0.05 + 0.013 * i:.3f}*t+{i}))")
        t.append(f"{a * 0.6:.3f}*sin(2*PI*{f * 1.004:.3f}*t)")          # slight detune = warmth
        # Add audible upper partials so bass-led moods survive phone-speaker filtering.
        t.append(f"{a * 1.1:.3f}*sin(2*PI*{f * 2:.3f}*t)")
        t.append(f"{a * 0.9:.3f}*sin(2*PI*{f * 3:.3f}*t)")
        t.append(f"{a * 0.7:.3f}*sin(2*PI*{f * 4:.3f}*t)")
    return "+".join(t)


def _music_mood(emotion):
    return audio_director.music_profile({"emotion": emotion})


MUSIC_CHORDS = {
    "suspense": [55.0, 82.41, 110.0, 130.81],
    "tension": [49.0, 73.42, 98.0, 116.54],
    "emotional": [65.41, 82.41, 98.0, 130.81],
    "wonder": [130.81, 164.81, 196.0, 261.63],
    "historical": [73.42, 110.0, 146.83, 196.0],
    "nature": [82.41, 123.47, 164.81, 220.0],
    "science": [65.41, 98.0, 146.83, 196.0],
    "cinematic": [110.0, 130.81, 164.81, 220.0],
}


def _scene_music_expr(mood):
    freqs = MUSIC_CHORDS.get(mood, MUSIC_CHORDS["cinematic"])
    base = _chord_expr(freqs)
    if mood == "tension":
        return f"2.1*({base})*(0.72+0.28*sin(2*PI*0.22*t))"
    if mood == "suspense":
        return f"1.95*({base})*(0.82+0.18*sin(2*PI*0.08*t))"
    return f"1.74*({base})"


def make_music(total, out, wd, scenes=None, durs=None, audio_plan=None):
    """Build a gently crossfaded, per-scene score from selected licensed tracks or synth."""
    wd = Path(wd)
    scenes = scenes or []
    durs = durs or []
    if not scenes or len(scenes) != len(durs):
        scenes = [{"emotion": "neutral"}]
        durs = [total]
    cmd, filters, inputs = ["ffmpeg", "-y"], [], []
    crossfade = min(float(cfg().get("audio", {}).get("music_crossfade_seconds", 1.2)),
                    max(0.0, min(durs) / 4 if durs else 0.0))
    for i, (scene, duration) in enumerate(zip(scenes, durs)):
        row = audio_plan[i] if audio_plan and i < len(audio_plan) else {}
        mood = row.get("profile") or _music_mood(scene)
        asset = row.get("music")
        track = asset.get("path") if asset else None
        segment = max(float(duration), 0.1) + crossfade
        if track:
            cmd += ["-stream_loop", "-1", "-i", str(track)]
        else:
            cmd += ["-f", "lavfi", "-i", f"aevalsrc='{_scene_music_expr(mood)}':s=44100:d={segment:.3f}"]
        gain = float(row.get("music_gain", 0.24))
        filters.append(f"[{i}:a]aresample=44100,atrim=duration={segment:.3f},asetpts=PTS-STARTPTS,volume={gain:.4f},"
                       f"afade=t=in:st=0:d={min(0.35,segment/3):.3f}[s{i}]")
        inputs.append(f"[s{i}]")
    last = inputs[0]
    for i in range(1, len(inputs)):
        nxt = f"[x{i}]"
        filters.append(f"{last}{inputs[i]}acrossfade=d={crossfade:.3f}:c1=tri:c2=tri{nxt}")
        last = nxt
    filters.append(f"{last}atrim=duration={total:.3f},afade=t=in:d=1,afade=t=out:st={max(total-3,0):.3f}:d=2[m]")
    run(cmd + ["-filter_complex", ";".join(filters), "-map", "[m]", "-ar", "44100", str(out)])


def make_ambience(total, out, wd, scenes, durs, starts, audio_plan):
    """Real recordings when found, plus original synthesised beds and effects the narration supports."""
    assets = _make_real_ambience(total, out, wd, scenes, durs, starts, audio_plan)
    if not cfg().get("audio", {}).get("synth_sfx", True):
        return assets
    try:
        from . import sfx_synth
        maximum = int(cfg().get("audio", {}).get("max_ambience_cues", 3))
        real_scenes = [i for i, row in enumerate(audio_plan or []) if row.get("ambience")][:maximum]
        cues = [c for c in sfx_synth.plan_cues(scenes, durs, starts)
                if not (c["kind"] == "bed" and any(abs(c["start"] - float(starts[i])) < 0.01 for i in real_scenes))]
        if not cues:
            print("sound design: no extra cues supported by the narration")
            return assets
        extra = Path(wd) / "synth_sfx.wav"
        used = sfx_synth.build_track(cues, total, extra, Path(wd) / "sfx")
        if used:
            mixed = Path(wd) / "ambience_mixed.wav"
            run(["ffmpeg", "-y", "-i", str(out), "-i", str(extra), "-filter_complex",
                 "[0:a][1:a]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.9[m]",
                 "-map", "[m]", "-ar", "48000", str(mixed)])
            Path(mixed).replace(out)
            kinds = ", ".join(f"{c['type']}@{c['start']:.0f}s" for c in used)
            print(f"sound design: {len(used)} synthesised cues ({kinds})")
    except Exception as exc:
        print(f"sound design skipped ({type(exc).__name__})")
    return assets


def _make_real_ambience(total, out, wd, scenes, durs, starts, audio_plan):
    """Lay in sparse, low-level, license-checked environmental recordings when cues support them."""
    cues, cmd, filters = [], ["ffmpeg", "-y"], []
    maximum = int(cfg().get("audio", {}).get("max_ambience_cues", 3))
    for index, row in enumerate(audio_plan or []):
        asset = row.get("ambience")
        if asset and len(cues) < maximum:
            cues.append((index, asset))
    if not cues:
        run(cmd + ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{total:.3f}", str(out)])
        return []
    labels = []
    for i, (scene_i, asset) in enumerate(cues):
        cmd += ["-stream_loop", "-1", "-i", str(asset["path"])]
        start = max(0, int(float(starts[scene_i]) * 1000))
        duration = max(0.1, float(durs[scene_i]))
        fade = min(0.7, duration / 3)
        filters.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,"
                       f"atrim=duration={duration:.3f},asetpts=PTS-STARTPTS,"
                       f"afade=t=in:st=0:d={fade:.3f},afade=t=out:st={max(0,duration-fade):.3f}:d={fade:.3f},"
                       f"volume=0.12,adelay={start}|{start}[a{i}]")
        labels.append(f"[a{i}]")
    filters.append("".join(labels) + f"amix=inputs={len(labels)}:duration=longest:normalize=0,"
                   f"apad=whole_dur={total:.3f},atrim=duration={total:.3f}[amb]")
    run(cmd + ["-filter_complex", ";".join(filters), "-map", "[amb]", "-ar", "48000", str(out)])
    return [asset for _, asset in cues]

def make_whoosh(out):
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anoisesrc=d=0.9:c=pink:r=44100:a=0.5",
         "-af", "highpass=f=300,lowpass=f=4500,afade=t=in:d=0.4,afade=t=out:st=0.4:d=0.5,aformat=channel_layouts=stereo",
         str(out)])


def make_impact(out):
    """Low cinematic hit for second 0 (sub sweep + dark noise tail)."""
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", "aevalsrc='0.9*sin(2*PI*(75-35*t)*t)*exp(-3*t)':s=44100:d=1.8",
         "-f", "lavfi", "-i", "anoisesrc=d=1.8:c=brown:a=0.5:r=44100",
         "-filter_complex", "[1:a]lowpass=f=900,afade=t=out:st=0:d=1.5[n];[0:a][n]amix=inputs=2:normalize=0,"
                            "aformat=channel_layouts=stereo[o]", "-map", "[o]", str(out)])


def make_riser(out):
    """Create a restrained four-second opening lift from original filtered noise."""
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anoisesrc=d=4:c=pink:r=44100:a=0.28",
         "-af", "highpass=f=220,lowpass=f=9000,afade=t=in:d=2.8,afade=t=out:st=3.2:d=0.8,"
               "aformat=channel_layouts=stereo", str(out)])


def _mix_filter(starts, total):
    """Dialogue-first mix: gentle voice control, key-driven score/ambience ducking and final limiter."""
    audio = cfg().get("audio", {})
    noise_reduction = max(0.0, min(20.0, float(audio.get("voice_noise_reduction_db", 0))))
    noise_filter = f"afftdn=nr={noise_reduction:g}:nf=-50:tn=1," if noise_reduction else ""
    warmth = ("equalizer=f=190:t=q:w=1.2:g=1.5,equalizer=f=3200:t=q:w=1.5:g=1.2,"
              "aecho=0.88:0.90:42|78:0.08|0.04,") if audio.get("voice_warmth", True) else ""
    f = ["[0:a]aresample=48000,aformat=channel_layouts=stereo,highpass=f=75," + noise_filter + warmth +
         "acompressor=threshold=0.12:ratio=2.0:attack=15:release=220,alimiter=limit=0.89,"
         "asplit=3[voice_main][voice_sc_music][voice_sc_amb]",
         f"[1:a]aresample=48000,volume=0.90,afade=t=in:d=2,afade=t=out:st={max(total - 4, 1):.2f}:d=3[music_pre]",
         "[music_pre][voice_sc_music]sidechaincompress=threshold=0.035:ratio=6:attack=45:release=700[music]",
         "[4:a]aresample=48000,volume=0.90[ambience_pre]",
         "[ambience_pre][voice_sc_amb]sidechaincompress=threshold=0.03:ratio=5:attack=60:release=500[ambience]",
         "[3:a]aresample=48000,volume=0.20,adelay=80|80[impact]",
         "[5:a]aresample=48000,volume=0.16,afade=t=in:d=2.8,afade=t=out:st=3.2:d=0.8[opening_riser]"]
    labels = ["[voice_main]", "[music]", "[ambience]", "[impact]", "[opening_riser]"]
    if starts:
        f.append(f"[2:a]asplit={len(starts)}" + "".join(f"[w{i}]" for i in range(len(starts))))
        for i, start in enumerate(starts):
            ms = max(int(float(start) * 1000) - 180, 0)
            f.append(f"[w{i}]aresample=48000,adelay={ms}|{ms},volume=0.20[s{i}]")
            labels.append(f"[s{i}]")
    f.append("".join(labels) + f"amix=inputs={len(labels)}:duration=longest:normalize=0,"
             f"alimiter=limit=0.89,atrim=duration={total:.3f}[mix]")
    return ";".join(f)


def _loudnorm_report(path, target_lufs=-14.0, true_peak=-1.0, lra=10.0):
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
           f"loudnorm=I={target_lufs}:TP={true_peak}:LRA={lra}:print_format=json", "-f", "null", "-"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode:
        raise RuntimeError("audio loudness analysis failed: " + result.stderr[-1000:])
    blocks = re.findall(r"\{\s*\"input_i\".*?\}", result.stderr, re.S)
    if not blocks:
        raise RuntimeError("FFmpeg did not return loudness measurements")
    return json.loads(blocks[-1])


def measure_loudness(path):
    """Measure final-program integrated loudness and true peak for technical review."""
    audio = cfg().get("audio", {})
    return _loudnorm_report(path, audio.get("target_lufs", -14.0),
                            audio.get("true_peak_dbtp", -1.0), audio.get("lra", 10.0))


def audio_quality_review(path, total):
    """Measure final loudness, true peak, long silence and abrupt one-second RMS changes."""
    audio = cfg().get("audio", {})
    report = _loudnorm_report(path, audio.get("target_lufs", -14.0),
                              audio.get("true_peak_dbtp", -1.0), audio.get("lra", 10.0))
    # One-second windows find gross dropouts/jumps without retaining decoded audio.
    filter_ = ("silencedetect=noise=-55dB:d=1.2,asetnsamples=n=48000:p=1,"
              "astats=metadata=1:reset=1,"
              "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-")
    result = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn",
                             "-af", filter_, "-f", "null", "-"],
                            capture_output=True, text=True, timeout=1800)
    if result.returncode:
        raise RuntimeError("audio dynamics review failed: " + result.stderr[-500:])
    diagnostic = result.stdout + "\n" + result.stderr
    silence_starts = [float(value) for value in re.findall(r"silence_start:\s*([0-9.]+)", diagnostic)]
    silence_ends = [float(value) for value in re.findall(r"silence_end:\s*([0-9.]+)", diagnostic)]
    silence_events, end_index = [], 0
    for start in silence_starts:
        while end_index < len(silence_ends) and silence_ends[end_index] < start:
            end_index += 1
        end = silence_ends[end_index] if end_index < len(silence_ends) else float(total)
        if end - start >= 1.2:
            silence_events.append({"start_seconds": round(start, 2), "duration_seconds": round(end - start, 2)})
        end_index += int(end_index < len(silence_ends))
    levels = []
    for value in re.findall(r"lavfi\.astats\.Overall\.RMS_level=(-?(?:inf|[0-9.]+))", diagnostic):
        if value.lower() not in ("-inf", "inf"):
            levels.append(float(value))
    jumps = []
    for i, (before, after) in enumerate(zip(levels, levels[1:])):
        if abs(after - before) >= 18.0 and max(before, after) > -48:
            jumps.append({"window_seconds": i, "change_db": round(after - before, 1)})
    report.update({"silence_events": silence_events, "rms_jump_events": jumps,
                   "rms_window_count": len(levels),
                   "voice_clarity_protection": "high-pass, gentle compression, limiter and voice-keyed score/ambience ducking"})
    return report


def music_quality_review(path, minimum_phone_band_db=None, mixed_path=None, voice_path=None):
    """Check phone-band audibility and a dialogue-safe score level before mastering."""
    path = Path(path)
    if minimum_phone_band_db is None:
        minimum_phone_band_db = cfg().get("audio", {}).get("min_phone_band_db", -38.0)
    if not path.is_file() or path.stat().st_size < 4096:
        return {"ok": False, "reason": "music track missing or empty"}

    def mean_level(source, filters=""):
        audio_filter = (filters + "," if filters else "") + "volumedetect"
        result = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(source),
                                 "-af", audio_filter, "-f", "null", "-"],
                                capture_output=True, text=True, timeout=600)
        if result.returncode:
            return None
        match = re.search(r"mean_volume:\s*(-?[0-9.]+) dB", result.stderr)
        return float(match.group(1)) if match else None

    level = mean_level(path, "highpass=f=180,lowpass=f=8000")
    if level is None:
        return {"ok": False, "reason": "music band analysis failed or unavailable"}
    report = {"ok": level >= float(minimum_phone_band_db), "phone_band_mean_db": level,
              "minimum_phone_band_db": float(minimum_phone_band_db)}
    if mixed_path is not None or voice_path is not None:
        if mixed_path is None or voice_path is None or not Path(mixed_path).is_file() or not Path(voice_path).is_file():
            return {**report, "ok": False, "reason": "final mix or normalized narration stem missing"}
        voice_level = mean_level(voice_path)
        mix_level = mean_level(mixed_path)
        if voice_level is None or mix_level is None:
            return {**report, "ok": False, "reason": "normalized stem or final mix balance unavailable"}
        relative = level - voice_level
        voice_target = float(cfg().get("audio", {}).get("voice_stem_lufs", -18.0))
        music_target = voice_target - float(cfg().get("audio", {}).get("music_voice_offset_db", 12.0))
        balanced = -36.0 <= relative <= -6.0 and mix_level >= voice_level - 8.0
        report.update({"ok": report["ok"] and balanced, "voice_mean_db": voice_level,
                       "voice_target_lufs": voice_target, "music_target_lufs": music_target,
                       "mix_mean_db": mix_level, "music_to_voice_db": round(relative, 2),
                       "dialogue_balance_ok": balanced})
    return report


def _normalize_file(source, out, target_lufs=-14.0, true_peak=-1.0, lra=10.0):
    measured = _loudnorm_report(source, target_lufs, true_peak, lra)
    values = {key: float(measured[key]) for key in
              ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}
    filter_ = (f"loudnorm=I={target_lufs}:TP={true_peak}:LRA={lra}:"
               f"measured_I={values['input_i']}:measured_TP={values['input_tp']}:"
               f"measured_LRA={values['input_lra']}:measured_thresh={values['input_thresh']}:"
               f"offset={values['target_offset']}:linear=true:print_format=summary")
    run(["ffmpeg", "-y", "-i", str(source), "-af", filter_, "-ar", "48000", str(out)])
    final_report = _loudnorm_report(out, target_lufs, true_peak, lra)
    try:
        missed_target = abs(float(final_report["input_i"]) - float(target_lufs)) > 1.0
        peak_over = float(final_report["input_tp"]) > float(true_peak) + 0.2
    except (KeyError, TypeError, ValueError):
        missed_target, peak_over = True, True
    if missed_target or peak_over:
        retry = Path(out).with_name(Path(out).stem + "_dynamic.wav")
        run(["ffmpeg", "-y", "-i", str(out), "-af",
             f"loudnorm=I={target_lufs}:TP={true_peak}:LRA={lra}:linear=false:print_format=summary",
             "-ar", "48000", str(retry)])
        Path(retry).replace(out)
        final_report = _loudnorm_report(out, target_lufs, true_peak, lra)
    return final_report


def _dhash(gray_9x8):
    if len(gray_9x8) != 72:
        raise ValueError("a 9x8 grayscale frame is required")
    value = 0
    for y in range(8):
        row = gray_9x8[y * 9:(y + 1) * 9]
        for x in range(8):
            value = (value << 1) | int(row[x] > row[x + 1])
    return value


def visual_review(path, sample_interval=5):
    """Sample the full timeline and detect sustained black/frozen intervals and repeated images."""
    analysis = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vf",
                              "blackdetect=d=1.0:pix_th=0.10:pic_th=0.98,freezedetect=n=-60dB:d=4",
                              "-an", "-f", "null", "-"],
                             capture_output=True, text=True, timeout=1800)
    if analysis.returncode:
        raise RuntimeError("black/freeze review failed: " + analysis.stderr[-500:])
    diagnostics = analysis.stderr
    black_intervals = []
    for match in re.finditer(r"black_start:([0-9.]+).*?black_end:([0-9.]+).*?black_duration:([0-9.]+)",
                             diagnostics):
        black_intervals.append({"start_seconds": round(float(match.group(1)), 2),
                                "end_seconds": round(float(match.group(2)), 2),
                                "duration_seconds": round(float(match.group(3)), 2)})
    freeze_starts = [float(value) for value in re.findall(
        r"lavfi\.freezedetect\.freeze_start:\s*([0-9.]+)", diagnostics)]
    freeze_ends = [float(value) for value in re.findall(
        r"lavfi\.freezedetect\.freeze_end:\s*([0-9.]+)", diagnostics)]
    freeze_durations = [float(value) for value in re.findall(
        r"lavfi\.freezedetect\.freeze_duration:\s*([0-9.]+)", diagnostics)]
    frozen_intervals, end_index = [], 0
    for index, start in enumerate(freeze_starts):
        while end_index < len(freeze_ends) and freeze_ends[end_index] < start:
            end_index += 1
        end = freeze_ends[end_index] if end_index < len(freeze_ends) else None
        duration = ((end - start) if end is not None else
                    freeze_durations[index] if index < len(freeze_durations) else None)
        if duration is not None and duration >= 4:
            frozen_intervals.append({"start_seconds": round(start, 2),
                                     "end_seconds": round(start + duration, 2),
                                     "duration_seconds": round(duration, 2)})
        end_index += int(end is not None)
    result = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf",
                             f"fps=1/{int(sample_interval)},scale=9:8:flags=area,format=gray",
                             "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                            capture_output=True, timeout=1800)
    if result.returncode:
        raise RuntimeError("frame sampling failed: " + result.stderr.decode("utf-8", "replace")[-500:])
    raw = result.stdout
    frames = [raw[index:index + 72] for index in range(0, len(raw) - 71, 72)]
    hashes = [_dhash(frame) for frame in frames]
    repeats = []
    for i, current in enumerate(hashes):
        for j in range(i + 3, len(hashes)):
            distance = (current ^ hashes[j]).bit_count()
            if distance <= 1:
                repeats.append({"first_seconds": i * sample_interval,
                                "again_seconds": j * sample_interval,
                                "hamming_distance": distance})
    means = [sum(frame) / len(frame) for frame in frames]
    return {"sample_interval_seconds": sample_interval, "sample_count": len(frames),
            "near_duplicate_pairs": repeats, "dark_samples": sum(mean < 7 for mean in means),
            "black_intervals": black_intervals, "frozen_intervals": frozen_intervals,
            "mean_luma_0_255": round(sum(means) / len(means), 2) if means else None}


def normalize_mix_stems(voice, music, wd):
    """Normalize dialogue and score to fixed integrated loudness before mixing."""
    wd = Path(wd)
    wd.mkdir(parents=True, exist_ok=True)
    audio = cfg().get("audio", {})
    voice_target = float(audio.get("voice_stem_lufs", -18.0))
    music_offset = float(audio.get("music_voice_offset_db", 12.0))
    music_target = voice_target - music_offset
    true_peak = float(audio.get("true_peak_dbtp", -1.0))
    lra = float(audio.get("lra", 10.0))
    voice_out, music_out = wd / "voice_normalized.wav", wd / "music_normalized.wav"
    voice_report = _normalize_file(voice, voice_out, voice_target, true_peak, lra)
    music_report = _normalize_file(music, music_out, music_target, true_peak, lra)
    levels = {"voice_target_lufs": voice_target, "music_target_lufs": music_target,
              "music_below_voice_db": music_offset,
              "voice_measured_lufs": float(voice_report["input_i"]),
              "music_measured_lufs": float(music_report["input_i"])}
    return voice_out, music_out, levels


def mix_audio(voice, music, whoosh, impact, starts, total, out, ambience=None, riser=None):
    """Normalize dialogue and score, then mix with voice-keyed ducking and mastering."""
    out = Path(out)
    voice_norm, music_norm, stem_levels = normalize_mix_stems(voice, music, out.parent)
    raw = out.with_name(out.stem + "_premix.wav")
    graph = _mix_filter(starts, total)
    ambience = ambience or out.with_name("ambience.wav")
    riser = riser or out.with_name("riser.wav")
    run(["ffmpeg", "-y", "-i", str(voice_norm), "-i", str(music_norm), "-i", str(whoosh),
         "-i", str(impact), "-i", str(ambience), "-i", str(riser),
         "-filter_complex", graph, "-map", "[mix]", "-t", f"{total:.2f}", "-ar", "48000", str(raw)])
    audio = cfg().get("audio", {})
    report = _normalize_file(raw, out, audio.get("target_lufs", -14.0),
                             audio.get("true_peak_dbtp", -1.0), audio.get("lra", 10.0))
    report["stem_normalization"] = stem_levels
    return report


def _source_label(asset):
    """No on-screen source or "illustrative" tags: the picture stays clean.

    Credits and the AI-illustration disclosure are in the video description, and YouTube's synthetic-media
    flag is controlled by `synthetic_disclosure` in config.yaml.
    """
    return ""


def flow_windows(scenes, durs):
    """[(png, start, end, x, y)] - one PNG per stage of a cause -> effect diagram, shown in turn."""
    out, t0 = [], 0.0
    for i, (sc, d) in enumerate(zip(scenes, durs)):
        ex = sc.get("explain") if isinstance(sc.get("explain"), dict) else {}
        pngs = [p for p in (ex.get("flow") or []) if Path(p).is_file()]
        if len(pngs) >= 2:
            begin, end = t0 + (5.6 if i == 0 else 3.9), t0 + d - 0.4
            if end - begin >= 2.0 * len(pngs):
                from .diagram import size_for
                x = (1920 - size_for(len(pngs))[0]) // 2
                step = (end - begin) / len(pngs)
                for k, png in enumerate(pngs):
                    out.append((png, begin + step * k, end if k == len(pngs) - 1 else begin + step * (k + 1), x, 70))
        t0 += d
    return out


def map_windows(scenes, durs):
    """[(png, start, end)] for location maps, one per scene that has one (never during the hook)."""
    out, t0 = [], 0.0
    for i, (sc, d) in enumerate(zip(scenes, durs)):
        ex = sc.get("explain") if isinstance(sc.get("explain"), dict) else {}
        png = ex.get("map_png")
        if png and Path(png).is_file():
            start = max(t0 + 0.8, 5.6 if i == 0 else 0)
            end = min(t0 + d - 0.3, start + MAP_SECONDS)
            if end - start >= 2.5:
                out.append((str(png), start, end, 1240, 150))
        t0 += d
    return out


def route_windows(scenes, durs, maps):
    """[(png, start, end, (x0, x1), (y0, y1))]: the vehicle icon glides along the route arrow of each route map,
    starting half a second after the map appears and arriving before it goes."""
    out = []
    for png, a, b, mx, my in maps:
        for i, sc in enumerate(scenes):
            ex = sc.get("explain") if isinstance(sc.get("explain"), dict) else {}
            anim = ex.get("route_anim")
            if anim and ex.get("map_png") == png and Path(str(anim["png"])).is_file():
                (x0, y0), (x1, y1) = anim["from"], anim["to"]
                out.append((str(anim["png"]), a + 0.5, b, (mx + x0 - 28, mx + x1 - 28), (my + y0 - 28, my + y1 - 28)))
    return out


def resource_note(label, wd="."):
    """One log line with free memory and disk, so a killed runner can be diagnosed from the log. Never raises."""
    try:
        import shutil
        mem = {}
        for row in Path("/proc/meminfo").read_text().splitlines()[:6]:
            key, _, rest = row.partition(":")
            mem[key] = int(rest.split()[0]) // 1024
        disk = shutil.disk_usage(str(wd))
        print(f"resources [{label}]: memory free {mem.get('MemAvailable', '?')} of {mem.get('MemTotal', '?')} MB, "
              f"disk free {disk.free // 2**20} MB", flush=True)
    except Exception:
        pass


SLIDE_PIXELS, SLIDE_SECONDS = 70, 0.45


def overlay_graph(windows, glass=True, first_input=2):
    """ffmpeg filter graph + input args that lay every PNG window over the video (input 0), then burn subs.ass.
    Panels (files named panel_*) slide in from the right and sit on a frosted-glass blur of the footage behind them
    (blurred copy of that region, masked by the card's own shape); maps and evidence fade in plainly."""
    from PIL import Image as _Image
    parts, last, inputs = [], "0:v", []
    for k, win in enumerate(windows):
        png, a, b, ox, oy = win[:5]
        anim = win[5] if len(win) > 5 and isinstance(win[5], dict) else None
        i = k + first_input                  # assemble(): input 0 = shots, 1 = mix.wav, PNGs follow
        inputs += ["-loop", "1", "-i", png]
        if anim:                             # reusable animation from motion.py (fade, scale, pulse, rotate, draw, path ...)
            from . import motion
            size = _Image.open(png).size
            kw = {key: v for key, v in anim.items() if key != "kind"}
            more, last = motion.overlay(anim["kind"], k, i, last, a, b, ox, oy, size=size, **kw)
            parts += more
            continue
        fade = f"fade=t=in:st={a:.2f}:d=0.3:alpha=1,fade=t=out:st={b - 0.3:.2f}:d=0.3:alpha=1"
        enable = f"enable='between(t,{a:.2f},{b:.2f})'"
        if Path(png).name.startswith("ricon_"):
            # vehicle glides from the route start to its end (smooth start/stop), then stays at the destination
            (x0, x1), (y0, y1) = ox, oy
            p = f"clip((t-{a:.2f})/{min(4.5, max(1.5, b - a - 1.0)):.2f},0,1)"
            e = f"({p}*{p}*(3-2*{p}))"
            parts += [f"[{i}:v]format=rgba,{fade}[m{k}]",
                      f"[{last}][m{k}]overlay=x='{x0}+({x1}-{x0})*{e}':y='{y0}+({y1}-{y0})*{e}':{enable}[v{k}]"]
        elif Path(png).name.startswith("chip_"):
            # pops in from above with a damped bounce, holds, fades out; sits on a soft blur of the footage when glass
            dt = f"(t-{a:.2f})"
            y = f"'{oy}-150*exp(-6*{dt})*abs(cos(10*{dt}))'"
            parts += [f"[{i}:v]format=rgba,{fade}[m{k}]",
                      f"[{last}][m{k}]overlay=x={ox}:y={y}:{enable}[v{k}]"]
        elif glass and Path(png).name.startswith("panel_"):
            w, h = _Image.open(png).size
            draw = ""
            if re.search(r"_(line|pie)\.png$", Path(png).name):      # charts draw themselves left to right after sliding in
                p0 = a + SLIDE_SECONDS
                draw = (f",geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='if(lt(X,W*max(0,min(1,(T-{p0:.2f})/1.8))),alpha(X,Y),0)'")
            later_stage = bool(re.search(r"_[1-9]\.png$", Path(png).name))      # stage 2+ replaces stage 1 in place
            x = str(ox) if later_stage else f"'{ox}+{SLIDE_PIXELS}*max(0,1-(t-{a:.2f})/{SLIDE_SECONDS})'"
            parts += [f"[{last}]split=2[b{k}][c{k}]",
                      f"[{i}:v]format=rgba{draw},split=2[p{k}][q{k}]",
                      f"[q{k}]alphaextract,lut=y='if(gt(val,190),255,0)'[mk{k}]",
                      f"[c{k}]crop={w}:{h}:{ox}:{oy},boxblur=22:4,format=rgba[bl{k}]",
                      f"[bl{k}][mk{k}]alphamerge,{fade}[g{k}]",
                      f"[p{k}]{fade}[m{k}]",
                      f"[b{k}][g{k}]overlay=x={x}:y={oy}:{enable}[t{k}]",
                      f"[t{k}][m{k}]overlay=x={x}:y={oy}:{enable}[v{k}]"]
        else:
            parts += [f"[{i}:v]format=rgba,{fade}[m{k}]",
                      f"[{last}][m{k}]overlay={ox}:{oy}:{enable}[v{k}]"]
        last = f"v{k}"
    parts.append(f"[{last}]subtitles=subs.ass[vout]")
    return ";".join(parts), inputs


def assemble(scenes, durs, plans, assets_by_scene, voice, wd, out, hook_text="", shot_decisions=None, category=""):
    """Render every shot and mix sound design; no text is burned onto the footage."""
    wd = Path(wd)
    shots, n, clock = [], 0, 0.0
    shot_labels = []
    shot_decisions = shot_decisions or [[] for _ in scenes]
    for scene_i, (scene, plan, assets) in enumerate(zip(scenes, plans, assets_by_scene)):
        decisions = shot_decisions[scene_i] if scene_i < len(shot_decisions) else []
        for shot_i, (l, a) in enumerate(zip(plan, assets)):
            o = wd / f"shot{n:04d}.mp4"
            if not _shot_is_complete(o, l):
                decision = decisions[shot_i] if shot_i < len(decisions) else {}
                if not isinstance(decision, dict):
                    decision = {}
                visual_plan = scene.get("visual_plan")
                camera_movement = (visual_plan.get("camera_movement")
                                   if isinstance(visual_plan, dict) else None)
                st = style_for(category)
                fx = {"grain": st["grain"], "color": st["color"],
                      "fade_in": st["fade_in"] if shot_i == 0 and scene_i > 0 else 0.0,
                      "fade_out": st["fade_out"] if shot_i == len(plan) - 1 and scene_i < len(scenes) - 1 else 0.0}
                render_shot(a, l, o, n, punch=clock < 10.0, post=fx,
                            emotion=scene.get("emotion", ""),
                            movement=decision.get("movement") or moves_for(category)[n % 4],
                            camera_movement=camera_movement)
            shots.append(o)
            shot_labels.append((clock, clock + l, _source_label(a)))
            clock += l
            n += 1
    (wd / "shots.txt").write_text("".join(f"file '{s.name}'\n" for s in shots))
    total = sum(durs)
    starts, t = [], 0.0
    for d in durs:
        starts.append(t)
        t += d
    make_ass(scenes, durs, wd / "subs.ass", hook_text, shot_labels=shot_labels)
    audio_cfg = cfg().get("audio", {})
    audio_director_instance = audio_director.AudioDirector(
        Path(__file__).resolve().parent.parent, wd, audio_cfg)
    audio_plan = audio_director_instance.plan(scenes, durs)
    make_music(total, wd / "music.wav", wd, scenes=scenes, durs=durs, audio_plan=audio_plan)
    make_ambience(total, wd / "ambience.wav", wd, scenes, durs, starts, audio_plan)
    make_whoosh(wd / "whoosh.wav")
    make_impact(wd / "impact.wav")
    make_riser(wd / "riser.wav")
    whoosh_cues = director.sound_cues(scenes, starts, audio_cfg.get("scene_whoosh_max", 3))
    resource_note("before audio mix", wd)
    mix_report = mix_audio(voice, wd / "music.wav", wd / "whoosh.wav", wd / "impact.wav",
                          whoosh_cues, total, wd / "mix.wav", ambience=wd / "ambience.wav",
                          riser=wd / "riser.wav")
    stem_levels = mix_report.get("stem_normalization", {}) if isinstance(mix_report, dict) else {}
    audio_report = {"stem_normalization": stem_levels,
                    "scene_plan": [{"profile": row["profile"], "key_information": row["key_information"],
                                    "music_asset": row["music"].get("title") if row["music"] else "generated synth",
                                    "ambience_profile": row["ambience_profile"],
                                    "ambience_asset": row["ambience"].get("title") if row["ambience"] else None}
                                   for row in audio_plan],
                    "assets": audio_director_instance.credits(audio_plan),
                    "diagnostics": audio_director_instance.diagnostics}
    (wd / "audio_report.json").write_text(json.dumps(audio_report, ensure_ascii=False, indent=2), encoding="utf-8")
    base = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "shots.txt", "-i", "mix.wav", "-map", "0:v", "-map", "1:a"]
    tail = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
            "-r", str(FPS), "-fps_mode", "cfr",      # constant 30 fps: concat of mixed-rate clips drifted to ~29.6
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-t", f"{total:.2f}", str(out)]
    resource_note("before final render", wd)
    if (cfg().get("video") or {}).get("burn_subtitles", True):
        base_maps = map_windows(scenes, durs)[:6]
        maps = (base_maps + route_windows(scenes, durs, base_maps) + evidence_windows(scenes, durs)[:2]
                + panel_windows(scenes, durs)[:12] + flow_windows(scenes, durs) + chip_windows(scenes, durs)[:14])[:34]
        try:                                   # captions with word highlight + all explainers, burned into the picture
            if maps:
                failure = None
                for glass in (True, False):               # frosted-glass panels first, plain overlays if ffmpeg objects
                    try:
                        graph, inputs = overlay_graph(maps, glass)
                        cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "shots.txt", "-i", "mix.wav", *inputs,
                               "-filter_complex", graph, "-map", "[vout]", "-map", "1:a"] + tail
                        run(cmd, cwd=wd)
                        failure = None
                        break
                    except Exception as exc:
                        failure = exc
                        print(f"overlay render ({'glass' if glass else 'plain'}) failed ({type(exc).__name__})", flush=True)
                if failure is not None:
                    raise failure
            else:
                run(base + ["-vf", "subtitles=subs.ass"] + tail, cwd=wd)
            return starts
        except Exception as exc:               # never lose the video over the text layer
            print(f"burned subtitles failed ({type(exc).__name__}); rendering without them", flush=True)
    run(base + tail, cwd=wd)
    return starts

