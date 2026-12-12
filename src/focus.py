"""Zoom-to-subject, highlight rings and arrows on a few real still photos.

A vision model says where the subject named in the narration is in the picture; a ring, an arrow
or a slow zoom then draws the viewer's eye there. Marks are rare (a handful per video), only used on
real photos (never on illustrations or cards), and any failure leaves the shot exactly as before.
"""
import re
from pathlib import Path

from PIL import Image, ImageDraw

W, H = 1920, 1080
YELLOW, DARK = (255, 214, 0, 255), (0, 0, 0, 220)
STYLES = ("ring", "zoom", "arrow")


def frame_box(box, width, height):
    """Map a normalized (x0, y0, x1, y1) box in the picture to pixels of the 1920x1080 cover-cropped frame."""
    try:
        x0, y0, x1, y1 = [float(v) for v in box]
    except (TypeError, ValueError):
        return None
    if not (0 <= x0 < x1 <= 1.0001 and 0 <= y0 < y1 <= 1.0001) or width <= 0 or height <= 0:
        return None
    s = max(W / width, H / height)
    ox, oy = (width * s - W) / 2, (height * s - H) / 2
    px = [x0 * width * s - ox, y0 * height * s - oy, x1 * width * s - ox, y1 * height * s - oy]
    cx, cy = (px[0] + px[2]) / 2, (px[1] + px[3]) / 2
    if not (0 < cx < W and 0 < cy < H):
        return None                                   # subject would be cropped out of the frame
    px = [max(0, px[0]), max(0, px[1]), min(W, px[2]), min(H, px[3])]
    share = (px[2] - px[0]) * (px[3] - px[1]) / (W * H)
    if share < 0.015 or share > 0.7:
        return None                                   # too small to see, or already fills the screen
    return tuple(px)


def mark_png(box_px, style, path, label=""):
    """Transparent 1920x1080 overlay with a ring or an arrow around/at the box."""
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x0, y0, x1, y1 = box_px
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    rx, ry = max(90, (x1 - x0) / 2 * 1.45), max(90, (y1 - y0) / 2 * 1.45)
    if style == "ring":
        for width, colour in ((16, DARK), (9, YELLOW)):
            d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], outline=colour, width=width)
    else:                                              # arrow from the nearest side towards the subject
        left = cx > W / 2
        tail_x = max(60, cx - rx - 330) if left else min(W - 60, cx + rx + 330)
        tail_y = min(max(cy - ry - 200, 80), H - 80) if cy > 300 else min(cy + ry + 200, H - 80)
        tip_x, tip_y = (cx - rx * 0.9) if left else (cx + rx * 0.9), cy - ry * 0.35 if tail_y < cy else cy + ry * 0.35
        import math
        ang = math.atan2(tip_y - tail_y, tip_x - tail_x)
        head = 70
        base = (tip_x - head * math.cos(ang), tip_y - head * math.sin(ang))
        for width, colour in ((24, DARK), (14, YELLOW)):
            d.line([tail_x, tail_y, base[0], base[1]], fill=colour, width=width)
        for outline_pad, colour in ((10, DARK), (0, YELLOW)):
            pts = [(tip_x + outline_pad * math.cos(ang), tip_y + outline_pad * math.sin(ang)),
                   (base[0] + (head * 0.55 + outline_pad) * math.sin(ang), base[1] - (head * 0.55 + outline_pad) * math.cos(ang)),
                   (base[0] - (head * 0.55 + outline_pad) * math.sin(ang), base[1] + (head * 0.55 + outline_pad) * math.cos(ang))]
            d.polygon(pts, fill=colour)
    if label:
        from PIL import ImageFont
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 40)
        except OSError:
            font = ImageFont.load_default()
        text = label.upper()
        tw = d.textlength(text, font=font)
        lx = min(max(20, cx - tw / 2), W - tw - 40)
        ly = y1 + 26 if y1 + 90 < H else max(20, y0 - 80)
        d.rounded_rectangle([lx - 14, ly - 8, lx + tw + 14, ly + 52], radius=10, fill=(0, 0, 0, 215))
        d.text((lx, ly), text, font=font, fill=YELLOW)
    layer.save(path)
    return path


def zoom_target(box_px):
    """(centre_x, centre_y as 0..1 of the frame, final zoom) for a slow zoom into the box."""
    x0, y0, x1, y1 = box_px
    size = max((x1 - x0) / W, (y1 - y0) / H)
    zmax = min(1.7, max(1.25, 0.55 / max(size, 0.05)))
    return ((x0 + x1) / 2 / W, (y0 + y1) / 2 / H, round(zmax, 2))


def choose(flat, limit):
    """Indexes of real, un-reused still photos spread evenly through the video."""
    seen, ok = set(), []
    for i, a in enumerate(flat):
        key = str(a.get("path"))
        usable = (a.get("kind") in ("image", "video") and not a.get("is_illustration") and not a.get("is_context_fallback")
                  and not a.get("reused") and key not in seen and (a.get("vision_score") is None or a["vision_score"] >= 2))
        seen.add(key)
        if usable and i >= 3:                          # not during the opening hook
            ok.append(i)
    if len(ok) <= limit:
        return ok
    step = len(ok) / limit
    return [ok[int(k * step + step / 2)] for k in range(limit)]


def plan(flat, narrations, verifier, limit=6):
    """Set asset['focus'] = {'box': frame-pixel box, 'style': ...} on a few shots. Never raises."""
    try:
        if not getattr(verifier, "enabled", False) or limit <= 0:
            print("focus marks skipped: vision key not configured")
            return 0
        picks = choose(flat, limit * 2)                # ask for extra: some answers are unusable
        boxes = verifier.locate([(i, flat[i]["path"], narrations[i]) for i in picks])
        done = 0
        for i in picks:
            if done >= limit or i not in boxes:
                continue
            try:
                if flat[i].get("kind") == "video":
                    import tempfile
                    with tempfile.TemporaryDirectory(prefix="focus-frame-") as root:
                        frame = Path(root) / "frame.jpg"
                        from . import vision as VISION
                        if not VISION._frame(flat[i]["path"], frame):
                            continue
                        with Image.open(frame) as im:
                            width, height = im.size
                else:
                    with Image.open(flat[i]["path"]) as im:
                        width, height = im.size
            except Exception:
                continue
            px = frame_box(boxes[i], width, height)
            if px:
                label = str(getattr(verifier, "labels", {}).get(i, "")).strip()
                words = {w for w in re.findall(r"[a-z]{3,}", label.lower())}
                grounded = bool(words & {w for w in re.findall(r"[a-z]{3,}", str(narrations[i]).lower())})
                flat[i]["focus"] = {"box": px,
                                    "style": "zoom" if flat[i].get("kind") == "video" else STYLES[done % len(STYLES)],
                                    "label": label if grounded else ""}
                done += 1
        print(f"focus marks: {done} shots ({', '.join(flat[i]['focus']['style'] for i in picks if flat[i].get('focus')) or 'none'})")
        return done
    except Exception as exc:
        print(f"focus marks skipped ({type(exc).__name__})")
        return 0
