"""Draws the teaching panels (pie, line, 3D columns, Q&A, pros/cons, risk, cutaway) as transparent PNGs in the
black / white / gold theme. Size 648x520 at x=1176 keeps everything inside the 16:9 title-safe area. Text is fitted to
its box, never clipped. Multi-stage panels return cumulative images (stage k shows everything up to k)."""
import math
from pathlib import Path

from PIL import Image, ImageDraw

from .mapview import _font

W, H = 648, 520          # content width / default plot height; the saved card is W+28 wide and as tall as its content
GOLD, WHITE, GREY, DARK = (255, 214, 10, 255), (255, 255, 255, 255), (170, 170, 170, 255), (24, 24, 24, 255)
SHADES = [(255, 214, 10, 255), (235, 235, 235, 255), (190, 150, 10, 255), (140, 140, 140, 255), (255, 240, 150, 255)]


TALL = 980


def _card(title, tag=""):
    """A transparent working canvas; _save() draws the frosted-glass card around what was drawn, cropped to its
    content (no empty space). Content is laid out from y=96 downwards."""
    img = Image.new("RGBA", (W, TALL), (0, 0, 0, 0))
    img.panel_title, img.panel_tag = title, tag
    return img, ImageDraw.Draw(img)


def _finish(layer):
    """Glass card (translucent black, gold frame + accent bar, soft shadow) sized to the drawn content."""
    from PIL import ImageFilter
    bbox = layer.crop((0, 90, W, TALL)).getchannel("A").getbbox()
    bottom = 90 + bbox[3] if bbox else 200
    height = max(230, min(TALL, bottom + 34))
    height += height % 2                     # even size: the video is 4:2:0 and crops to even numbers
    pad = 14
    card = Image.new("RGBA", (W + 2 * pad, height + 2 * pad), (0, 0, 0, 0))
    shadow = Image.new("RGBA", card.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([pad + 4, pad + 8, pad + W - 4, pad + height], radius=20, fill=(0, 0, 0, 150))
    card.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(9)))
    d = ImageDraw.Draw(card)
    d.rounded_rectangle([pad, pad, pad + W - 1, pad + height - 1], radius=18, fill=(10, 10, 10, 205), outline=(255, 214, 10, 235), width=2)
    d.rounded_rectangle([pad, pad + 18, pad + 7, pad + 62], radius=3, fill=GOLD)           # accent bar
    title = layer.panel_title.upper()
    tag = layer.panel_tag
    f = _fit_font(title, 34, W - 70 - (150 if tag else 0))
    d.text((pad + 28, pad + 20), title, font=f, fill=GOLD)
    if tag:
        tf = _font(20)
        d.text((pad + W - 26 - tf.getlength(tag), pad + 30), tag, font=tf, fill=GREY)
    d.rectangle([pad + 28, pad + 68, pad + W - 28, pad + 69], fill=(255, 214, 10, 150))
    card.alpha_composite(layer.crop((0, 0, W, height)), (pad, pad))
    return card


def _vgrad(d, box, top, bottom):
    x0, y0, x1, y1 = [int(v) for v in box]
    span = max(1, y1 - y0)
    for y in range(y0, y1):
        t = (y - y0) / span
        d.line([(x0, y), (x1, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,))


def _fit_font(text, size, width, minimum=16):
    while size > minimum and _font(size).getlength(text) > width:
        size -= 1
    return _font(size)


def _wrap(d, text, font, width):
    lines, cur = [], ""
    for word in str(text).split():
        trial = (cur + " " + word).strip()
        if d.textlength(trial, font=font) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    return lines + ([cur] if cur else [])


def _block(d, xy, text, width, height, size, fill=WHITE, minimum=18):
    """Wrapped text that shrinks until it fits the box; returns the y just below it."""
    x, y = xy
    while True:
        font = _font(size)
        lines = _wrap(d, text, font, width)
        lh = int(size * 1.3)
        if (len(lines) * lh <= height and all(d.textlength(l, font=font) <= width for l in lines)) or size <= minimum:
            break
        size -= 2
    for k, line in enumerate(lines):
        d.text((x, y + k * lh), line, font=font, fill=fill)
    return y + len(lines) * lh


def _save(img, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    _finish(img).save(path)
    return str(path)


def pie(data, path):
    items = data["items"]
    img, d = _card(data["title"], "SHARE")
    S = 3
    cx, cy, r = 180, 300, 130
    pie_img = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
    pd = ImageDraw.Draw(pie_img)
    start, rows = -90.0, []
    shares = [i["share"] for i in items]
    for k, share in enumerate(shares):
        end = start + 360 * share
        pd.pieslice([(cx - r) * S, (cy - r) * S, (cx + r) * S, (cy + r) * S], start, end, fill=SHADES[k % 5],
                    outline=(0, 0, 0, 255), width=3 * S // 2)
        start = end
    pie_img = pie_img.resize((W, H), Image.LANCZOS)
    img.alpha_composite(pie_img, (0, 0))
    d = ImageDraw.Draw(img)
    total = sum(shares)
    if total < 0.995:                                    # the rest of the circle is simply not described
        d.text((cx - 60, cy + r + 18), "rest: not stated", font=_font(20), fill=GREY)
    lx, ly = 360, 110
    for k, it in enumerate(items):
        y = ly + k * 70
        d.rectangle([lx, y + 6, lx + 26, y + 32], fill=SHADES[k % 5])
        d.text((lx + 40, y), it["label"], font=_fit_font(it["label"], 28, W - lx - 70), fill=WHITE)
        text = f"{it['value']}" + ("" if it["pct"] else f"  ({it['share'] * 100:.0f}%)")
        d.text((lx + 40, y + 32), text, font=_fit_font(text, 24, W - lx - 70), fill=GOLD)
    return _save(img, path)


def line(data, path):
    pts = data["points"]
    img, d = _card(data["title"], ("AREA " if data.get("style") == "area" else "") + data.get("unit", "").upper())
    x0, x1, y0, y1 = 96, W - 50, 118, H - 96
    ys = [p["yn"] for p in pts]
    lo, hi = min(0.0, min(ys)), max(ys)
    span = (hi - lo) or 1.0
    for g in range(5):
        gy = y1 - (y1 - y0) * g / 4
        d.line([(x0, gy), (x1, gy)], fill=(60, 60, 60, 255), width=1)
    d.line([(x0, y0), (x0, y1)], fill=GREY, width=2)
    d.line([(x0, y1), (x1, y1)], fill=GREY, width=2)
    xs_n = [p["xn"] for p in pts]
    xr = (xs_n[-1] - xs_n[0]) or 1.0
    xy = [(x0 + 30 + (x1 - x0 - 60) * (p["xn"] - xs_n[0]) / xr, y1 - (y1 - y0 - 30) * (p["yn"] - lo) / span) for p in pts]
    if data.get("style") == "area":                      # filled area under the same validated points
        d.polygon(xy + [(xy[-1][0], y1), (xy[0][0], y1)], fill=(255, 214, 10, 70))
    d.line(xy, fill=GOLD, width=6, joint="curve")
    for (px, py), p in zip(xy, pts):
        d.ellipse([px - 9, py - 9, px + 9, py + 9], fill=GOLD, outline=(0, 0, 0, 255), width=2)
        f = _fit_font(p["y"], 26, 110)
        d.text((px - d.textlength(p["y"], font=f) / 2, py - 42), p["y"], font=f, fill=WHITE)
        fx = _fit_font(p["x"], 24, 100)
        d.text((px - d.textlength(p["x"], font=fx) / 2, y1 + 12), p["x"], font=fx, fill=GREY)
    return _save(img, path)


def bars3d(data, path):
    """3D columns (gradient front, shaded side, lit top, floor shadow and grid) for 3-4 numbers from the narration."""
    items = data["items"]
    img, d = _card(data["title"], "3D")
    n = len(items)
    base, top = H - 110, 170
    slot = (W - 70) / n
    bw, depth = min(104, slot * 0.58), 30
    peak = max(i["number"] for i in items)
    for g in range(1, 5):                                           # back-wall grid
        gy = base - (base - top) * g / 4
        d.line([(40, gy), (W - 40, gy)], fill=(58, 58, 58, 255), width=1)
    for k, it in enumerate(items):
        bx = 38 + slot * k + (slot - bw) / 2
        h = max(20.0, (base - top) * it["number"] / peak)
        c = SHADES[k % 5][:3]
        d.ellipse([bx - 6, base - 10, bx + bw + depth + 8, base + 14], fill=(0, 0, 0, 120))      # contact shadow
        _vgrad(d, (bx, base - h, bx + bw, base), tuple(min(255, int(v * 1.12)) for v in c), tuple(int(v * 0.72) for v in c))
        side = tuple(int(v * 0.5) for v in c) + (255,)
        topc = tuple(min(255, int(v * 1.28)) for v in c) + (255,)
        d.polygon([(bx + bw, base), (bx + bw + depth, base - depth), (bx + bw + depth, base - h - depth), (bx + bw, base - h)], fill=side)
        d.polygon([(bx, base - h), (bx + bw, base - h), (bx + bw + depth, base - h - depth), (bx + depth, base - h - depth)], fill=topc)
        d.line([(bx, base - h), (bx + bw, base - h)], fill=(255, 255, 255, 140), width=2)
        f = _fit_font(it["value"], 34, slot)
        d.text((bx + bw / 2 - d.textlength(it["value"], font=f) / 2, base - h - depth - 46), it["value"], font=f, fill=WHITE)
        fl = _fit_font(it["label"], 25, slot - 4)
        d.text((bx + bw / 2 - d.textlength(it["label"], font=fl) / 2, base + 22), it["label"], font=fl, fill=GREY)
    d.line([(30, base), (W - 30, base)], fill=GREY, width=2)
    return _save(img, path)


def qa(data, path):
    out = []
    for stage in (0, 1):
        img, d = _card("Question and answer")
        d.text((30, 96), "QUESTION", font=_font(24), fill=GOLD)
        y = _block(d, (30, 134), data["question"], W - 60, 150, 38)
        if stage:
            d.rectangle([30, y + 20, W - 31, y + 22], fill=(70, 70, 70, 255))
            d.text((30, y + 40), "ANSWER", font=_font(24), fill=GOLD)
            _block(d, (30, y + 78), data["answer"], W - 60, H - y - 110, 38, fill=GOLD)
        out.append(_save(img, str(path).replace(".png", f"_{stage}.png")))
    return out


def proscons(data, path):
    out = []
    colw = (W - 84) // 2
    for stage in (0, 1):
        img, d = _card(data["title"])
        for col, (key, head, mark) in enumerate((("pros", "ADVANTAGES", "+"), ("cons", "DISADVANTAGES", "−"))):
            if col > stage:
                continue
            x = 28 + col * (colw + 28)
            d.text((x, 92), head, font=_fit_font(head, 26, colw), fill=GOLD if col == 0 else WHITE)
            y = 142
            for text in data[key]:
                d.text((x, y), mark, font=_font(34), fill=GOLD)
                y = _block(d, (x + 34, y), text, colw - 40, 110, 28) + 22
        out.append(_save(img, str(path).replace(".png", f"_{stage}.png")))
    return out


def risk(data, path):
    items = data["items"]
    out = []
    for stage in range(len(items)):
        img, d = _card(data["title"])
        for k in range(stage + 1):
            it = items[k]
            y = 92 + k * 105
            if it["level"]:
                fill = {"HIGH": GOLD, "MEDIUM": None, "LOW": (90, 90, 90, 255)}[it["level"]]
                d.rounded_rectangle([28, y + 4, 128, y + 40], radius=6, fill=fill, outline=GOLD, width=2)
                d.text((78 - d.textlength(it["level"], font=_font(20)) / 2, y + 12), it["level"], font=_font(20),
                       fill=(0, 0, 0, 255) if it["level"] == "HIGH" else WHITE)
            tx = 146 if it["level"] else 28
            d.text((tx, y), it["risk"], font=_fit_font(it["risk"], 28, W - tx - 30), fill=WHITE)
            d.text((tx, y + 40), "→ " + it["effect"], font=_fit_font("→ " + it["effect"], 24, W - tx - 30), fill=GOLD)
        out.append(_save(img, str(path).replace(".png", f"_{stage}.png")))
    return out


def cutaway(data, path):
    """Schematic cross-section: shaded strata with texture, a surface line and an order bracket. Layers and their
    order come from the narration; sizes are NOT to scale (tagged SCHEMATIC)."""
    import random
    layers = data["layers"]
    img, d = _card(data["title"], "SCHEMATIC")
    top, bottom, x0, x1 = 112, H - 20, 70, W - 28
    band = (bottom - top) / len(layers)
    rnd = random.Random(len(layers) * 7 + len(data["title"]))
    for k, layer in enumerate(layers):
        y = top + band * k
        gold = k % 2 == 0
        c0 = (255, 214, 10) if gold else (62, 62, 62)
        c1 = (200, 160, 8) if gold else (36, 36, 36)
        _vgrad(d, (x0, y + 2, x1, y + band - 2), c0, c1)
        for _ in range(26):                                         # strata texture
            tx, ty = rnd.randint(x0 + 6, x1 - 6), rnd.randint(int(y) + 6, int(y + band) - 6)
            d.ellipse([tx, ty, tx + 3, ty + 2], fill=(0, 0, 0, 70) if gold else (255, 255, 255, 40))
        colour = (0, 0, 0, 255) if gold else WHITE
        d.text((x0 + 22, y + band / 2 - 24), layer["label"], font=_fit_font(layer["label"], 32, 250), fill=colour)
        if layer["note"]:
            _block(d, (x0 + 290, y + band / 2 - 30), layer["note"], x1 - x0 - 290 - 20, int(band) - 14, 24, fill=colour, minimum=16)
    d.line([(x0, top), (x1, top)], fill=WHITE, width=3)                 # surface
    d.line([(44, top + 8), (44, bottom - 8)], fill=GREY, width=3)       # order bracket (top -> bottom)
    d.polygon([(44, bottom - 2), (36, bottom - 18), (52, bottom - 18)], fill=GREY)
    return _save(img, path)


RENDER = {"pie": pie, "line": line, "qa": qa, "proscons": proscons, "risk": risk, "cutaway": cutaway}


def attach(scenes, wd):
    """Render ex['panel_pngs'] for every scene that kept one panel after scheduling. Never raises."""
    made = 0
    for i, sc in enumerate(scenes):
        ex = sc.get("explain") if isinstance(sc.get("explain"), dict) else None
        if not ex:
            continue
        try:
            chart = ex.get("chart")
            if isinstance(chart, dict) and chart.get("style3d") and len(chart.get("items") or []) >= 3:
                ex["panel_pngs"] = [bars3d(chart, Path(wd) / f"panel_{i:02d}_3d.png")]
                ex.pop("chart")
                made += 1
                continue
            for key, fn in RENDER.items():
                if isinstance(ex.get(key), dict):
                    result = fn(ex[key], Path(wd) / f"panel_{i:02d}_{key}.png")
                    ex["panel_pngs"] = result if isinstance(result, list) else [result]
                    made += 1
                    break
        except Exception as exc:
            print(f"panel skipped in scene {i + 1} ({type(exc).__name__})")
    print(f"teaching panels: {made}")
    return made
