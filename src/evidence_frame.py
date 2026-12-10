"""Evidence Frame: a real archive photo or record from the footage already gathered for the video, shown in a
black/gold frame on the right with its true source and licence. Nothing is generated or invented - no real,
licensed image means no frame. The caption holds only the source name, the licence and (when the planner grounded
one) the scene's date."""
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from .mapview import _font

W, H = 560, 410
GOLD, WHITE, BLACK = (255, 214, 10, 255), (255, 255, 255, 255), (0, 0, 0, 255)
REAL_SOURCES = ("Wikimedia Commons", "Library of Congress", "Wellcome Collection", "Openverse", "NASA",
                "Internet Archive", "Smithsonian", "Europeana", "Metropolitan Museum", "Art Institute", "Rijksmuseum")
LICENSES_OK = ("allowed_public_domain", "allowed_attribution")


def is_evidence(asset):
    """A real archive image: never generated, illustrative stock, a context card or an unreviewed licence."""
    if not isinstance(asset, dict) or asset.get("kind") != "image":
        return False
    if any(asset.get(k) for k in ("is_illustration", "is_generated_graphic", "is_context_fallback", "illustrative")):
        return False
    if asset.get("license_status") not in LICENSES_OK:
        return False
    if not any(str(asset.get("source", "")).startswith(s) for s in REAL_SOURCES):
        return False
    return Path(str(asset.get("path", ""))).is_file()


def _short_source(asset):
    source = re.sub(r"\s*/\s*.*$", "", str(asset.get("source", ""))).strip()
    return source or "Archive"


def render(asset, path, date=""):
    """Framed photo + gold 'EVIDENCE' tab + one caption line (source · licence · date). Returns the PNG path."""
    photo = ImageOps.exif_transpose(Image.open(asset["path"])).convert("RGB")
    box_w, box_h = W - 36, H - 56 - 62
    photo = ImageOps.fit(photo, (box_w, box_h), Image.LANCZOS, centering=(0.5, 0.4))
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W - 1, H - 1], fill=GOLD)
    d.rectangle([5, 5, W - 6, H - 6], fill=BLACK)
    img.paste(photo.convert("RGBA"), (18, 56))
    d.rectangle([5, 5, W - 6, 50], fill=GOLD)
    d.text((20, 12), "EVIDENCE", font=_font(28), fill=BLACK)
    licence = "Public domain" if asset.get("license_status") == "allowed_public_domain" else str(asset.get("license") or "Licensed")
    parts = [_short_source(asset), licence[:24]] + ([date] if date else [])
    line = "  ·  ".join(parts)
    font = _font(22)
    while d.textlength(line, font=font) > W - 40 and font.size > 14:
        font = _font(font.size - 1)
    d.text((20, H - 50), line, font=font, fill=WHITE)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return str(path)


def attach(scenes, assets_by_scene, wd, limit=2):
    """Sets scene['explain']['evidence_png'] on up to `limit` scenes (never the hook) that have a real archive
    image and nothing else crowding the right side. Never raises."""
    made = 0
    try:
        for i, (scene, assets) in enumerate(zip(scenes, assets_by_scene)):
            if i == 0 or made >= limit:
                continue
            ex = scene.get("explain") if isinstance(scene.get("explain"), dict) else None
            if ex is None or any(ex.get(k) for k in ("timeline", "board", "chart", "chain", "flow", "scale", "casefile", "takeaways", "panel_pngs")):
                continue
            if any(sc.get("explain", {}).get("evidence_png") for sc in scenes[max(0, i - 1):i] if isinstance(sc.get("explain"), dict)):
                continue
            asset = next((a for a in assets if is_evidence(a)), None)
            if asset:
                ex["evidence_png"] = render(asset, Path(wd) / f"evidence_{i:02d}.png", str(ex.get("date") or ""))
                made += 1
        print(f"evidence frames: {made}")
    except Exception as exc:
        print(f"evidence frames skipped ({type(exc).__name__})")
    return made
