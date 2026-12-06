"""Before / after split screen from two real photos of the same scene (only when the narration itself contrasts them)."""
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1920, 1080
CUE = re.compile(r"\b(before|after|then|now|today|used to|once|later|earlier)\b", re.I)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def _half(path):
    with Image.open(path) as im:
        im = im.convert("RGB")
        s = max(W / 2 / im.width, H / im.height)
        im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))))
        x, y = (im.width - W // 2) // 2, (im.height - H) // 2
        return im.crop((x, y, x + W // 2, y + H))


def compose(left, right, labels, path):
    canvas = Image.new("RGB", (W, H))
    canvas.paste(_half(left), (0, 0))
    canvas.paste(_half(right), (W // 2, 0))
    d = ImageDraw.Draw(canvas)
    d.rectangle([W // 2 - 4, 0, W // 2 + 4, H], fill=(255, 214, 0))
    try:
        font = ImageFont.truetype(FONT, 48)
    except OSError:
        font = ImageFont.load_default()
    for text, cx in ((labels[0], W // 4), (labels[1], 3 * W // 4)):
        text = text.upper()
        tw = d.textlength(text, font=font)
        d.rounded_rectangle([cx - tw / 2 - 18, 48, cx + tw / 2 + 18, 124], radius=12, fill=(0, 0, 0))
        d.text((cx - tw / 2, 58), text, font=font, fill=(255, 214, 0))
    canvas.save(path, quality=92)
    return path


def apply(scenes, assets_by_scene, wd, limit=1):
    """Replace the second shot of a scene with a split screen. Mutates assets_by_scene. Never raises."""
    done = 0
    try:
        for i, scene in enumerate(scenes):
            ex = scene.get("explain") if isinstance(scene.get("explain"), dict) else {}
            cmp_ = ex.get("compare")
            assets = assets_by_scene[i] if i < len(assets_by_scene) else []
            if done >= limit or not cmp_ or len(assets) < 2:
                continue
            a, b = assets[0], assets[1]
            ok = all(x.get("kind") == "image" and not x.get("is_illustration") and not x.get("is_context_fallback")
                     and (x.get("vision_score") is None or x["vision_score"] >= 2) for x in (a, b))
            if not ok or str(a.get("path")) == str(b.get("path")):
                continue
            out = compose(a["path"], b["path"], (cmp_["left"], cmp_["right"]), Path(wd) / f"split_{i:02d}.jpg")
            merged = dict(b)
            merged.update({"path": out, "kind": "image", "source": f"{a.get('source', '')} / {b.get('source', '')}",
                           "is_split": True})
            assets_by_scene[i][1] = merged
            done += 1
        print(f"before/after split screens: {done}")
    except Exception as exc:
        print(f"before/after skipped ({type(exc).__name__})")
    return done
