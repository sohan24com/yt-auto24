"""Real, licence-checked portraits of the people a documentary is about (for thumbnails).

Identity comes from the person's own English Wikipedia article and Wikidata entry, never
from guessing who is in a picture. Only deceased people are used, and only photos from
Wikimedia Commons under CC0, public domain or CC BY (same rule as the footage pool).
"""
import html
import io
import re

import requests
from PIL import Image

from .common import gemini

UA = {"User-Agent": "yt-auto24-docbot/1.0 (https://github.com/sohan24com/yt-auto24)"}
WIKIDATA = "https://www.wikidata.org/w/api.php"
WIKIPEDIA = "https://en.wikipedia.org/w/api.php"
COMMONS = "https://commons.wikimedia.org/w/api.php"
LICENSES = r"(?i)^(cc0|public domain|pd\b|cc by \d)"
MIN_SIDE = 400
MAX_BYTES = 20 << 20
# Titles containing these usually show something other than the person's face.
NOT_A_PORTRAIT = (r"(?i)\b(statue|bust|stamp|grave|tomb|plaque|signature|house|building|school|"
                  r"institute|medal|memorial|monument|coin|logo|letter|document|street|and|with|group)\b")
GENERIC = {"about", "after", "before", "story", "history", "invention", "discovery", "great", "first",
           "defined", "what", "which", "their", "this", "that", "from", "with", "were", "race",
           "mystery", "secret", "world", "into", "over", "when", "where", "does", "have"}


def _json(url, params):
    response = requests.get(url, params={**params, "format": "json"}, headers=UA, timeout=30)
    response.raise_for_status()
    return response.json()


def _tokens(text):
    return re.findall(r"[^\W\d_]{4,}", str(text).lower())


def named_people(topic, scenes):
    """Up to two central real people, each of whom the narration actually names."""
    narration = " ".join(str(s.get("narration", "")) for s in scenes)
    context = f"{topic.get('topic', '')} {topic.get('angle', '')} {narration}"
    prompt = f"""List the real people this documentary is mainly about (not organisations, not minor mentions).
Use each person's exact English Wikipedia article title. At most 2, most central first.
Return an empty list if the story centres on a place, object or event rather than particular people.
Return ONLY JSON: {{"people":[""]}}
Topic: {topic.get('topic', '')}
Angle: {topic.get('angle', '')}
Narration: {narration[:7000]}"""
    result = gemini(prompt, temperature=0.1, max_output_tokens=1024, max_completion_tokens=300)
    rows = result.get("people") if isinstance(result, dict) else None
    names = []
    for row in rows if isinstance(rows, list) else []:
        name = " ".join(row.split()) if isinstance(row, str) else ""
        parts = re.sub(r"\(.*?\)|,.*", "", name).split()
        while parts and parts[-1].rstrip(".").lower() in ("jr", "sr", "ii", "iii", "iv"):
            parts.pop()
        if (parts and name not in names and "|" not in name
                and re.search(r"(?i)\b" + re.escape(parts[-1]) + r"\b", context)):
            names.append(name)
    return names[:2]


def _claim(entity, prop):
    for claim in entity.get("claims", {}).get(prop, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if value:
            yield value


def lookup(name, topic):
    """Return (wikidata_id, main_image_filename) only for a verified, relevant, deceased human."""
    data = _json(WIKIDATA, {"action": "wbgetentities", "sites": "enwiki", "titles": name,
                            "props": "claims", "normalize": 1})
    for qid, entity in data.get("entities", {}).items():
        if not qid.startswith("Q"):
            continue
        human = any(isinstance(v, dict) and v.get("id") == "Q5" for v in _claim(entity, "P31"))
        if not human:
            print(f"thumbnail portrait skipped ({name}): not a person")
            return None
        if not any(True for _ in _claim(entity, "P570")):
            print(f"thumbnail portrait skipped ({name}): no recorded death date")
            return None
        # A namesake's article will not discuss this documentary's subject.
        page = _json(WIKIPEDIA, {"action": "query", "prop": "extracts", "exintro": 1, "explaintext": 1,
                                 "titles": name, "redirects": 1})
        intro = " ".join(p.get("extract", "") for p in page.get("query", {}).get("pages", {}).values())
        wanted = {w[:5] for w in _tokens(f"{topic.get('topic', '')} {topic.get('angle', '')}")
                  if w not in GENERIC and w not in _tokens(name)}
        if len(wanted & {w[:5] for w in _tokens(intro)}) < 2:
            print(f"thumbnail portrait skipped ({name}): article does not match this topic")
            return None
        return qid, next((v for v in _claim(entity, "P18") if isinstance(v, str)), None)
    print(f"thumbnail portrait skipped ({name}): no matching article")
    return None


def _usable(page):
    info = (page.get("imageinfo") or [{}])[0]
    if info.get("mime") not in ("image/jpeg", "image/png"):
        return None
    if min(info.get("width", 0), info.get("height", 0)) < MIN_SIDE:
        return None
    meta = info.get("extmetadata", {})
    licence = meta.get("LicenseShortName", {}).get("value", "")
    url = info.get("thumburl") or info.get("url")
    if not url or not re.match(LICENSES, licence):
        return None
    artist = re.sub(r"<[^>]+>", "", html.unescape(meta.get("Artist", {}).get("value", "")))
    artist = " ".join(artist.replace("<", "").replace(">", "").split())[:60] or "unknown"
    return {"url": url, "license": licence, "artist": artist,
            "license_url": meta.get("LicenseUrl", {}).get("value", ""),
            "page": info.get("descriptionurl", "")}


def _candidates(name, qid, main_image):
    """The article's main image first, then Commons files tagged as depicting this person."""
    query = {"action": "query", "prop": "imageinfo", "iiprop": "url|extmetadata|size|mime",
             "iiurlwidth": 1280}
    if main_image:
        data = _json(COMMONS, {**query, "titles": "File:" + main_image})
        yield from data.get("query", {}).get("pages", {}).values()
    data = _json(COMMONS, {**query, "generator": "search", "gsrnamespace": 6, "gsrlimit": 20,
                           "gsrsearch": f"haswbstatement:P180={qid}"})
    pages = sorted(data.get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
    surname = re.sub(r"\(.*?\)|,.*", "", name).split()[-1].lower()
    for page in pages:
        title = page.get("title", "").replace("_", " ")
        if surname in title.lower() and not re.search(NOT_A_PORTRAIT, title):
            yield page


def _image(url):
    response = requests.get(url, headers=UA, timeout=60)
    response.raise_for_status()
    if len(response.content) > MAX_BYTES:
        raise ValueError("image too large")
    image = Image.open(io.BytesIO(response.content)).convert("RGB")
    if min(image.size) < MIN_SIDE:
        raise ValueError("image too small")
    return image


def find_portraits(topic, scenes):
    """Return (portraits, story_names_real_people). Never raises for a missing photo."""
    names = named_people(topic, scenes)
    portraits = []
    for name in names:
        try:
            found = lookup(name, topic)
            if not found:
                continue
            for page in _candidates(name, *found):
                photo = _usable(page)
                if not photo:
                    continue
                label = re.sub(r"\s*\(.*?\)", "", name).split(",")[0]
                title = page.get("title", "").replace("File:", "")[:70]
                credit = (f"{label}: {title} - {photo['artist']} ({photo['license']}"
                          f"{' ' + photo['license_url'] if photo['license_url'] else ''}), "
                          f"cropped, via Wikimedia Commons {photo['page']}").strip()
                portraits.append({"name": label, "image": _image(photo["url"]), "credit": credit,
                                  "license": photo["license"], "source_url": photo["page"]})
                break
            else:
                print(f"thumbnail portrait skipped ({name}): no CC0/public-domain/CC BY photo")
        except Exception as exc:
            print(f"thumbnail portrait skipped ({name}): {type(exc).__name__}")
    print(f"thumbnail portraits: {len(portraits)} of {len(names)} named people")
    return portraits, bool(names)
