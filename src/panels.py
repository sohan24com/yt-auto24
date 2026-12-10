"""Draws the teaching panels (pie, line, 3D columns, Q&A, pros/cons, risk, cutaway) as transparent PNGs in the
black / white / gold theme. Size 648x520 at x=1176 keeps everything inside the 16:9 title-safe area. Text is fitted to
its box, never clipped. Multi-stage panels return cumulative images (stage k shows everything up to k)."""
import math
from pathlib import Path

from PIL import Image, ImageDraw

from .mapview import _font

W, H = 648, 520
GOLD, WHITE, GREY, DARK = (255, 214, 10, 255), (255, 255, 255, 255), (170, 170, 170, 255), (24, 24, 24, 255)
SHADES = [(255, 214, 10, 255), (235, 235, 235, 255), (190, 150, 10, 255), (140, 140, 140, 255), (255, 240, 150, 255)]


def _card(title, tag=""):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W - 1, H - 1], fill=GOLD)
    d.rectangle([4, 4, W - 5, H - 5], fill=(0, 0, 0, 238))
    f = _fit_font(title.upper(), 34, W - 60 - (150 if tag else 0))
    d.text((26, 20), title.upper(), font=f, fill=GOLD)
    if tag:
        tf = _font(20)
        d.text((W - 26 - tf.getlength(tag), 30), tag, font=tf, fill=GREY)
    d.rectangle([26, 66, W - 27, 68], fill=GOLD)
    return img, d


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
    img.save(path)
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
    img, d = _card(data["title"], data.get("unit", "").upper())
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
    d.line(xy, fill=GOLD, width=6, joint="curve")
    for (px, py), p in zip(xy, pts):
        d.ellipse([px - 9, py - 9, px + 9, py + 9], fill=GOLD, outline=(0, 0, 0, 255), width=2)
        f = _fit_font(p["y"], 26, 110)
        d.text((px - d.textlength(p["y"], font=f) / 2, py - 42), p["y"], font=f, fill=WHITE)
        fx = _fit_font(p["x"], 24, 100)
        d.text((px - d.textlength(p["x"], font=fx) / 2, y1 + 12), p["x"], font=fx, fill=GREY)
    return _save(img, path)


def bars3d(data, path):
    """3D-style columns (front, side and top faces) for 3-4 numbers from the narration."""
    items = data["items"]
    img, d = _card(data["title"], "3D")
    n = len(items)
    base, top = H - 100, 150
    slot = (W - 70) / n
    bw, depth = min(100, slot * 0.58), 26
    peak = max(i["number"] for i in items)
    for k, it in enumerate(items):
        bx = 36 + slot * k + (slot - bw) / 2
        h = max(18.0, (base - top) * it["number"] / peak)
        c = SHADES[k % 5]
        side = tuple(int(v * 0.6) for v in c[:3]) + (255,)
        topc = tuple(min(255, int(v * 1.15)) for v in c[:3]) + (255,)
        d.polygon([(bx, base), (bx + bw, base), (bx + bw, base - h), (bx, base - h)], fill=c)
        d.polygon([(bx + bw, base), (bx + bw + depth, base - depth), (bx + bw + depth, base - h - depth), (bx + bw, base - h)], fill=side)
        d.polygon([(bx, base - h), (bx + bw, base - h), (bx + bw + depth, base - h - depth), (bx + depth, base - h - depth)], fill=topc)
        f = _fit_font(it["value"], 30, slot)
        d.text((bx + bw / 2 - d.textlength(it["value"], font=f) / 2, base - h - depth - 40), it["value"], font=f, fill=WHITE)
        fl = _fit_font(it["label"], 24, slot - 4)
        d.text((bx + bw / 2 - d.textlength(it["label"], font=fl) / 2, base + 14), it["label"], font=fl, fill=GREY)
    d.line([(26, base), (W - 26, base)], fill=GREY, width=2)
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
    layers = data["layers"]
    img, d = _card(data["title"], "SCHEMATIC")
    top, bottom = 96, H - 28
    band = (bottom - top) / len(layers)
    for k, layer in enumerate(layers):
        y = top + band * k
        shade = 40 + k * 22
        fill = (shade, shade, shade, 255) if k % 2 else (255, 214, 10, 235)
        dark = k % 2 == 1
        d.rectangle([28, y + 2, W - 29, y + band - 2], fill=fill, outline=(0, 0, 0, 255))
        colour = WHITE if dark else (0, 0, 0, 255)
        d.text((46, y + band / 2 - 24), layer["label"], font=_fit_font(layer["label"], 32, 250), fill=colour)
        if layer["note"]:
            _block(d, (310, y + band / 2 - 30), layer["note"], W - 310 - 40, int(band) - 14, 24, fill=colour, minimum=16)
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
