import os
import re
import subprocess
import textwrap
import tempfile
from pathlib import Path


def _moment_score(scene, index, last_index):
    text = str(scene.get("narration", "")).lower()
    emotion = str(scene.get("emotion", "")).lower()
    if index == last_index or len(text.split()) < 20:
        return -1
    score = 0
    for marker in ("?", "but ", "yet ", "until ", "instead ", "vanished", "discovered", "survived",
                   "mystery", "secret", "impossible", "hidden", "why ", "how "):
        score += text.count(marker)
    score += 2 * any(k in emotion for k in ("suspense", "urgent", "wonder", "tense", "mystery"))
    score += min(len(re.findall(r"\b\d{2,}\b", text)), 3)
    if any(k in text for k in ("the answer was", "we finally know", "the mystery was solved")):
        score -= 8
    return score


def choose_moment(scenes, starts, durs, max_seconds):
    """Pick a high-curiosity non-final scene from anywhere in the documentary."""
    if not scenes or len(scenes) != len(starts) or len(scenes) != len(durs):
        raise ValueError("scene timing does not match the documentary")
    last_start = starts[-1]
    candidates = [( _moment_score(scene, i, len(scenes) - 1), i)
                  for i, scene in enumerate(scenes[:-1])]
    score, index = max(candidates, default=(-1, 0))
    if score < 0:
        index = max(0, len(scenes) // 2 - 1)
    start = float(starts[index])
    scene_end = float(starts[index] + durs[index])
    # Center on the selected scene and keep the ending out of the clip.
    clip_start = max(start, start + (float(durs[index]) - max_seconds) / 2)
    clip_end = min(clip_start + max_seconds, last_start)
    if clip_end - clip_start < 15:
        clip_start = max(0.0, min(start, last_start - max_seconds))
        clip_end = min(clip_start + max_seconds, last_start)
    duration = max(1.0, clip_end - clip_start)
    return clip_start, duration, index


def short_hook_text(narration, max_words=5):
    """Derive a truthful Short hook from its spoken scene; never add a new claim."""
    words = re.findall(r"[A-Za-z0-9'-]+", str(narration))
    return " ".join(words[:max(1, int(max_words))]).upper()


CROP_FRACTION = 0.74          # square window = 74% of the source height: stays above the burned-in subtitles
HIGHLIGHT_COLOUR = "&H0AD6FF&"  # amber-yellow (BGR)
EMPHASIS = {"never", "secret", "hidden", "killed", "died", "dead", "warned", "ignored", "lie", "lied", "truth",
            "mystery", "impossible", "disaster", "collapsed", "vanished", "betrayed", "forbidden", "unknown"}
STOP = {"the", "and", "that", "this", "with", "from", "were", "have", "had", "was", "for", "but", "not", "his", "her",
        "its", "they", "their", "which", "into", "than", "then", "when", "what", "will", "would", "could", "there"}


def is_keyword(word):
    """Numbers, emphasis words and long distinctive words are worth colouring; common words never are."""
    bare = re.sub(r"[^A-Za-z0-9']", "", word)
    low = bare.lower()
    if not bare or low in STOP:
        return False
    return bool(re.search(r"\d", bare)) or low in EMPHASIS or len(bare) >= 9


def _ass_time(t):
    t = max(0.0, t)
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def short_subtitles(cues, path, per_group=4, max_highlights=2):
    """ASS file for the black band under the picture: 3-4 word phrases, key words in amber. `cues` is
    [(start, end, text)] already shifted to the Short's own clock. Returns the number of phrases written."""
    head = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\n\n[V4+ Styles]\n"
            "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,"
            "StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n"
            "Style: Main,DejaVu Sans,70,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,5,2,8,50,50,1565,1\n\n"
            "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n")
    lines = []
    for a, b, text in cues:
        words = str(text).replace("\n", " ").split()
        groups = [words[i:i + per_group] for i in range(0, len(words), per_group)]
        if not groups or b <= a:
            continue
        step = (b - a) / len(groups)
        for k, group in enumerate(groups):
            used, parts = 0, []
            for w in group:
                safe = w.replace("{", "(").replace("}", ")").replace("\\", "")
                if is_keyword(w) and used < max_highlights:
                    used += 1
                    parts.append("{\\c" + HIGHLIGHT_COLOUR + "}" + safe.upper() + "{\\c&HFFFFFF&}")
                else:
                    parts.append(safe.upper())
            lines.append(f"Dialogue: 0,{_ass_time(a + step * k)},{_ass_time(a + step * (k + 1))},Main,,0,0,0,,"
                         + "{\\fad(60,60)}" + " ".join(parts))
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


def smart_crop_x(frame_path, fraction=CROP_FRACTION):
    """Where the square window should start horizontally (0 = left edge, 1 = right edge): the position
    with the most detail, so the subject stays in the middle of the square. 0.5 if it cannot tell."""
    try:
        from PIL import Image, ImageFilter, ImageStat
        im = Image.open(frame_path).convert("L")
        im = im.resize((320, round(320 * im.height / im.width)))
        edges = im.filter(ImageFilter.FIND_EDGES)
        w, h = edges.size
        win = max(1, round(h * fraction))
        if win >= w:
            return 0.5
        cols = [ImageStat.Stat(edges.crop((x, 0, x + 1, h))).sum[0] for x in range(w)]
        best, best_x = -1.0, (w - win) // 2
        for x in range(0, w - win + 1):
            score = sum(cols[x:x + win])
            centre_bias = 1.0 - 0.25 * abs((x + win / 2) - w / 2) / (w / 2)     # prefer central windows when close
            if score * centre_bias > best:
                best, best_x = score * centre_bias, x
        return round(best_x / (w - win), 3)
    except Exception:
        return 0.5


def short_metadata(title, narration, tags, video_url):
    """(title, description, tags) for the Short: the spoken moment first, a link to the full film, hashtags."""
    moment = " ".join(str(narration or "").split())
    sentence = re.split(r"(?<=[.!?])\s+", moment)[0][:160] if moment else ""
    hashtags = ["#Shorts"]
    for tag in tags or []:
        word = re.sub(r"[^A-Za-z0-9]", "", str(tag))
        if 3 <= len(word) <= 24 and f"#{word}".lower() not in {h.lower() for h in hashtags}:
            hashtags.append(f"#{word}")
        if len(hashtags) >= 5:
            break
    if "#documentary" not in {h.lower() for h in hashtags}:
        hashtags.append("#documentary")
    description = "\n".join(x for x in (f"▶ Watch the full documentary: {video_url}", sentence,
                                         "The story continues in the full video.", "", " ".join(hashtags)) if x is not None)
    keywords = [str(t) for t in (tags or []) if str(t).strip()][:12] + ["shorts"]
    return f"{str(title)[:80]} #Shorts", description[:4900], keywords


def make_short(final, start, secs, out, hook_text="", cues=None, clean=False):
    """9:16 canvas (1080x1920): black bars, the picture as a 1080x1080 square in the middle (cropped around the
    subject), a gold cinematic border, keyword-highlighted captions in the lower band, a hook for the first
    3 seconds, a progress bar, soft fades at both ends (so a loop looks intentional) and enhanced voice."""
    start, secs = max(0.0, float(start)), max(1.0, float(secs))
    hook = str(hook_text or "").upper().strip()
    hook_path = ass_path = frame_path = None
    hook_filter = subs_filter = ""
    xfrac = 0.5
    try:
        frame_path = Path(out).resolve().with_name(Path(out).stem + "_crop.jpg")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start + secs / 3:.3f}", "-i", str(final),
                        "-frames:v", "1", str(frame_path)], capture_output=True, text=True, timeout=60)
        xfrac = smart_crop_x(frame_path)
    except Exception:
        xfrac = 0.5
    if hook:
        rows = textwrap.wrap(hook, width=22, break_long_words=True, break_on_hyphens=False) or [hook]
        longest = max(map(len, rows))
        font_size = 78 if longest <= 14 else 64 if longest <= 18 else max(36, 52 - max(0, len(rows) - 2) * 3)
        fd, hook_name = tempfile.mkstemp(prefix="short-hook-", suffix=".txt",
                                         dir=str(Path(out).resolve().parent))
        hook_path = Path(hook_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(rows))
        filter_path = hook_path.as_posix().replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
        hook_filter = (f",drawtext=font='DejaVu Sans':textfile='{filter_path}':expansion=none:"
                       f"fontsize={font_size}:fontcolor=white:borderw=5:bordercolor=black:"
                       "box=1:boxcolor=black@0.52:boxborderw=18:line_spacing=8:"
                       "x=(w-text_w)/2:y=170:enable='lt(t,3)'")
    if cues:
        fd, ass_name = tempfile.mkstemp(prefix="short-subs-", suffix=".ass", dir=str(Path(out).resolve().parent))
        os.close(fd)
        ass_path = Path(ass_name)
        if short_subtitles(cues, ass_path):
            sub_path = ass_path.as_posix().replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
            subs_filter = f",subtitles='{sub_path}'"
    side = f"{CROP_FRACTION}"
    steps = 36                                             # progress bar as timed boxes: no extra video sources
    bar = "".join(f",drawbox=x={k * 30}:y=1880:w=30:h=12:color=0xFFD60A:t=fill:enable='gte(t,{secs * k / steps:.3f})'"
                  for k in range(steps))
    if clean:
        # Source has no burned-in text, so a smart square crop around the subject is safe and fills the frame.
        picture = (f"[0:v]crop=w='ih*{side}':h='ih*{side}':x='(iw-ih*{side})*{xfrac}':y='ih*0.03',"
                   "scale=1080:1080:flags=lanczos,setsar=1,pad=1080:1920:0:420:black,")
    else:
        # Source has place names/dates/subtitles burned in: keep the whole frame (blurred fill) so nothing is cut.
        picture = ("[0:v]split=2[a][b];"
                   "[a]scale=1080:1080:force_original_aspect_ratio=increase,crop=1080:1080,boxblur=28:4,"
                   "eq=brightness=-0.18[bgv];"
                   "[b]scale=1080:-2:flags=lanczos,setsar=1[fg];"
                   "[bgv][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,pad=1080:1920:0:420:black,")
    fc = (picture +
          "drawbox=x=0:y=420:w=1080:h=1080:color=0xFFD60A@0.95:t=7,"
          "drawbox=x=14:y=434:w=1052:h=1052:color=white@0.55:t=2"
          f"{hook_filter}{subs_filter},"
          f"drawtext=font='DejaVu Sans':text='WATCH THE FULL DOCUMENTARY':fontsize=42:fontcolor=white:"
          f"borderw=3:bordercolor=black:x=(w-text_w)/2:y=1790:enable='gte(t,{max(0, secs - 5):.2f})'"
          f"{bar},"
          f"fade=t=in:st=0:d=0.3,fade=t=out:st={max(secs - 0.4, 0):.3f}:d=0.4[v]")
    audio = ("highpass=f=70,lowpass=f=14000,acompressor=threshold=-20dB:ratio=3:attack=15:release=200,"
             "loudnorm=I=-14:TP=-1.5:LRA=9,"
             f"afade=t=in:st=0:d=0.2,afade=t=out:st={max(secs - 0.6, 0):.3f}:d=0.5")
    try:
        r = subprocess.run(["ffmpeg", "-y", "-ss", f"{start:.3f}", "-t", f"{secs:.3f}", "-i", str(final),
                            "-filter_complex", fc, "-map", "[v]", "-map", "0:a",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", "30",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-ar", "44100",
                            "-af", audio, "-t", f"{secs:.3f}", "-movflags", "+faststart", str(out)],
                           capture_output=True, text=True, timeout=900)
        if r.returncode:
            raise RuntimeError(r.stderr[-1200:])
    finally:
        for temp in (hook_path, ass_path, frame_path):
            if temp:
                Path(temp).unlink(missing_ok=True)


def clean_clip(wd, start, secs, out):
    """Cut the Short's window from the film's *clean* shots and final mix (before any text was burned in).
    False when those working files are not available (e.g. a resumed job); the caller then uses the final video."""
    wd = Path(wd)
    if not (wd / "shots.txt").is_file() or not (wd / "mix.wav").is_file():
        return False
    try:
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{max(0.0, start):.3f}",
                            "-f", "concat", "-safe", "0", "-i", "shots.txt",
                            "-ss", f"{max(0.0, start):.3f}", "-i", "mix.wav", "-t", f"{secs:.3f}",
                            "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                            "-r", "30", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(Path(out).resolve())],
                           cwd=str(wd), capture_output=True, text=True, timeout=900)
        return r.returncode == 0 and Path(out).is_file() and Path(out).stat().st_size > 50_000
    except Exception as exc:
        print("clean Short source unavailable:", type(exc).__name__)
        return False
