"""Fully automatic ambience beds and sound effects, generated from scratch with FFmpeg.

Nothing here is downloaded: every sound is original, synthesised from filtered noise and tones,
so there is no licence, attribution or Content ID question. The planner reads each scene's words,
picks only cues the narration actually supports, and the mixer places them at the right second.
Real recordings found elsewhere still take priority (see edit.make_ambience).
"""
import re
import subprocess
from pathlib import Path

# ---- what each sound is: (lavfi source, audio filters). {d} = duration in seconds. ----
BEDS = {
    "wind": ("anoisesrc=d={d}:c=pink:r=44100:a=0.55",
             "highpass=f=70,lowpass=f=1100,tremolo=f=0.13:d=0.55"),
    "rain": ("anoisesrc=d={d}:c=white:r=44100:a=0.30",
             "highpass=f=1400,lowpass=f=9000,tremolo=f=0.4:d=0.15"),
    "ocean": ("anoisesrc=d={d}:c=brown:r=44100:a=0.9",
              "lowpass=f=700,tremolo=f=0.11:d=0.85"),
    "underwater": ("anoisesrc=d={d}:c=brown:r=44100:a=0.7",
                   "lowpass=f=240,tremolo=f=0.1:d=0.35"),
    "fire": ("anoisesrc=d={d}:c=white:r=44100:a=0.22",
             "highpass=f=2800,tremolo=f=8:d=0.95,lowpass=f=9000"),
    "space": ("aevalsrc='0.35*sin(2*PI*55*t)+0.25*sin(2*PI*82.6*t)+0.18*sin(2*PI*110.4*t)':s=44100:d={d}",
              "lowpass=f=420,tremolo=f=0.1:d=0.45"),
    "machine": ("aevalsrc='0.3*sin(2*PI*50*t)+0.2*sin(2*PI*100.5*t)+0.1*sin(2*PI*151*t)':s=44100:d={d}",
                "lowpass=f=700,tremolo=f=11:d=0.25"),
    "crowd": ("anoisesrc=d={d}:c=pink:r=44100:a=0.45",
              "highpass=f=250,lowpass=f=3200,tremolo=f=2.6:d=0.35"),
    "nature": ("anoisesrc=d={d}:c=pink:r=44100:a=0.30",
               "highpass=f=1800,lowpass=f=8000,tremolo=f=0.35:d=0.4"),
}

EVENTS = {
    "thunder": ("anoisesrc=d={d}:c=brown:r=44100:a=1.0",
                "lowpass=f=320,volume='1.8*exp(-0.9*t)':eval=frame"),
    "explosion": ("anoisesrc=d={d}:c=brown:r=44100:a=1.0",
                  "lowpass=f=1100,volume='2.0*exp(-1.6*t)':eval=frame"),
    "heartbeat": ("aevalsrc='0.9*sin(2*PI*52*t)*(exp(-28*mod(t,0.86))+0.65*exp(-28*mod(t+0.58,0.86)))':s=44100:d={d}",
                  "lowpass=f=160"),
    "footsteps": ("aevalsrc='0.8*sin(2*PI*85*t)*exp(-24*mod(t,0.56))':s=44100:d={d}",
                  "lowpass=f=260"),
    "impact": ("aevalsrc='0.9*sin(2*PI*(75-35*t)*t)*exp(-3*t)':s=44100:d={d}",
               "lowpass=f=500"),
}

EVENT_SECONDS = {"thunder": 4.0, "explosion": 3.5, "heartbeat": 5.2, "footsteps": 4.4, "impact": 1.8}
BED_GAIN, EVENT_GAIN = 0.18, 0.70

# ---- which words in a scene justify which sound ----
BED_WORDS = {
    "underwater": ("underwater", "deep sea", "abyss", "submarine", "seabed", "ocean floor", "diving"),
    "ocean": ("ocean", "sea ", "waves", "shore", "coast", "harbor", "harbour", "sailed", "ship"),
    "rain": ("rain", "monsoon", "flood", "downpour", "storm"),
    "wind": ("wind", "desert", "blizzard", "winter", "frozen", "arctic", "dunes", "mountain"),
    "fire": ("fire", "flame", "burning", "lava", "volcano", "eruption", "inferno", "blaze"),
    "space": ("space", "galaxy", "planet", "cosmic", "black hole", "universe", "orbit", "telescope"),
    "machine": ("factory", "machine", "engine", "reactor", "plant", "laboratory", "assembly", "turbine"),
    "crowd": ("crowd", "city", "market", "streets", "protest", "thousands gathered", "square"),
    "nature": ("forest", "jungle", "rainforest", "birds", "wildlife", "river", "savanna"),
}
EVENT_WORDS = {
    "thunder": ("thunder", "lightning"),
    "explosion": ("explosion", "exploded", "blast", "detonat", "bomb", "erupted", "crashed"),
    "heartbeat": ("heartbeat", "pulse raced", "terror", "dread"),
    "footsteps": ("footsteps", "marched", "marching", "walked", "tiptoe"),
    "impact": ("suddenly", "revealed", "discovered", "shock", "collapsed"),
}


def _norm(text):
    return " " + re.sub(r"[^a-z0-9 ]+", " ", str(text or "").lower()) + " "


def plan_cues(scenes, durs, starts, max_events=10, min_gap=75.0, skip_first_seconds=8.0):
    """Return [{'kind','type','start','duration','gain'}] with one bed per scene at most.

    A bed needs a scene-setting word; an event needs a trigger word and is placed where that word
    falls in the scene. The same event never repeats within ``min_gap`` seconds, and the opening
    seconds are left to the opening impact and riser.
    """
    cues, last_event, events = [], {}, 0
    for i, scene in enumerate(scenes):
        text = _norm(" ".join(str(scene.get(k, "")) for k in ("title", "narration", "visuals")))
        start, dur = float(starts[i]), float(durs[i])
        bed = next((kind for kind, words in BED_WORDS.items() if any(w in text for w in words)), None)
        if bed and dur >= 8:
            cues.append({"kind": "bed", "type": bed, "start": start, "duration": dur, "gain": BED_GAIN})
        narration = _norm(scene.get("narration"))
        for kind, words in EVENT_WORDS.items():
            if events >= max_events:
                break
            hit = next((narration.find(" " + w.strip()) for w in words if (" " + w.strip()) in narration), -1)
            if hit < 0:
                continue
            when = start + dur * (hit / max(1, len(narration))) - 0.15
            if when < skip_first_seconds or when + 1 > start + dur:
                continue
            if when - last_event.get(kind, -1e9) < min_gap:
                continue
            last_event[kind] = when
            events += 1
            length = min(EVENT_SECONDS[kind], max(1.0, start + dur - when))
            cues.append({"kind": "event", "type": kind, "start": when, "duration": length, "gain": EVENT_GAIN})
            break                                   # one event per scene keeps it restrained
    return cues


def render(cue, out):
    """Write one cue to ``out`` (wav, stereo 48 kHz) with soft fades."""
    table = BEDS if cue["kind"] == "bed" else EVENTS
    source, chain = table[cue["type"]]
    d = max(0.5, float(cue["duration"]))
    fade = min(1.2, d / 3) if cue["kind"] == "bed" else min(0.25, d / 4)
    flt = (f"{chain},aformat=channel_layouts=stereo,aresample=48000,"
           f"afade=t=in:d={fade:.2f},afade=t=out:st={max(0.0, d - fade):.2f}:d={fade:.2f},volume={cue['gain']}")
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", source.format(d=f"{d:.3f}"), "-af", flt,
                    "-t", f"{d:.3f}", str(out)], check=True, capture_output=True)
    return Path(out)


def build_track(cues, total, out, workdir):
    """Mix every cue at its start time into one wav of length ``total``; returns the cues used."""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    cmd, parts, labels, used = ["ffmpeg", "-y", "-f", "lavfi", "-i",
                                f"anullsrc=r=48000:cl=stereo:d={total:.3f}"], [], ["[0:a]"], []
    for n, cue in enumerate(cues):
        try:
            wav = render(cue, workdir / f"cue{n:03d}_{cue['type']}.wav")
        except (subprocess.CalledProcessError, OSError):
            print(f"sound cue skipped: {cue['type']} (render failed)")
            continue
        cmd += ["-i", str(wav)]
        ms = max(0, int(cue["start"] * 1000))
        index = len(used) + 1
        parts.append(f"[{index}:a]adelay={ms}|{ms}[c{index}]")
        labels.append(f"[c{index}]")
        used.append(cue)
    if not used:
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={total:.3f}",
                        str(out)], check=True, capture_output=True)
        return []
    graph = ";".join(parts + ["".join(labels) + f"amix=inputs={len(labels)}:duration=first:normalize=0,"
                              f"alimiter=limit=0.9,atrim=duration={total:.3f}[o]"])
    subprocess.run(cmd + ["-filter_complex", graph, "-map", "[o]", "-ar", "48000", str(out)],
                   check=True, capture_output=True)
    return used
