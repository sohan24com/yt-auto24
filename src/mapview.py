"""Small location maps from public-domain Natural Earth data (no network, no model coordinates).

A place name from the script is looked up in the bundled tables (cities, then countries). If it cannot be
found, no map is drawn - a coordinate is never guessed.
"""
import json
import math
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

GEO = Path(__file__).resolve().parent.parent / "assets" / "geo"
SIZE = (560, 340)
FONTS = ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "DejaVuSans-Bold.ttf")


@lru_cache(maxsize=None)
def _load(name):
    return json.loads((GEO / name).read_text(encoding="utf-8"))


def _font(size):
    for f in FONTS:
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _norm(text):
    return " ".join(str(text).lower().replace(".", " ").split())


def resolve(place):
    """{'kind', 'name', 'lat', 'lon', 'country'} for a place string, or None."""
    parts = [_norm(p) for p in str(place or "").replace("/", ",").split(",") if p.strip()]
    if not parts:
        return None
    full = " " + _norm(place) + " "
    best = None
    for name, adm0, adm1, lat, lon, pop in _load("places_50m.json"):
        if _norm(name) not in parts[:2]:
            continue
        score = (1 if _norm(adm0 or "") and f" {_norm(adm0)} " in full else 0,
                 1 if _norm(adm1 or "") and f" {_norm(adm1)} " in full else 0, pop)
        if best is None or score > best[0]:
            best = (score, {"kind": "city", "name": name, "lat": lat, "lon": lon, "country": adm0})
    if best:
        return best[1]
    for row in _load("countries_50m.json"):
        names = {_norm(row["name"] or ""), _norm(row["admin"] or "")}
        aliases = {"usa": "united states of america", "us": "united states of america", "united states": "united states of america",
                   "uk": "united kingdom", "russia": "russia"}
        if any(aliases.get(p, p) in names for p in parts):
            main = max(row["polys"], key=lambda poly: (max(q[0] for q in poly[0]) - min(q[0] for q in poly[0])) *
                       (max(q[1] for q in poly[0]) - min(q[1] for q in poly[0])))
            lons = [pt[0] for pt in main[0]]
            lats = [pt[1] for pt in main[0]]
            return {"kind": "country", "name": row["name"], "lat": (min(lats) + max(lats)) / 2,
                    "lon": (min(lons) + max(lons)) / 2, "country": row["admin"],
                    "bbox": (min(lons), min(lats), max(lons), max(lats))}
    return None


def _window(info):
    w, h = SIZE
    lat0, lon0 = info["lat"], info["lon"]
    if info["kind"] == "country":
        x0, y0, x1, y1 = info["bbox"]
        lon_span = max(8.0, min(70.0, (x1 - x0) * 1.5))
        lat_span = max(5.0, (y1 - y0) * 1.5)
    else:
        lon_span, lat_span = 16.0, 0.0
    k = math.cos(math.radians(max(-70, min(70, lat0))))
    lat_span = max(lat_span, lon_span * k * h / w)
    lon_span = max(lon_span, lat_span * w / h / k)
    lon_span = min(lon_span, 340.0)
    return lat0, lon0, lon_span, k


def render(info, path):
    """Draw a 560x340 RGBA inset map with a pin and a name tag. Returns the path."""
    w, h = SIZE
    lat0, lon0, lon_span, k = _window(info)
    scale = w / lon_span

    def px(lon, lat):
        return ((lon - lon0) * scale + w / 2, h / 2 - (lat - lat0) * scale / k)

    img = Image.new("RGBA", (w, h), (16, 30, 48, 255))
    d = ImageDraw.Draw(img)
    for poly in _load("land_50m.json"):
        xs = [p[0] for p in poly[0]]
        ys = [p[1] for p in poly[0]]
        if max(xs) < lon0 - lon_span or min(xs) > lon0 + lon_span:
            continue
        if max(ys) < lat0 - lon_span or min(ys) > lat0 + lon_span:
            continue
        pts = [px(*p) for p in poly[0]]
        if len(pts) >= 3:
            d.polygon(pts, fill=(72, 86, 98, 255))
    target = _norm(info.get("country") or "")
    for row in _load("countries_50m.json"):
        hit = _norm(row["admin"] or "") == target
        for poly in row["polys"]:
            ring = poly[0]
            if max(p[0] for p in ring) < lon0 - lon_span or min(p[0] for p in ring) > lon0 + lon_span:
                continue
            pts = [px(*p) for p in ring]
            if len(pts) >= 3:
                if hit:
                    d.polygon(pts, fill=(110, 124, 136, 255))
                d.line(pts + [pts[0]], fill=(150, 162, 172, 255) if hit else (96, 110, 122, 255), width=1)
    x, y = px(info["lon"], info["lat"])
    if info["kind"] == "city":
        for r, a in ((26, 70), (16, 120)):
            d.ellipse([x - r, y - r, x + r, y + r], outline=(255, 214, 0, a), width=3)
        d.ellipse([x - 8, y - 8, x + 8, y + 8], fill=(255, 214, 0, 255), outline=(0, 0, 0, 255), width=2)
    font = _font(26)
    label = str(info["name"]).upper()
    tw = d.textlength(label, font=font)
    lx = min(max(10, x - tw / 2), w - tw - 24)
    ly = y + 22 if y + 22 + 38 < h else y - 62
    if info["kind"] == "country":
        ly = h - 52
        lx = (w - tw - 14) / 2
    d.rounded_rectangle([lx - 8, ly - 4, lx + tw + 8, ly + 36], radius=8, fill=(0, 0, 0, 205))
    d.text((lx, ly), label, font=font, fill=(255, 214, 0, 255))
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=18, fill=255)
    out.paste(img, (0, 0), mask)
    ImageDraw.Draw(out).rounded_rectangle([0, 0, w - 1, h - 1], radius=18, outline=(255, 255, 255, 230), width=3)
    out.save(path)
    return path


def attach(scenes, wd, limit=6):
    """Render a map for scenes whose place can be found; sets scene['explain']['map_png']. Never raises."""
    made, last = 0, None
    try:
        for i, scene in enumerate(scenes):
            ex = scene.get("explain") if isinstance(scene.get("explain"), dict) else None
            place = (ex or {}).get("place")
            if not place or place == last or made >= limit:
                continue
            info = resolve(place)
            if not info:
                continue
            ex["map_png"] = str(render(info, Path(wd) / f"map_{i:02d}.png"))
            last, made = place, made + 1
        print(f"location maps: {made}")
    except Exception as exc:
        print(f"location maps skipped ({type(exc).__name__})")
    return made
