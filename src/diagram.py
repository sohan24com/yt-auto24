"""Animated cause -> effect / process flow diagrams (boxes and arrows) from the checked explainer chain."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BOX_W, BOX_H, GAP, PAD = 330, 120, 100, 12
YELLOW = (255, 214, 0, 255)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def _font(size):
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return ImageFont.load_default()


def _lines(draw, text, font, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=font) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines[:3]


def size_for(n):
    return n * BOX_W + (n - 1) * GAP + 2 * PAD, BOX_H + 2 * PAD


def render_flow(steps, upto, path):
    """PNG showing the first ``upto + 1`` steps; the newest one is highlighted. Canvas size depends on len(steps) only."""
    n = len(steps)
    w, h = size_for(n)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    font = _font(32)
    for k in range(min(upto + 1, n)):
        x0, y0 = PAD + k * (BOX_W + GAP), PAD
        current = k == upto
        d.rounded_rectangle([x0, y0, x0 + BOX_W, y0 + BOX_H], radius=18,
                            fill=YELLOW if current else (10, 16, 26, 225), outline=YELLOW, width=4)
        lines = _lines(d, str(steps[k]), font, BOX_W - 30)
        top = y0 + (BOX_H - len(lines) * 38) / 2
        for i, line in enumerate(lines):
            tw = d.textlength(line, font=font)
            d.text((x0 + (BOX_W - tw) / 2, top + i * 38), line, font=font,
                   fill=(0, 0, 0, 255) if current else (255, 255, 255, 255))
        if k > 0:
            ax0, ax1, ay = x0 - GAP + 14, x0 - 14, y0 + BOX_H / 2
            d.line([ax0, ay, ax1 - 14, ay], fill=YELLOW, width=8)
            d.polygon([(ax1, ay), (ax1 - 26, ay - 20), (ax1 - 26, ay + 20)], fill=YELLOW)
    img.save(path)
    return path


def attach(scenes, wd):
    """For scenes with a checked chain render one PNG per stage: scene['explain']['flow'] = [png, ...]. Never raises."""
    made = 0
    try:
        for i, scene in enumerate(scenes):
            ex = scene.get("explain") if isinstance(scene.get("explain"), dict) else None
            chain = (ex or {}).get("chain")
            if not chain or not 2 <= len(chain) <= 4:
                continue
            ex["flow"] = [str(render_flow(chain, k, Path(wd) / f"flow_{i:02d}_{k}.png")) for k in range(len(chain))]
            made += 1
        print(f"flow diagrams: {made}")
    except Exception as exc:
        print(f"flow diagrams skipped ({type(exc).__name__})")
    return made
