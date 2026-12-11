"""Vector icon set + 'action chips' (icon + short label) that pop in over the footage while the narrator says it.

Icons are drawn with PIL (no network, no font dependence) on a gold disc. A colour emoji is used instead only when
the Noto Color Emoji font is installed; otherwise the vector icon is used, so the result is the same everywhere.
Labels come from words that really occur in the scene narration (or the validated place/date), never invented."""
import math
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from .mapview import _font

GOLD, INK, WHITE = (255, 214, 10, 255), (12, 12, 12, 255), (255, 255, 255, 255)
S = 4                      # supersampling
BOX = 96 * S

# keyword regex -> (icon name, emoji)
KEYWORDS = [
    (r"\b(ship|ships|vessel|liner|boat|navy|fleet|harbou?r|port)\b", "ship", "\U0001F6A2"),
    (r"\b(iceberg|ice|glacier|freez\w*|snow|winter|cold)\b", "snow", "❄️"),
    (r"\b(plane|aircraft|flight|airport|aviation|pilot)\b", "plane", "✈️"),
    (r"\b(fire|burn\w*|flame|blaze|explosion|exploded|blast)\b", "fire", "\U0001F525"),
    (r"\b(flood\w*|wave|waves|tsunami|sank|sink|sinking|storm|rain|river|sea|ocean|water)\b", "wave", "\U0001F30A"),
    (r"\b(money|cost|price|dollars?|million|billion|budget|pounds?|euros?|paid|wealth)\b", "money", "\U0001F4B0"),
    (r"\b(people|passengers?|crew|workers?|survivors?|victims?|soldiers?|population|citizens|families)\b", "people", "\U0001F465"),
    (r"\b(hours?|minutes?|clock|midnight|night|dawn|time)\b", "clock", "⏱️"),
    (r"\b(warning|warned|danger\w*|risk\w*|collapse\w*|crash\w*|disaster|failed|failure)\b", "warning", "⚠️"),
    (r"\b(letter|document\w*|report|records?|newspaper|message|telegram|law|treaty)\b", "document", "\U0001F4C4"),
    (r"\b(factory|engine|machine\w*|industr\w*|gear|steel|built|construction)\b", "gear", "⚙️"),
    (r"\b(city|building|tower|palace|bridge|capital|castle)\b", "building", "\U0001F3DB️"),
    (r"\b(electric\w*|power|energy|lightning|voltage|radio)\b", "bolt", "⚡"),
    (r"\b(war|battle|army|attack\w*|weapons?|military|invasion)\b", "shield", "⚔️"),
    (r"\b(doctor|hospital|disease|medical|medicine|virus|plague)\b", "medical", "\U0001F3E5"),
    (r"\b(discover\w*|investigat\w*|search\w*|found|evidence|inquiry|expedition|wreck)\b", "magnifier", "\U0001F50D"),
    (r"\b(book|history|ancient|library|school|learn\w*)\b", "book", "\U0001F4D6"),
    (r"\b(flag|nation|country|empire|kingdom|government)\b", "flag", "\U0001F6A9"),
]
NAMES = ["ship", "snow", "plane", "fire", "wave", "money", "people", "clock", "warning", "document", "gear",
         "building", "bolt", "shield", "medical", "magnifier", "book", "flag", "pin", "calendar"]


def match(text):
    """[(position, icon, emoji, word)] of keywords in text, first match per icon, in reading order."""
    seen, found = set(), []
    for pattern, icon, emoji in KEYWORDS:
        m = re.search(pattern, str(text), re.I)
        if m and icon not in seen:
            seen.add(icon)
            found.append((m.start(), icon, emoji, m.group(0)))
    return sorted(found)


def _poly(d, pts, fill=INK):
    d.polygon([(x * S, y * S) for x, y in pts], fill=fill)


def _draw(name, d):
    """Draw the icon inside a 96x96 design grid (INK on the gold disc)."""
    k = S
    rect = lambda x0, y0, x1, y1, r=0: d.rounded_rectangle([x0 * k, y0 * k, x1 * k, y1 * k], radius=r * k, fill=INK)
    ell = lambda x0, y0, x1, y1, fill=INK: d.ellipse([x0 * k, y0 * k, x1 * k, y1 * k], fill=fill)
    line = lambda pts, w=5: d.line([(x * k, y * k) for x, y in pts], fill=INK, width=int(w * k), joint="curve")
    if name == "ship":
        _poly(d, [(22, 54), (74, 54), (66, 68), (30, 68)]); rect(36, 40, 60, 54); rect(44, 30, 52, 40)
        line([(20, 76), (30, 72), (40, 76), (50, 72), (60, 76), (70, 72), (78, 76)], 3)
    elif name == "snow":
        for a in range(0, 180, 60):
            r = math.radians(a)
            line([(48 - 24 * math.cos(r), 48 - 24 * math.sin(r)), (48 + 24 * math.cos(r), 48 + 24 * math.sin(r))], 4)
    elif name == "plane":
        _poly(d, [(48, 20), (54, 40), (76, 54), (76, 60), (54, 54), (52, 70), (60, 76), (60, 80), (48, 77), (36, 80), (36, 76), (44, 70), (42, 54), (20, 60), (20, 54), (42, 40)])
    elif name == "fire":
        _poly(d, [(48, 18), (62, 40), (68, 56), (60, 72), (48, 78), (36, 72), (28, 56), (36, 42), (42, 50), (44, 34)])
    elif name == "wave":
        for y in (38, 52, 66):
            line([(20, y), (30, y - 8), (40, y), (50, y - 8), (60, y), (70, y - 8), (78, y)], 5)
    elif name == "money":
        ell(22, 22, 74, 74); ell(28, 28, 68, 68, fill=GOLD)
        line([(48, 32), (48, 64)], 4); line([(56, 38), (42, 38), (42, 47), (54, 49), (54, 58), (40, 58)], 4)
    elif name == "people":
        ell(30, 24, 48, 42); rect(22, 46, 56, 74, 9); ell(54, 30, 70, 46); rect(52, 50, 78, 74, 8)
    elif name == "clock":
        ell(20, 20, 76, 76); ell(27, 27, 69, 69, fill=GOLD); line([(48, 48), (48, 33)], 4); line([(48, 48), (60, 54)], 4)
    elif name == "warning":
        _poly(d, [(48, 18), (80, 72), (16, 72)]); _poly(d, [(48, 32), (66, 64), (30, 64)], GOLD)
        rect(45, 40, 51, 54, 2); ell(45, 57, 51, 63)
    elif name == "document":
        _poly(d, [(26, 18), (58, 18), (72, 32), (72, 78), (26, 78)])
        for y in (44, 54, 64):
            d.rectangle([34 * k, y * k, 64 * k, (y + 3) * k], fill=GOLD)
    elif name == "gear":
        for a in range(0, 360, 45):
            r = math.radians(a); cx, cy = 48 + 28 * math.cos(r), 48 + 28 * math.sin(r)
            ell(cx - 7, cy - 7, cx + 7, cy + 7)
        ell(26, 26, 70, 70); ell(38, 38, 58, 58, fill=GOLD)
    elif name == "building":
        _poly(d, [(18, 36), (48, 18), (78, 36)]); rect(24, 40, 72, 44)
        for x in (28, 40, 52, 64):
            rect(x, 48, x + 6, 70)
        rect(20, 72, 76, 78)
    elif name == "bolt":
        _poly(d, [(56, 16), (28, 54), (46, 54), (38, 82), (70, 40), (50, 40)])
    elif name == "shield":
        _poly(d, [(48, 16), (74, 26), (72, 54), (48, 80), (24, 54), (22, 26)]); _poly(d, [(48, 26), (64, 33), (62, 52), (48, 68), (34, 52), (32, 33)], GOLD)
    elif name == "medical":
        rect(38, 20, 58, 76, 3); rect(20, 38, 76, 58, 3)
    elif name == "magnifier":
        ell(20, 20, 62, 62); ell(28, 28, 54, 54, fill=GOLD); line([(56, 56), (76, 76)], 9)
    elif name == "book":
        _poly(d, [(18, 28), (46, 34), (46, 76), (18, 70)]); _poly(d, [(78, 28), (50, 34), (50, 76), (78, 70)])
    elif name == "flag":
        rect(26, 18, 31, 80); _poly(d, [(31, 20), (74, 28), (31, 46)])
    elif name == "pin":
        ell(28, 18, 68, 58); _poly(d, [(32, 50), (64, 50), (48, 80)]); ell(40, 30, 56, 46, fill=GOLD)
    elif name == "calendar":
        rect(22, 26, 74, 76, 6); d.rectangle([22 * k, 26 * k, 74 * k, 40 * k], fill=INK)
        d.rectangle([28 * k, 46 * k, 68 * k, 70 * k], fill=GOLD); rect(32, 18, 38, 30, 2); rect(58, 18, 64, 30, 2)
    else:
        ell(30, 30, 66, 66)


def icon_image(name, size=76):
    """Gold disc + icon, transparent background, `size` px."""
    img = Image.new("RGBA", (BOX, BOX), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([10 * S, 10 * S, 86 * S, 86 * S], fill=GOLD)
    layer = Image.new("RGBA", (BOX, BOX), (0, 0, 0, 0))
    _draw(name, ImageDraw.Draw(layer))
    img.alpha_composite(layer)
    return img.resize((size, size), Image.LANCZOS)


EMOJI_FONTS = ["/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", "/usr/share/fonts/noto/NotoColorEmoji.ttf"]


def emoji_image(emoji, size=64):
    """Colour emoji from Noto Color Emoji, or None when the font is not installed."""
    from PIL import ImageFont
    for path in EMOJI_FONTS:
        if Path(path).is_file():
            try:
                f = ImageFont.truetype(path, 109)
                img = Image.new("RGBA", (136, 128), (0, 0, 0, 0))
                ImageDraw.Draw(img).text((0, 0), emoji, font=f, embedded_color=True)
                box = img.getbbox()
                return img.crop(box).resize((size, int(size * (box[3] - box[1]) / max(1, box[2] - box[0]))), Image.LANCZOS) if box else None
            except Exception:
                return None
    return None


def chip(icon, label, path, emoji=None, tag=""):
    """Frosted pill: icon (vector, plus colour emoji when available) + label (+ small tag). Even size. -> Path"""
    label = str(label).upper()[:26]
    f = _font(36)
    tf = _font(20)
    tw = int(f.getlength(label))
    tagw = int(tf.getlength(tag)) if tag else 0
    pad, ic = 14, 76
    emo = emoji_image(emoji, 48) if emoji else None
    width = pad + ic + 16 + max(tw, tagw) + 30 + (60 if emo else 0)
    width += width % 2
    height, m = 104, 12
    img = Image.new("RGBA", (width + 2 * m, height + 2 * m), (0, 0, 0, 0))
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([m + 3, m + 7, m + width, m + height + 4], radius=50, fill=(0, 0, 0, 150))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(8)))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([m, m, m + width - 1, m + height - 1], radius=50, fill=(10, 10, 10, 215), outline=(255, 214, 10, 240), width=2)
    img.alpha_composite(icon_image(icon, ic), (m + pad, m + (height - ic) // 2))
    tx = m + pad + ic + 16
    if tag:
        d.text((tx, m + 20), tag.upper(), font=tf, fill=(170, 170, 170, 255))
        d.text((tx, m + 46), label, font=f, fill=WHITE)
    else:
        d.text((tx, m + (height - 44) // 2), label, font=f, fill=WHITE)
    if emo:
        img.alpha_composite(emo, (m + width - 60, m + (height - emo.size[1]) // 2))
    w, h = img.size
    img = img.crop((0, 0, w - w % 2, h - h % 2))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return Path(path)


STOP = {"the", "and", "was", "were", "had", "has", "with", "that", "this", "for", "from", "into", "its", "their", "his", "her",
        "but", "not", "are", "been", "over", "out", "off", "all", "one", "she", "they"}
MAX_PER_SCENE = 3


def _label(sentence, word):
    """The matched narration word plus the next real word ('ship sailed'): both are spoken in the scene."""
    m = re.search(re.escape(word) + r"\W+([A-Za-z]{3,})", sentence, re.I)
    nxt = m.group(1) if m and m.group(1).lower() not in STOP else ""
    return f"{word} {nxt}".strip()


def attach(scenes, wd):
    """ex['chips'] = [{'png','cue'}] for every scene: up to 3 icon chips drawn from words the narrator really says
    (the date/place already have their own label). Never raises; a failed chip is just skipped."""
    made = 0
    for i, sc in enumerate(scenes):
        ex = sc.get("explain") if isinstance(sc.get("explain"), dict) else None
        if ex is None:
            ex = sc["explain"] = {}
        if ex.get("takeaways"):
            continue
        try:
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", str(sc.get("narration", ""))) if s.strip()]
            items, used = [], set()
            for s in sentences:
                for _, icon, emoji, word in match(s):
                    if icon in used or len(items) >= MAX_PER_SCENE:
                        continue
                    used.add(icon)
                    p = chip(icon, _label(s, word), Path(wd) / f"chip_{i:02d}_{icon}.png", emoji, "")
                    items.append({"png": str(p), "cue": word})
                    break
            if items:
                ex["chips"] = items
                made += len(items)
        except Exception as exc:
            print(f"chips skipped in scene {i + 1} ({type(exc).__name__})")
    print(f"motion chips: {made}")
    return made


def vehicle_for(text):
    """'ship' / 'plane' when the narration says the thing travels that way, else None (no icon is invented)."""
    t = str(text).lower()
    if re.search(r"\b(ship|liner|vessel|boat|sail\w*|voyage|steamer)\b", t):
        return "ship"
    if re.search(r"\b(plane|aircraft|flight|flew|flying|airliner)\b", t):
        return "plane"
    return None
