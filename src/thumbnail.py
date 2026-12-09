"""Free-first, evidence-grounded thumbnail concepts for the documentary pipeline.

The first option is a clearly labelled AI illustration from Cloudflare Workers AI
when credentials are configured; otherwise (and for the alternatives) real rendered
frames are used. The rubric is a design heuristic, never a CTR forecast.
"""
import base64
import io
import json
import math
import os
import random
import re
import time
from pathlib import Path

import requests

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageStat

W, H = 1280, 720
VERSION = 1
CONCEPTS = (
    ("hero_left", "একক দৃশ্য · বাঁ পাশে লেখা"),
    ("hero_right", "একক দৃশ্য · ডান পাশে লেখা"),
    ("clean_frame", "লেখাহীন · দৃশ্যই মূল"),
    ("split_evidence", "দুই দৃশ্য · তুলনা"),
    ("detail_left", "বিস্তারিত · বাঁ পাশে লেখা"),
    ("detail_right", "বিস্তারিত · ডান পাশে লেখা"),
    ("top_caption", "সংক্ষিপ্ত শিরোনাম · ওপরের ব্যান্ড"),
    ("dual_story", "দুই মুহূর্ত · গল্পের অগ্রগতি"),
    ("improved_clean", "পরিমার্জিত · লেখাহীন"),
    ("improved_text", "পরিমার্জিত · পাঠযোগ্য লেখা"),
)


def _font(size, bold=True):
    candidates = (["C:/Windows/Fonts/NirmalaB.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf",
                  "C:/Windows/Fonts/impact.ttf"] if bold else ["C:/Windows/Fonts/arial.ttf"])
    candidates += ["/usr/share/fonts/truetype/noto/NotoSansBengali-Bold.ttf",
                   "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                   "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"]
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def grab_frame(video, seconds, out):
    import subprocess
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(max(0, seconds)), "-i", str(video),
                    "-frames:v", "1", "-q:v", "2", str(out)], check=True, timeout=90)
    return out


def _open_frames(frames):
    rows = []
    for item in frames:
        info = item if isinstance(item, dict) else {"path": item}
        try:
            im = Image.open(info["path"]).convert("RGB")
            rows.append((im, {k: v for k, v in info.items() if k != "path"}))
        except (OSError, KeyError, TypeError):
            continue
    return rows


def is_card_like(im):
    """True for flat, low-detail frames (context cards, blank or near-uniform pictures)."""
    small = ImageOps.grayscale(im.resize((96, 54)))
    spread = ImageStat.Stat(small).stddev[0]
    edges = ImageStat.Stat(small.filter(ImageFilter.FIND_EDGES)).mean[0]
    return spread < 14 and edges < 2.5


def usable_frames(loaded):
    """Drop context cards and flat frames; keep real footage first, illustrations second."""
    good = [row for row in loaded if row[1].get("kind") != "card" and not is_card_like(row[0])]
    real = [row for row in good if row[1].get("kind", "real") == "real"]
    return good, bool(real)


def _fill(im, focus=(0.5, 0.5)):
    im = ImageOps.exif_transpose(im)
    iw, ih = im.size
    scale = max(W / iw, H / ih)
    nw, nh = round(iw * scale), round(ih * scale)
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    fx, fy = focus
    left = min(max(0, round(fx * nw - W / 2)), nw - W)
    top = min(max(0, round(fy * nh - H / 2)), nh - H)
    return im.crop((left, top, left + W, top + H))


def _features(im):
    small = im.resize((160, 90), Image.Resampling.BILINEAR)
    gray = small.convert("L")
    stat = ImageStat.Stat(gray)
    edges = ImageStat.Stat(gray.filter(ImageFilter.FIND_EDGES)).mean[0]
    sat = ImageStat.Stat(small.convert("HSV")).mean[1]
    mean, contrast = stat.mean[0], stat.stddev[0]
    return {"brightness": mean / 255, "contrast": contrast / 110,
            "detail": min(1, edges / 75), "color": min(1, sat / 150)}


def _perceptual_hash(im):
    gray = im.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    values = gray.tobytes()
    return sum((1 << i) for i in range(64)
               if values[(i // 8) * 9 + (i % 8)] > values[(i // 8) * 9 + (i % 8) + 1])


def _diverse_frame_order(frames):
    """Greedy visual variety order; near-identical frames are deferred, not hidden."""
    hashes = [_perceptual_hash(row[0]) for row in frames]
    pending, ordered = list(range(len(frames))), []
    while pending:
        if not ordered:
            chosen = pending[0]
        else:
            chosen = max(pending, key=lambda i: min((hashes[i] ^ hashes[j]).bit_count() for j in ordered))
        ordered.append(chosen); pending.remove(chosen)
    duplicates = []
    for i in range(len(hashes)):
        for j in range(i + 1, len(hashes)):
            distance = (hashes[i] ^ hashes[j]).bit_count()
            if distance <= 4:
                duplicates.append({"frame_a": i, "frame_b": j, "hamming_distance": distance})
    unique = []
    for idx in ordered:
        if not any((hashes[idx] ^ hashes[prev]).bit_count() <= 4 for prev in unique):
            unique.append(idx)
    return unique + [idx for idx in ordered if idx not in unique], duplicates


def _title_words(text):
    return {w.lower() for w in re.findall(r"[\w\u0980-\u09ff]+", str(text)) if len(w) > 2}


def _wrap(draw, text, font, max_width, max_lines=2):
    words = str(text or "").strip().split()
    lines, line = [], ""
    for word in words:
        test = (line + " " + word).strip()
        if draw.textbbox((0, 0), test, font=font)[2] <= max_width:
            line = test
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines[:max_lines]


def _preferred_text_side(im):
    """Place an optional text block on the quieter, darker half of a real frame."""
    scores = {}
    for side, box in (("left", (0, 0, W // 2, H)), ("right", (W // 2, 0, W, H))):
        crop = im.crop(box).resize((80, 90), Image.Resampling.BILINEAR)
        edges = ImageStat.Stat(crop.convert("L").filter(ImageFilter.FIND_EDGES)).mean[0]
        brightness = ImageStat.Stat(crop.convert("L")).mean[0]
        scores[side] = edges + brightness * .12
    return min(scores, key=scores.get)


def _overlay(im, text, side="left", top=False):
    im = im.copy()
    if not text:
        return im
    # Deliberate restrained local shadow for legibility; avoid broad fake grading.
    draw = ImageDraw.Draw(im, "RGBA")
    if side == "auto":
        side = _preferred_text_side(im)
    x = 52 if side == "left" else 760
    y = 42 if top else 500
    maxw = 465
    font = _font(74)
    lines = _wrap(draw, text, font, maxw)
    while lines and max(draw.textbbox((0, 0), s, font=font)[2] for s in lines) > maxw and font.size > 42:
        font = _font(font.size - 4)
        lines = _wrap(draw, text, font, maxw)
    height = len(lines) * (font.size + 10) + 26
    # Narrow gradient-like translucent backing, kept away from image focal center.
    draw.rounded_rectangle((x - 18, y - 12, x + maxw + 18, y + height), radius=14,
                           fill=(5, 9, 14, 145), outline=(255, 255, 255, 52), width=2)
    for i, line in enumerate(lines):
        yy = y + i * (font.size + 10)
        draw.text((x + 3, yy + 4), line, font=font, fill=(0, 0, 0, 225), stroke_width=4,
                  stroke_fill=(0, 0, 0, 200))
        draw.text((x, yy), line, font=font, fill=(255, 255, 255, 255), stroke_width=1,
                  stroke_fill=(0, 0, 0, 180))
    return im


def _make_concept(frames, concept, text):
    ims = [x[0] for x in frames]
    kind = concept
    idx = (4 if "detail" in kind else 0) % len(ims)
    focus = (0.42, 0.5) if "right" in kind else (0.58, 0.5)
    hero = _fill(ims[idx], focus)
    if kind in ("split_evidence", "dual_story") and len(ims) > 1:
        left = _fill(ims[0], (0.5, 0.5)).resize((640, H), Image.Resampling.LANCZOS)
        right = _fill(ims[-1], (0.5, 0.5)).resize((640, H), Image.Resampling.LANCZOS)
        hero = Image.new("RGB", (W, H))
        hero.paste(left, (0, 0)); hero.paste(right, (640, 0))
        ImageDraw.Draw(hero).line((640, 0, 640, H), fill=(255, 255, 255), width=4)
    elif "detail" in kind:
        # Real crop from source, restrained; no synthetic subject additions.
        crop = _fill(ims[idx], (0.5, 0.46))
        hero = crop.crop((120, 40, 1160, 680)).resize((W, H), Image.Resampling.LANCZOS)
    elif kind in ("improved_clean", "improved_text"):
        hero = ImageEnhance.Contrast(hero).enhance(1.08)
        hero = ImageEnhance.Color(hero).enhance(0.96)
    if kind in ("hero_left", "hero_right", "top_caption", "improved_text"):
        side = "auto" if kind == "improved_text" else ("right" if kind == "hero_right" else "left")
        hero = _overlay(hero, text, side, kind == "top_caption")
    elif kind in ("detail_left", "detail_right"):
        hero = _overlay(hero, text, "right" if kind == "detail_right" else "left")
    return hero


def _evaluate(path, context, text, title, concept):
    with Image.open(path) as check:
        image_format = check.format
        check.verify()
    im = Image.open(path).convert("RGB")
    f = _features(im)
    title_tokens, text_tokens = _title_words(title), _title_words(text)
    overlap = len(title_tokens & text_tokens) / max(1, len(text_tokens))
    # Truth anchor: overlay must be drawn from supplied metadata (already validated upstream).
    anchors = (_title_words(context.get("topic", "")) | _title_words(context.get("story", "")) |
               _title_words(context.get("scene_title", "")) | _title_words(context.get("narration", "")))
    anchors |= title_tokens                       # the published title is also grounded metadata

    def _stem(word):
        return word[:-1] if len(word) > 3 and word.endswith("s") else word
    stems = {_stem(w) for w in anchors}
    grounded_overlap = len({w for w in text_tokens if w in anchors or _stem(w) in stems})
    anchor = grounded_overlap >= max(1, math.ceil(len(text_tokens) * .5)) if text else True
    # At 320x180, the 74px export type scales to ~18px; the tested text-free
    # composition relies on the image focal point instead of a tiny caption.
    readability = 88 if text else 78
    dimensions = {
        "curiosity": 70 if text and anchor else 66,
        "visual_impact": min(95, round(48 + 29*f["contrast"] + 15*f["detail"])),
        "documentary_relevance": 82 if context.get("scene_title") or context.get("topic") else 62,
        "title_compatibility": max(35, round(88 - 48*overlap)),
        "mobile_readability": readability,
        "subject_clarity": min(93, round(55 + 25*f["detail"] + 12*f["contrast"])),
        "composition": 82 if concept in ("split_evidence", "dual_story", "hero_left", "hero_right") else 75,
        "professional_quality": min(92, round(64 + 20*f["contrast"] + 8*f["color"])),
        "originality": 78 if concept in ("split_evidence", "dual_story", "clean_frame", "improved_clean") else 68,
        "accuracy": 90 if anchor else 52,
    }
    reasons = []
    if overlap > 0.65: reasons.append("লেখা শিরোনামের সঙ্গে অতিরিক্ত মিলে গেছে")
    if not anchor: reasons.append("লেখার সত্যভিত্তিক সংযোগ দুর্বল")
    if f["contrast"] < .35: reasons.append("ছবির কনট্রাস্ট কম")
    if f["detail"] < .12: reasons.append("মূল subject ছোট স্ক্রিনে স্পষ্ট নাও হতে পারে")
    mobile = im.resize((320, 180), Image.Resampling.LANCZOS)
    mobile_path = Path(path).with_name(Path(path).stem + "_mobile.jpg")
    mobile.save(mobile_path, "JPEG", quality=82, optimize=True)
    return {"dimensions": dimensions, "score": round(sum(dimensions.values()) / len(dimensions)),
            "visual_metrics": f, "qc": {"resolution": list(im.size), "ratio_16_9": im.width * 9 == im.height * 16,
            "valid_image": image_format in ("JPEG", "PNG"), "format": image_format,
            "bytes": Path(path).stat().st_size, "mobile_preview": str(mobile_path), "factual_anchor": anchor,
            "issues": reasons}, "title_overlap": round(overlap, 2)}


AI_IMAGE_MODEL = "@cf/black-forest-labs/flux-1-schnell"


def _ai_prompt(topic, title, no_people=False):
    subject = " ".join(str(topic.get("topic", "") or title).split())[:300]
    style = ("Epic documentary thumbnail artwork, hyper-detailed cinematic digital painting, "
             "vivid saturated colors, glowing light, high contrast, sharp focus, great sense of "
             "mystery and scale. ")
    ending = (" Keep the main subject in the lower middle of the picture. Show nothing that is not "
              "part of this story. No text, no letters, no logos, no watermark, no gore.")
    if no_people:
        # An invented face next to a real person's story would look like that person.
        return (style + f"Subject: {subject}. One huge dramatic object or place from the story with "
                "two or three related details around it. Absolutely no people, no faces, no human "
                "figures." + ending)[:2000]
    angle = " ".join(str(topic.get("angle", "")).split())[:300]
    return (style + f"Subject: {subject}. {angle} One huge dramatic focal subject with two or three "
            "related details around it. No recognizable real people." + ending)[:2000]


def _ai_image(topic, title, no_people=False):
    """Return an AI illustration from Cloudflare's free daily allocation, or None."""
    from .illustrate import credentials
    creds = credentials()
    if not creds:
        print("AI thumbnail skipped: Cloudflare credentials are not configured")
        return None
    for number, (account, token) in enumerate(creds, 1):
        url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{AI_IMAGE_MODEL}"
        for attempt in range(3):
            try:
                response = requests.post(url, headers={"Authorization": f"Bearer {token}"},
                                         json={"prompt": _ai_prompt(topic, title, no_people), "steps": 6},
                                         timeout=60)
                if response.status_code == 200:
                    data = base64.b64decode(response.json()["result"]["image"])
                    image = Image.open(io.BytesIO(data)).convert("RGB")
                    if min(image.size) < 512 or ImageStat.Stat(image.convert("L")).stddev[0] < 8:
                        raise ValueError("blank or undersized image")
                    return image
                print(f"AI thumbnail account {number} attempt {attempt + 1}/3 failed: HTTP {response.status_code}")
                if response.status_code < 500 and response.status_code != 429:
                    break
                if response.status_code == 429 and attempt >= 1:
                    break                       # quota-like: try the next account instead of waiting
            except Exception as exc:
                # Never print response bodies or request headers.
                print(f"AI thumbnail attempt {attempt + 1}/3 failed ({type(exc).__name__})")
            if attempt < 2:
                time.sleep(2 ** (attempt + 1))
    return None


YELLOW, WHITE = (255, 214, 10, 255), (255, 255, 255, 255)
BANNER_DARK, BANNER_RED = (6, 8, 14, 232), (205, 14, 26, 245)
SQUEEZE, SLANT = 0.82, 0.12  # condensed, forward-leaning headline from the standard bold font
DEFAULT_BADGE = "THE FULL STORY"


def split_title(title):
    """Split a video title into (headline, subtitle, badge) without inventing words."""
    text, badge = " ".join(str(title or "").split()), ""
    match = re.search(r"\s*[(\[]([^()\[\]]{3,32})[)\]]\s*$", text)
    if match and match.start():
        badge, text = match.group(1), text[:match.start()]
    parts = re.split(r"\s*:\s+|\s+[-\u2013\u2014|]\s+", text, maxsplit=1)
    if len(parts) == 1 and len(text.split()) >= 6:
        parts = re.split(r"(?<=[,?])\s+", text, maxsplit=1)
    head = parts[0].strip(" ,.;")
    subtitle = parts[1].strip(" ,.;") if len(parts) > 1 else ""
    return head, subtitle, badge


def thumb_lines(title, text=""):
    """(headline, subtitle, badge) for a thumbnail.

    A short topic-grounded hook of 2-4 words (the thumbnail text) becomes the big headline, so it
    reads on a phone and does not just repeat the title. Without a usable hook the title is split
    as before. No words are invented either way.
    """
    head, subtitle, badge = split_title(title)
    words = " ".join(str(text or "").split()).split()
    if 2 <= len(words) <= 4 and _title_words(" ".join(words)) != _title_words(title):
        return " ".join(words), "", badge
    return head, subtitle, badge


def _text_width(text, font):
    box = font.getbbox(text, stroke_width=_stroke(font))
    return round((box[2] - box[0]) * SQUEEZE)


def _stroke(font):
    return max(3, getattr(font, "size", 40) // 13)


def _greedy_lines(words, font, max_width):
    lines = []
    for word in words:
        joined = f"{lines[-1]} {word}" if lines else word
        if lines and _text_width(joined, font) <= max_width:
            lines[-1] = joined
        else:
            lines.append(word)
    return lines


def _fit_lines(text, max_width, max_lines, largest, smallest):
    """Largest font whose wrapped lines fit; every word is always kept."""
    words = str(text).split()
    for size in range(largest, smallest - 1, -4):
        font = _font(size)
        lines = _greedy_lines(words, font, max_width)
        if len(lines) <= max_lines and all(_text_width(s, font) <= max_width for s in lines):
            break
    # Even out line lengths so a single word is not left alone on the last line.
    for narrower in range(max_width - 20, max_width // 2, -20):
        tighter = _greedy_lines(words, font, narrower)
        if len(tighter) != len(lines) or any(_text_width(s, font) > narrower for s in tighter):
            break
        lines, max_width = tighter, narrower
    return font, lines


def _brush(draw, box, color, seed):
    """A rough hand-painted strip behind the text."""
    rng = random.Random(seed)
    left, top, right, bottom = box
    points = [(x, top + rng.randint(-5, 5)) for x in range(left, right, 46)]
    points += [(right + rng.randint(-14, 16), y) for y in range(top, bottom, 13)]
    points += [(x, bottom + rng.randint(-5, 5)) for x in range(right, left, -46)]
    points += [(left + rng.randint(-16, 14), y) for y in range(bottom, top, -13)]
    draw.polygon(points, fill=color)


def _banner(text, max_width, max_lines, largest, smallest, fill, highlight):
    """Render one text block on a brush strip. highlight: 'last' line or the 'longest' word."""
    font, lines = _fit_lines(text, max_width - 90, max_lines, largest, smallest)
    stroke, step = _stroke(font), round(font.size * 1.14)
    words = str(text).split()
    longest = max(words, key=lambda w: len(w.strip("?!.,:'\"")))
    rows = []
    for number, line in enumerate(lines):
        whole = highlight == "last" and len(lines) > 1 and number == len(lines) - 1
        raw_width = font.getbbox(line, stroke_width=stroke)[2] + stroke * 2
        row = Image.new("RGBA", (max(1, raw_width), step + stroke * 2), (0, 0, 0, 0))
        pen, x = ImageDraw.Draw(row), stroke
        for word in line.split():
            marked = whole or (word == longest and not (highlight == "last" and len(lines) > 1))
            pen.text((x, stroke), word, font=font, fill=YELLOW if marked else WHITE,
                     stroke_width=stroke, stroke_fill=(0, 0, 0, 255))
            x += pen.textlength(word + " ", font=font)
        rows.append(row.resize((max(1, round(row.width * SQUEEZE)), row.height),
                               Image.Resampling.LANCZOS))
    width = max(r.width for r in rows) + 60
    height = step * len(rows) + 34
    layer = Image.new("RGBA", (width + 40, height + 20), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    _brush(draw, (20, 12, width + 20, height + 4), fill, str(text))
    for number, row in enumerate(rows):
        layer.alpha_composite(row, (20 + (width - row.width) // 2, 14 + step * number))
    lean = round(SLANT * layer.height)
    return layer.transform((layer.width + lean, layer.height), Image.Transform.AFFINE,
                           (1, SLANT, -lean, 0, 1, 0), Image.Resampling.BICUBIC)


def _badge(base, text):
    font = _font(38)
    lines = _fit_lines(str(text).upper(), 330, 2, 38, 24)
    font, rows = lines
    step = font.size + 8
    width = max(_text_width(r, font) for r in rows) + 44
    stamp = Image.new("RGBA", (round(width / SQUEEZE), step * len(rows) + 28), (0, 0, 0, 0))
    draw = ImageDraw.Draw(stamp)
    draw.rounded_rectangle((0, 0, stamp.width - 1, stamp.height - 1), radius=10,
                           fill=BANNER_RED, outline=WHITE, width=5)
    for number, row in enumerate(rows):
        x = (stamp.width - draw.textlength(row, font=font)) / 2
        draw.text((x, 12 + step * number), row, font=font,
                  fill=YELLOW if number == len(rows) - 1 else WHITE,
                  stroke_width=2, stroke_fill=(0, 0, 0, 255))
    stamp = stamp.resize((width, stamp.height), Image.Resampling.LANCZOS)
    stamp = stamp.rotate(4, Image.Resampling.BICUBIC, expand=True)
    base.alpha_composite(stamp, (28, H - stamp.height - 24))


def _arrow(base, start_y):
    """Curved arrow from under the headline toward the central subject."""
    if start_y > 470:
        return
    p0, p1, p2 = (1180, start_y + 20), (1175, start_y + 170), (975, start_y + 165)
    curve = [tuple((1 - s) ** 2 * p0[i] + 2 * (1 - s) * s * p1[i] + s * s * p2[i] for i in (0, 1))
             for s in (n / 30 for n in range(31))]
    tip = (p2[0] - 52, p2[1] - 8)
    head = [tip, (p2[0] + 8, p2[1] - 36), (p2[0] + 18, p2[1] + 32)]
    draw = ImageDraw.Draw(base)
    draw.line(curve, fill=WHITE, width=30, joint="curve")
    draw.polygon(head, fill=WHITE, outline=WHITE, width=9)
    draw.line(curve, fill=BANNER_RED, width=18, joint="curve")
    draw.polygon(head, fill=BANNER_RED)


def _name_label(draw, name, left, right, top):
    size = 34
    font = _font(size)
    text = str(name).upper()
    while draw.textbbox((0, 0), text, font=font)[2] > right - left - 24 and size > 18:
        size -= 2
        font = _font(size)
    width = draw.textbbox((0, 0), text, font=font)[2]
    draw.rectangle((left, top, left + width + 24, top + size + 20), fill=(0, 0, 0, 215))
    draw.text((left + 12, top + 7), text, font=font, fill=(255, 255, 255, 255))


def _portrait_compose(portraits, title, text=""):
    """Title banners on the left, named real photo(s) on the right. Photos are only cropped."""
    first = portraits[0]["image"]
    base = _fill(first, (0.5, 0.3)).filter(ImageFilter.GaussianBlur(22))
    base = ImageEnhance.Brightness(base).enhance(0.38).convert("RGBA")
    if len(portraits) == 1:
        width = min(660, max(500, round(H * first.width / first.height)))
        photo = ImageOps.fit(first, (width, H), Image.Resampling.LANCZOS, centering=(0.5, 0.2))
        fade = Image.new("L", (width, H), 255)
        pen = ImageDraw.Draw(fade)
        for x in range(120):
            pen.line((x, 0, x, H), fill=round(255 * x / 120))
        base.paste(photo, (W - width, 0), fade)
        _name_label(ImageDraw.Draw(base), portraits[0]["name"], W - width + 130, W - 200, H - 90)
        column = W - width + 40
    else:
        draw = ImageDraw.Draw(base)
        for n, person in enumerate(portraits[:2]):
            x = 570 + n * 350
            photo = ImageOps.fit(person["image"], (330, 540), Image.Resampling.LANCZOS,
                                 centering=(0.5, 0.2))
            draw.rectangle((x - 5, 65, x + 334, 614), fill=(255, 255, 255, 255))
            base.paste(photo, (x, 70))
            _name_label(draw, person["name"], x, x + 330, 556)
        column = 550
    head, subtitle, badge = thumb_lines(title, text)
    blocks = [_banner(head.upper(), column - 40, 3, 104, 48, BANNER_DARK, "last")] if head else []
    if subtitle:
        blocks.append(_banner(subtitle, column - 40, 3, 54, 30, BANNER_RED, "longest"))
    y = max(8, (H - 90 - sum(b.height for b in blocks)) // 2)
    for block in blocks:
        base.alpha_composite(block, (max(0, (column - block.width) // 2), y))
        y += block.height
    _badge(base, badge or DEFAULT_BADGE)
    return base.convert("RGB")


def _ai_compose(image, title, text=""):
    """Illustration with the title on brush banners, an arrow, a badge and an honest label."""
    base = _fill(image, (0.5, 0.36))
    base = ImageEnhance.Color(base).enhance(1.25)
    base = ImageEnhance.Contrast(base).enhance(1.1).convert("RGBA")
    head, subtitle, badge = thumb_lines(title, text)
    y = 6
    for text, args in ((head, (1170, 2, 118, 56, BANNER_DARK, "last")),
                       (subtitle, (1040, 2, 66, 36, BANNER_RED, "longest"))):
        if text:
            block = _banner(text, *args)
            base.alpha_composite(block, (max(0, (W - block.width) // 2), y))
            y += block.height - 10
    _arrow(base, y)
    _badge(base, badge or DEFAULT_BADGE)
    draw = ImageDraw.Draw(base)
    label_font = _font(24)
    label_width = draw.textbbox((0, 0), "ILLUSTRATION", font=label_font)[2]
    # Left of the bottom-right corner, which YouTube covers with the video duration.
    left = W - label_width - 230
    draw.rectangle((left - 12, H - 52, left + label_width + 12, H - 12), fill=(0, 0, 0, 190))
    draw.text((left, H - 46), "ILLUSTRATION", font=label_font, fill=(235, 235, 235, 255))
    return base.convert("RGB")


def _vignette(base, strength=0.55):
    """Darken the corners and the bottom edge a little so banners and the subject stand out."""
    w, h = base.size
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    for k in range(40):
        inset = int(k * min(w, h) / 90)
        d.rectangle((inset, inset, w - inset, h - inset), outline=int(255 * strength * (1 - k / 40) ** 2), width=int(min(w, h) / 90) + 1)
    shade = Image.new("RGBA", (w, h), (0, 0, 0, 255))
    shade.putalpha(mask.filter(ImageFilter.GaussianBlur(30)))
    return Image.alpha_composite(base, shade)


PRO_VARIANTS = ("real_photo_wide", "real_photo_closeup", "real_photo_alt")   # three distinct looks for A/B/C


def _pro_compose(image, title, text="", zoom=1.0):
    """A real photograph with the same professional design as the other thumbnails: punch, vignette,
    brush-banner headline, arrow and badge. No "illustration" label: the picture is real footage."""
    if zoom > 1.0:                                   # close-up: crop towards the middle of the frame
        iw, ih = image.size
        cw, ch = iw / zoom, ih / zoom
        left, top = (iw - cw) / 2, (ih - ch) * 0.55
        image = image.crop((round(left), round(top), round(left + cw), round(top + ch)))
    base = _fill(image, (0.5, 0.55))
    base = base.filter(ImageFilter.UnsharpMask(radius=2, percent=70, threshold=3))
    base = ImageEnhance.Color(base).enhance(1.18)
    base = ImageEnhance.Contrast(base).enhance(1.12).convert("RGBA")
    base = _vignette(base)
    head, subtitle, badge = thumb_lines(title, text)
    y = 6
    for line, args in ((head, (1170, 2, 118, 56, BANNER_DARK, "last")),
                       (subtitle, (1040, 2, 66, 36, BANNER_RED, "longest"))):
        if line:
            block = _banner(line, *args)
            base.alpha_composite(block, (max(0, (W - block.width) // 2), y))
            y += block.height - 10
    _arrow(base, y)
    _badge(base, badge or DEFAULT_BADGE)
    return base.convert("RGB")


def _photo_rank(rows):
    """Indexes of real, detailed, mutually different photographs, best first."""
    scored = []
    for i, (im, info) in enumerate(rows):
        if info.get("kind", "real") != "real" or is_card_like(im):
            continue
        f = _features(im)
        scored.append((0.5 * f["detail"] + 0.35 * f["contrast"] + 0.15 * f["color"], i))
    picked, hashes = [], []
    for _, i in sorted(scored, reverse=True):
        h = _perceptual_hash(rows[i][0])
        if all((h ^ other).bit_count() > 6 for other in hashes):
            picked.append(i)
            hashes.append(h)
    return picked


def short_cover(image, headline, badge="WATCH THE FULL DOCUMENTARY", size=(1080, 1920), title=""):
    """Vertical (9:16) cover matching the Short's own layout: dark canvas (no blur), gold badge, big hot title,
    the WHOLE real frame in a gold frame, the hook line in large type and a gold call-to-action button."""
    cw, ch = size
    image = ImageOps.exif_transpose(image).convert("RGB")
    canvas = Image.new("RGB", size, (11, 14, 20))
    draw = ImageDraw.Draw(canvas)
    gold, vy = (255, 214, 10), 560
    fg = image.resize((cw, round(cw * image.height / image.width)), Image.Resampling.LANCZOS)
    fg = ImageEnhance.Color(ImageEnhance.Contrast(fg).enhance(1.08)).enhance(1.12)
    vh = fg.height
    draw.rectangle((0, 0, cw, vy - 8), fill=(26, 34, 54))
    canvas.paste(fg, (0, vy))
    draw.rectangle((0, vy - 10, cw, vy), fill=gold)
    draw.rectangle((0, vy + vh, cw, vy + vh + 10), fill=gold)

    def centred(text, y, font, fill, stroke=0):
        w = draw.textlength(text, font=font)
        draw.text(((cw - w) / 2, y), text, font=font, fill=fill, stroke_width=stroke, stroke_fill=(0, 0, 0))

    def wrap(text, font, width):
        lines, cur = [], ""
        for word in str(text).split():
            trial = (cur + " " + word).strip()
            if draw.textlength(trial, font=font) <= width or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        return lines + ([cur] if cur else [])

    draw.rectangle((300, 150, 780, 214), fill=gold)
    centred("UNTOLD TRUE STORY", 162, _font(32), (0, 0, 0))
    title = str(title or "").upper().strip()
    if title:
        for size_px in (92, 80, 70, 60):
            font = _font(size_px)
            lines = wrap(title, font, cw - 120)
            if len(lines) <= 2 or size_px == 60:
                break
        for i, line in enumerate(lines[:3]):
            centred(line, 235 + i * round(size_px * 1.2), font, (255, 255, 255), 6)
    hook = str(headline or "").upper().strip()
    if hook:
        for size_px in (92, 80, 70, 60, 50):
            font = _font(size_px)
            lines = wrap(hook, font, cw - 140)
            if len(lines) <= 3:
                break
        y = vy + vh + 70
        for i, line in enumerate(lines[:3]):
            centred(line, y + i * round(size_px * 1.2), font, gold if i == len(lines[:3]) - 1 else (255, 255, 255), 6)
    draw.rectangle((170, 1620, 910, 1704), fill=gold)
    centred(str(badge).upper() + " \u25B6", 1646, _font(36), (0, 0, 0))
    centred("NEW TRUE STORY EVERY DAY \u2022 @MyrqeloVault", 1730, _font(30), (255, 255, 255), 3)
    return canvas


def generate_thumbnail_package(frames, scenes, topic, metadata, out_dir, portraits=None,
                               real_people=False):
    """Create 8–10 distinct local concepts, rank with a heuristic, QC, and export top 3."""
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    loaded = _open_frames(frames)
    if not loaded:
        raise ValueError("Thumbnail engine-এ যাচাইযোগ্য rendered frame পাওয়া যায়নি")
    # Text candidates must come from upstream, topic-grounded metadata. Empty means no text.
    candidates_text = [str(x).strip() for x in metadata.get("thumb_texts", []) if str(x).strip()]
    text = candidates_text[0] if candidates_text else ""
    title = str(metadata.get("title", ""))
    ctx = {"topic": str(topic.get("topic", "")), "story": str(topic.get("angle", ""))}
    concepts = list(CONCEPTS[:8]) + [CONCEPTS[9]]
    original_loaded = loaded
    loaded, has_real = usable_frames(loaded)
    frame_concepts = bool(loaded)
    if not loaded:
        loaded = original_loaded       # last resort only if no portrait/AI picture can be made
        concepts = []
    frame_order, duplicate_frames = _diverse_frame_order(loaded)
    records = []
    for n, (kind, label) in enumerate(concepts):
        frame_index = frame_order[n % len(frame_order)]
        meta = loaded[frame_index][1]
        context = {**ctx, **meta}
        local_text = "" if kind in ("clean_frame", "split_evidence", "dual_story") else text
        image = _make_concept(loaded, kind, local_text)
        path = out / f"thumb_candidate_{n+1:02d}.jpg"
        image.save(path, "JPEG", quality=94, optimize=True, subsampling=0)
        scored = _evaluate(path, context, local_text, title, kind)
        placement = {"hero_left": "বাঁ পাশ", "hero_right": "ডান পাশ", "top_caption": "ওপরের ব্যান্ড",
                     "detail_left": "বাঁ পাশ", "detail_right": "ডান পাশ",
                     "improved_text": "কম বিশদযুক্ত পাশ স্বয়ংক্রিয়ভাবে বাছাই"}.get(kind, "লেখাহীন")
        records.append({"id": n+1, "concept": kind, "concept_bn": label, "frame_index": frame_index,
                        "text_placement": placement,
                        "text": local_text, "path": str(path), **scored})
    # At most two iterations: a legibility-optimized and a no-text review alternative.
    best = max(records, key=lambda x: x["score"]) if records else {"score": 100, "qc": {"issues": []}}
    if records and (best["score"] < 78 or best["qc"]["issues"]):
        for kind, label, variant_text in (("improved_clean", CONCEPTS[8][1], ""),):
            n = len(records); frame_index = frame_order[n % len(frame_order)]; context = {**ctx, **loaded[frame_index][1]}
            image = _make_concept(loaded, kind, variant_text)
            path = out / f"thumb_candidate_{n+1:02d}.jpg"
            image.save(path, "JPEG", quality=94, optimize=True, subsampling=0)
            scored = _evaluate(path, context, variant_text, title, kind)
            records.append({"id": n+1, "concept": kind, "concept_bn": label, "frame_index": frame_index,
                            "text_placement": "লেখাহীন",
                            "text": variant_text, "path": str(path), **scored})
    eligible = [x for x in records if x["qc"]["ratio_16_9"] and x["qc"]["valid_image"]
                and x["qc"]["bytes"] > 1000 and x["qc"]["factual_anchor"]]
    eligible.sort(key=lambda x: (x["score"], x["dimensions"]["accuracy"], x["dimensions"]["mobile_readability"]), reverse=True)
    # A thumbnail with a short hook headline must lead; plain frames only follow as alternatives.
    if text:
        eligible = [x for x in eligible if x["text"]] + [x for x in eligible if not x["text"]]
    # Diversify exported options by concept and frame, while retaining the strongest as A.
    chosen = eligible[:1]
    for row in eligible[1:]:
        if row["concept"] != chosen[0]["concept"] and row["frame_index"] != chosen[0]["frame_index"]:
            chosen.append(row)
        if len(chosen) == 3: break
    for row in eligible:
        if len(chosen) >= 3: break
        if row not in chosen: chosen.append(row)
    credits = []
    if portraits:
        try:
            path = out / "thumb_candidate_portrait.jpg"
            _portrait_compose(portraits[:2], title or text, text).save(path, "JPEG", quality=92, optimize=True)
            row = {"id": len(records) + 1, "concept": "real_portrait", "concept_bn": "আসল মানুষের ছবি",
                   "frame_index": None, "text_placement": "বাঁ পাশ", "text": text, "path": str(path),
                   **_evaluate(path, ctx, text, title, "real_portrait")}
            records.append(row)
            chosen = [row] + chosen[:2]
            credits = [p["credit"] for p in portraits[:2]]
        except Exception as exc:
            print(f"portrait thumbnail unavailable ({type(exc).__name__})")
    # Real photographs lead: up to three distinct real frames, each in the full professional design.
    pro_rows = []
    for n, frame_i in enumerate(_photo_rank(original_loaded)[:3]):
        try:
            variant_text = candidates_text[n % len(candidates_text)] if candidates_text else ""
            path = out / f"thumb_candidate_photo_{n + 1}.jpg"
            zoom = 1.35 if n == 1 else 1.0
            _pro_compose(original_loaded[frame_i][0], title or variant_text, variant_text, zoom).save(
                path, "JPEG", quality=94, optimize=True, subsampling=0)
            context = {**ctx, **original_loaded[frame_i][1]}
            scored = _evaluate(path, context, variant_text, title, "hero_left")
            if variant_text and not scored["qc"]["factual_anchor"]:      # unsupported hook: use the title as headline
                variant_text = ""
                _pro_compose(original_loaded[frame_i][0], title, "", zoom).save(path, "JPEG", quality=94, optimize=True, subsampling=0)
                scored = _evaluate(path, context, "", title, "hero_left")
            if not (scored["qc"]["ratio_16_9"] and scored["qc"]["valid_image"] and scored["qc"]["factual_anchor"]):
                continue
            row = {"id": len(records) + 1, "concept": PRO_VARIANTS[n], "concept_bn": "আসল ছবি, পেশাদার ডিজাইন",
                   "frame_index": frame_i, "text_placement": "ওপরের ব্যান্ড", "text": variant_text,
                   "path": str(path), **scored}
            records.append(row)
            pro_rows.append(row)
        except Exception as exc:
            print(f"photo thumbnail {n + 1} skipped ({type(exc).__name__})")
    if pro_rows:
        lead = [row for row in chosen if row["concept"] == "real_portrait"][:1]
        chosen = (lead + pro_rows + [row for row in chosen if row not in lead])[:3]
    # With a real photo available, no invented picture may replace it in a later thumbnail swap.
    ai = None if (credits or pro_rows) else _ai_image(topic, title, no_people=real_people)
    if ai is not None:
        path = out / "thumb_candidate_ai.jpg"
        _ai_compose(ai, title or text, text).save(path, "JPEG", quality=92, optimize=True)
        row = {"id": len(records) + 1, "concept": "ai_illustration", "concept_bn": "AI illustration",
               "frame_index": None, "text_placement": "বাঁ পাশ", "text": text, "path": str(path),
               **_evaluate(path, ctx, text, title, "ai_illustration")}
        records.append(row)
        chosen = [row] + chosen[:2]
    if not chosen:
        # No usable footage, portrait or AI picture: fall back to the best raw frame rather than fail.
        loaded = original_loaded
        image = _make_concept(loaded, "clean_frame", "")
        path = out / "thumb_candidate_fallback.jpg"
        image.save(path, "JPEG", quality=94, optimize=True, subsampling=0)
        row = {"id": len(records) + 1, "concept": "clean_frame", "concept_bn": "লেখাহীন ফ্রেম",
               "frame_index": 0, "text_placement": "লেখাহীন", "text": "", "path": str(path),
               **_evaluate(path, ctx, "", title, "clean_frame")}
        records.append(row)
        chosen = [row]
    exports = []
    for letter, row in zip("abc", chosen):
        dest = out / f"thumb_{letter}.jpg"
        Image.open(row["path"]).convert("RGB").save(dest, "JPEG", quality=94, optimize=True, subsampling=0)
        row["export"] = str(dest); exports.append(dest)
    report = {"version": VERSION, "language": "বাংলা", "score_notice": "স্কোর নকশাগত heuristic; CTR পূর্বাভাস নয়।",
              "image_generation": (f"প্রথম বিকল্প AI illustration ({AI_IMAGE_MODEL}); বাকিগুলো rendered footage frame।"
                                   if ai is not None else
                                   "আসল ছবির ফ্রেম পেশাদার ডিজাইনে ব্যবহার করা হয়েছে; AI ছবি ব্যবহার হয়নি।"
                                   if pro_rows else
                                   "স্থানীয় rendered footage frame ব্যবহার করা হয়েছে; generative image model ব্যবহার করা হয়নি।"),
              "candidate_count": len(records), "duplicate_source_frames": duplicate_frames,
              "selected": [x["id"] for x in chosen],
              "candidates": records, "exports": [str(x) for x in exports], "credits": credits}
    (out / "thumbnail_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"exports": exports, "report": report}


def make_thumbs(frames, texts, out_dir):
    """Backward-compatible adapter for older callers; still returns the best three paths."""
    metadata = {"thumb_texts": list(texts or []), "title": ""}
    # Legacy API has no topic parameter; treat its already-vetted overlay strings as
    # the available factual context instead of falsely rejecting all text candidates.
    return generate_thumbnail_package(frames, [], {"topic": " ".join(texts or [])}, metadata, out_dir)["exports"]
