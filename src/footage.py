"""Footage that matches what the narrator says.
One search query per SHOT (written from the sentence spoken during that shot), results re-ranked by how well
their tags/title match the query, plus real photos of real places from Wikimedia Commons (CC0 / public
domain / CC BY only, with attribution added to the description)."""
import hashlib
from . import relevance as RELEVANCE
import html, os, random, re, requests, subprocess, time
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pathlib import Path
from urllib.parse import quote

FALLBACK = ["bright documentary landscape", "old map parchment", "daylight observatory", "mountains in daylight", "sunlit ancient architecture"]
STOP = set("the and with for from over under into this that were was are his her their its they them have has had "
           "been will would could then than when what which while about after before video stock footage".split())
SPACE_WORDS = ("space", "planet", "star", "galaxy", "moon", "mars", "earth", "sun", "astronaut", "rocket",
               "telescope", "nebula", "satellite", "orbit", "comet", "cosmos", "universe", "solar")
# NASA also holds Earth-observation, ocean, storm and volcano imagery, so those topics may use it too.
NASA_WORDS = SPACE_WORDS + ("hurricane", "storm", "volcano", "eruption", "earthquake", "tsunami", "wildfire",
                            "glacier", "ice", "climate", "ocean", "flood", "drought", "aurora", "weather",
                            "cyclone", "aerial", "coast", "island", "desert", "forest", "rainforest")
UA = {"User-Agent": "yt-auto24-docbot/1.0 (https://github.com/sohan24com/yt-auto24)"}

credits = set()
attributions = []
_cache = {}
_all = []              # every downloaded asset (for last-resort reuse)
_content_hashes = {}   # media bytes -> first asset id; catches cross-provider duplicates
_wiki_used = [0]
_last_pixabay = [0.0]
_loc_catalog = None
_loc_cache = {}


_historical_flag = [False]


def set_historical(flag):
    """Historical topics never use modern stock footage (it cannot show the past)."""
    _historical_flag[0] = bool(flag)


def historical():
    return _historical_flag[0]


def reset():
    """Call at the start of every build: drop state from an earlier attempt (its files are deleted)."""
    credits.clear()
    attributions.clear()
    _all.clear()
    _content_hashes.clear()
    _wiki_used[0] = 0
    _historical_flag[0] = False
    _provider_stats.clear()
    _http_codes.clear()


def _key(name):
    return os.environ.get(name, "").strip()


# Per-build diagnostics: how many searches each archive made, how many candidates came back, and the HTTP codes
# the host answered with (a rejected key shows as 401/403, a bad query as 400), so a silent source is visible.
_provider_stats = {}
_http_codes = {}
ARCHIVE_PROVIDERS = {"_smithsonian": "Smithsonian", "_europeana": "Europeana", "_dvids": "DVIDS"}


def _note_http(host, status):
    codes = _http_codes.setdefault(host, {})
    codes[status] = codes.get(status, 0) + 1


def _counted(provider, query):
    """Run a provider and record how many candidates it returned. Same result, never raises."""
    results = provider(query)
    name = ARCHIVE_PROVIDERS.get(getattr(provider, "__name__", ""))
    if name:
        row = _provider_stats.setdefault(name, [0, 0])
        row[0] += 1
        row[1] += len(results or [])
    return results


def provider_report():
    """One log line per configured archive: searches, candidates, shots won, HTTP codes. Never prints keys."""
    hosts = {"Smithsonian": "api.si.edu", "Europeana": "api.europeana.eu", "DVIDS": "api.dvidshub.net"}
    envs = {"Smithsonian": "SMITHSONIAN_API_KEY", "Europeana": "EUROPEANA_API_KEY", "DVIDS": "DVIDS_API_KEY"}
    lines = []
    for name, host in hosts.items():
        if not _key(envs[name]):
            lines.append(f"archive {name}: no key set")
            continue
        searches, found = _provider_stats.get(name, [0, 0])
        won = sum(1 for a in _all if str(a.get("source", "")).startswith(name))
        lines.append(f"archive {name}: searches {searches}, candidates {found}, used {won}, "
                     f"http {dict(sorted(_http_codes.get(host, {}).items())) or 'none'}")
    return lines


def _words(text):
    return {w for w in re.findall(r"[a-z]{3,}", (text or "").lower()) if w not in STOP}


def _score(query, text):
    return len(_words(query) & _words(text))


_veto_context = [""]          # scene beat + queries + setting + video topic, set by gather_shot / set_topic
_topic_text = [""]


def set_topic(topic):
    """The video topic joins every scene's relevance context (a Titanic video may mention ice, ships, people)."""
    _topic_text[0] = str(topic.get("topic", "") if isinstance(topic, dict) else topic or "")


_cooldown = {}        # host -> time until which it is skipped (rate-limited or unreachable)
_host_fails = {}
COOLDOWN_SECONDS = 900


def _host(url):
    return re.sub(r"^https?://([^/]+).*$", r"\1", url)


def _get(url, headers=None, **kw):
    """GET json. A rate-limited (429) or repeatedly failing host is skipped for 15 minutes instead of
    stalling every later shot behind long sleeps and timeouts."""
    host = _host(url)
    if _cooldown.get(host, 0) > time.time():
        return {}
    for i in range(2):
        try:
            if "pixabay.com" in url:                       # Pixabay allows ~100 requests/minute
                wait = 0.7 - (time.time() - _last_pixabay[0])
                if wait > 0:
                    time.sleep(wait)
                _last_pixabay[0] = time.time()
            r = requests.get(url, headers=headers, timeout=20, **kw)
            if r.status_code == 429:
                _cooldown[host] = time.time() + COOLDOWN_SECONDS
                print(f"footage: {host} rate-limited, skipping it for {COOLDOWN_SECONDS // 60} min")
                return {}
            _note_http(host, r.status_code)
            if r.ok:
                _host_fails[host] = 0
                return r.json()
            return {}
        except Exception:
            _host_fails[host] = _host_fails.get(host, 0) + 1
            if _host_fails[host] >= 3:
                _cooldown[host] = time.time() + COOLDOWN_SECONDS
                print(f"footage: {host} unreachable, skipping it for {COOLDOWN_SECONDS // 60} min")
                return {}
            time.sleep(2)
    return {}


def _download(url, dest, headers=None):
    dest = Path(dest)
    try:
        with requests.get(url, stream=True, timeout=60, headers=headers) as r:
            r.raise_for_status()
            size = 0
            with open(dest, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    size += len(chunk)
                    if size > 90 << 20:
                        raise ValueError("download exceeds 90 MB limit")
                    f.write(chunk)
        if size == 0:
            raise ValueError("download returned an empty file")
        if dest.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            with Image.open(dest) as im:        # an error page or truncated file must never become a shot
                im.load()
        return True
    except Exception as exc:
        dest.unlink(missing_ok=True)
        status = getattr(getattr(exc, "response", None), "status_code", "")
        _download_failures[f"{type(exc).__name__} {status}".strip()] = \
            _download_failures.get(f"{type(exc).__name__} {status}".strip(), 0) + 1
        return False


_download_failures = {}


def _slug(url):
    return (url or "").rstrip("/").split("/")[-1].replace("-", " ")


# ---------------- providers: each returns [(kind, uid, url, source, text)] ----------------
def _pexels_videos(q):
    k = _key("PEXELS_API_KEY")
    if not k:
        return []
    d = _get("https://api.pexels.com/videos/search", {"Authorization": k},
             params={"query": q, "per_page": 10, "orientation": "landscape"})
    out = []
    for v in d.get("videos", []):
        files = [f for f in v["video_files"] if f.get("file_type") == "video/mp4" and f.get("width")]
        good = sorted([f for f in files if f["width"] >= 1280], key=lambda f: f["width"])
        pick = good[0] if good else (max(files, key=lambda f: f["width"]) if files else None)
        if pick:
            out.append(("video", f"pexels-v{v['id']}", pick["link"], "Pexels", _slug(v.get("url")),
                    {"asset_page": v.get("url", ""), "license": "Pexels License",
                     "license_url": "https://www.pexels.com/license/"}))
    return out


def _pexels_photos(q):
    k = _key("PEXELS_API_KEY")
    if not k:
        return []
    d = _get("https://api.pexels.com/v1/search", {"Authorization": k},
             params={"query": q, "per_page": 8, "orientation": "landscape"})
    return [("image", f"pexels-p{p['id']}", p["src"]["large2x"], "Pexels", p.get("alt", "") + " " + _slug(p.get("url")),
             {"asset_page": p.get("url", ""), "license": "Pexels License",
              "license_url": "https://www.pexels.com/license/"})
            for p in d.get("photos", [])]


def _pixabay_videos(q):
    k = _key("PIXABAY_API_KEY")
    if not k:
        return []
    d = _get("https://pixabay.com/api/videos/", params={"key": k, "q": q, "per_page": 12})
    out = []
    for h in d.get("hits", []):
        v = h.get("videos", {})
        pick = next((v[s]["url"] for s in ("large", "medium") if v.get(s, {}).get("url")), None)
        if pick:
            out.append(("video", f"pixabay-v{h['id']}", pick, "Pixabay", h.get("tags", ""),
                        {"asset_page": f"https://pixabay.com/videos/id-{h['id']}/",
                         "license": "Pixabay Content License",
                         "license_url": "https://pixabay.com/service/license/"}))
    return out


def _coverr(q):
    """Coverr free stock videos (free Demo key, 50 requests/hour; needs COVERR_API_KEY). The licence is free for
    commercial use but asks for a credit, so these are 'allowed_attribution' and credited in the description."""
    k = _key("COVERR_API_KEY")
    if not k or _coverr_budget[0] <= 0:
        return []
    _coverr_budget[0] -= 1
    d = _get("https://api.coverr.co/videos", {"x-api-key": k, "User-Agent": UA["User-Agent"]},
             params={"query": q, "page_size": 10, "urls": "true", "sort": "popular"})
    out = []
    for h in (d.get("hits") or [])[:10]:
        if h.get("is_vertical") or int(h.get("max_height") or 0) < 240:
            continue
        url = (h.get("urls") or {}).get("mp4")
        if not url or not h.get("id"):
            continue
        text = " ".join([str(h.get("title", "")), str(h.get("description", "")), " ".join(h.get("tags") or [])])
        out.append(("video", f"coverr-{h['id']}", url, "Coverr", text[:200],
                    {"asset_page": f"https://coverr.co/videos/{h['id']}",
                     "license": "Coverr free licence (credit to Coverr)",
                     "license_url": "https://coverr.co/license",
                     "license_status": "allowed_attribution", "creator": "Coverr"}))
    return out


_coverr_budget = [40]            # the free key allows 50 calls per hour; keep a margin for one video


def _pixabay_photos(q):
    k = _key("PIXABAY_API_KEY")
    if not k:
        return []
    d = _get("https://pixabay.com/api/", params={"key": k, "q": q, "image_type": "photo",
                                                   "orientation": "horizontal", "per_page": 10, "min_width": 1280})
    return [("image", f"pixabay-p{h['id']}", h["largeImageURL"], "Pixabay", h.get("tags", ""),
             {"asset_page": h.get("pageURL", ""), "license": "Pixabay Content License",
              "license_url": "https://pixabay.com/service/license/"}) for h in d.get("hits", [])]


def _nasa(q):
    out = []
    for media in ("image", "video"):
        try:
            d = requests.get("https://images-api.nasa.gov/search", params={"q": q, "media_type": media}, timeout=30).json()
            for it in d["collection"]["items"][:3]:
                nid = it["data"][0]["nasa_id"]
                title = it["data"][0].get("title", "")
                assets = requests.get(it["href"], timeout=30).json()
                pat = r"~(large|medium)\.jpg$" if media == "image" else r"~(large|medium|orig)\.mp4$"
                big = [a for a in assets if re.search(pat, a)]
                if media == "video":
                    big.sort(key=lambda a: 0 if "~large" in a else 1 if "~medium" in a else 2)
                if big:
                    out.append((media, f"nasa-{nid}", big[0].replace(" ", "%20"), "NASA", title,
                            {"asset_page": f"https://images.nasa.gov/details/{nid}",
                             "license": "NASA media usage terms (review third-party restrictions)",
                             "license_url": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
                             "license_status": "review_required"}))
        except Exception:
            continue
    return out


def _archive(q):
    """Return only Internet Archive items with a recorded public-domain/CC0/CC BY license."""
    out = []
    try:
        query = (f"({q}) AND mediatype:movies AND "
                 "(collection:prelinger OR collection:nasa OR licenseurl:*publicdomain* OR "
                 "licenseurl:*creativecommons.org/licenses/by/*)")
        d = requests.get("https://archive.org/advancedsearch.php",
                         params={"q": query, "fl[]": "identifier", "rows": 4, "output": "json",
                                 "sort[]": "downloads desc"}, timeout=30).json()
        for doc in d["response"]["docs"][:3]:
            ident = doc["identifier"]
            meta = requests.get(f"https://archive.org/metadata/{ident}", timeout=30).json()
            metadata = meta.get("metadata", {})
            license_url = str(metadata.get("licenseurl", "")).strip()
            license_name = str(metadata.get("license", "") or metadata.get("rights", "")).strip()
            low = license_url.lower()
            if "creativecommons.org/publicdomain/zero" in low:
                license_status = "allowed_public_domain"
            elif "creativecommons.org/licenses/by/" in low and "by-sa" not in low:
                license_status = "allowed_attribution"
            elif "publicdomain" in low or "public-domain" in low:
                license_status = "allowed_public_domain"
            else:
                continue
            files = [f for f in meta.get("files", [])
                     if f.get("name", "").lower().endswith(".mp4") and f.get("size", "0").isdigit()
                     and 2 << 20 < int(f["size"]) < 80 << 20]
            if files:
                best = max(files, key=lambda f: int(f["size"]))
                out.append(("video", f"archive-{ident}",
                            f"https://archive.org/download/{ident}/{quote(best['name'])}",
                            "Internet Archive", ident.replace("_", " ").replace("-", " "),
                            {"asset_page": f"https://archive.org/details/{ident}",
                             "license": license_name or license_status,
                             "license_url": license_url, "license_status": license_status}))
    except Exception:
        pass
    return out


def _loc_free_to_use(q):
    """Search LOC's curated Free to Use and Reuse dataset; omit items without explicit rights text."""
    global _loc_catalog
    query_key = str(q or "").casefold().strip()
    query_words = _words(query_key)
    if not query_words:
        return []
    if query_key in _loc_cache:
        return _loc_cache[query_key]
    if _loc_catalog is None:
        try:
            response = requests.get(
                "https://data.labs.loc.gov/free-to-use/metadata.json",
                headers=UA, timeout=45,
            )
            response.raise_for_status()
            if len(response.content) > 24 << 20:
                return []
            records = response.json()
            catalog = []
            for row in records if isinstance(records, list) else []:
                if not isinstance(row, dict) or not row.get("Set"):
                    continue
                rights = " ".join(str(row.get("Rights") or "").split())
                rights_l = rights.casefold()
                if not rights_l.startswith((
                    "public domain", "no known restrictions", "no known copyright restrictions",
                    "cleared by the copyright owner",
                )):
                    continue
                previews = row.get("Preview_url") or []
                if isinstance(previews, str):
                    previews = [previews]
                image_url = next((str(url).split("#", 1)[0] for url in previews
                                  if str(url).split("#", 1)[0].lower().endswith((".jpg", ".jpeg"))), "")
                if not image_url:
                    continue
                title = str(row.get("Title") or "")[:240]
                subjects = " ".join(str(value) for value in (row.get("Subjects") or []))
                location = str(row.get("Location_text") or "")
                description = str(row.get("Description") or "")[:800]
                creators = row.get("Creators") or row.get("Contributors") or []
                creator = ", ".join(str(person.get("Name", "")) for person in creators
                                     if isinstance(person, dict) and person.get("Name"))[:120]
                catalog.append({"id": str(row.get("Id") or row.get("Url") or image_url),
                                "title": title, "text": " ".join((title, subjects, location, description)),
                                "url": image_url, "page": str(row.get("Url") or ""),
                                "rights": rights, "creator": creator})
            _loc_catalog = catalog
        except Exception:
            _loc_catalog = []
    ranked = sorted(
        ((len(_words(query_key) & _words(row["text"])), row) for row in (_loc_catalog or [])),
        key=lambda item: item[0], reverse=True,
    )
    out = []
    for score, row in ranked:
        if score < min(2, len(query_words)) or len(out) >= 8:
            break
        out.append(("image", "loc-" + hashlib.sha1(row["id"].encode()).hexdigest()[:16], row["url"],
                    "Library of Congress", row["text"],
                    {"asset_page": row["page"], "license": "LOC Free to Use and Reuse; " + row["rights"],
                     "license_url": "https://www.loc.gov/free-to-use/",
                     "license_status": "allowed_attribution", "creator": row["creator"]}))
    _loc_cache[query_key] = out
    return out

def _stock(q, with_photos):
    key = (q, with_photos)
    if key not in _cache:
        c = _pexels_videos(q) + _pixabay_videos(q) + _coverr(q)
        if with_photos:
            c += _pexels_photos(q) + _pixabay_photos(q)
        _cache[key] = c
    return _cache[key]


# ---------------- Wikimedia Commons: real photos of real places/objects ----------------
_commons_stats = {"hits": 0, "small_or_type": 0, "license": 0}


def _license_url(name, given, page_url):
    """The licence URL Commons supplied, else the standard deed for the licence name, else the file page."""
    if given:
        return given
    low = (name or "").lower()
    m = re.match(r"cc by (\d\.\d)", low)
    if m and "sa" not in low and "nc" not in low and "nd" not in low:
        return f"https://creativecommons.org/licenses/by/{m.group(1)}/"
    if low.startswith("cc0"):
        return "https://creativecommons.org/publicdomain/zero/1.0/"
    if low.startswith(("public domain", "pd")):
        return "https://creativecommons.org/publicdomain/mark/1.0/"
    return page_url


def _commons_photos(term, wd, limit=3):
    """Download up to ``limit`` licence-safe Commons photos for one search term (CC0 / PD / CC BY only)."""
    wd = Path(wd)
    pool = []
    d = _get("https://commons.wikimedia.org/w/api.php", UA,
             params={"action": "query", "generator": "search", "gsrnamespace": 6, "gsrsearch": term,
                     "gsrlimit": 20, "prop": "imageinfo", "iiprop": "url|extmetadata|size|mime",
                     "iiurlwidth": 1920, "format": "json"})
    _commons_stats["hits"] += len((d.get("query") or {}).get("pages", {}))
    for pg in (d.get("query") or {}).get("pages", {}).values():
        ii = (pg.get("imageinfo") or [{}])[0]
        if ii.get("mime") not in ("image/jpeg", "image/png") or ii.get("width", 0) < 300:
            _commons_stats["small_or_type"] += 1
            continue
        md = ii.get("extmetadata", {})
        lic = md.get("LicenseShortName", {}).get("value", "")
        if not re.match(r"(?i)^(cc0|public domain|pd\b|cc by \d)", lic):
            _commons_stats["license"] += 1
            continue
        artist = re.sub(r"<[^>]+>", "", html.unescape(md.get("Artist", {}).get("value", ""))).strip()[:60] or "unknown"
        title = pg.get("title", "").replace("File:", "")[:70]
        url = ii.get("thumburl") or ii.get("url")
        dest = wd / f"wiki-{pg['pageid']}.jpg"
        if url and (dest.exists() or _download(url, dest, UA)):
            pool.append({"path": dest, "kind": "image", "reused": False, "source": "Wikimedia Commons",
                         "words": _words(term + " " + title), "title_words": _words(title), "used": False,
                         "credit": f"{title} - {artist} ({lic})",
                         "asset_id": f"commons-{pg['pageid']}",
                         "source_url": f"https://commons.wikimedia.org/wiki/{quote(title.replace(' ', '_'))}",
                         "license": lic,
                         "license_url": _license_url(lic, md.get("LicenseUrl", {}).get("value", ""),
                                                     f"https://commons.wikimedia.org/wiki/{quote(title.replace(' ', '_'))}"),
                         "license_status": "allowed_attribution" if lic.lower().startswith("cc by") else "allowed_public_domain",
                         "illustrative": False, "width": ii.get("width", 0)})
        if len(pool) >= limit:
            break
    return pool


def wiki_pool(terms, wd):
    """Download a few licence-safe photos per named term. Only CC0 / public domain / CC BY (not BY-SA, NC, ND)."""
    pool = []
    _wiki_used[0] = 0
    for term in list(terms or [])[:8]:
        pool.extend(_commons_photos(term, wd, limit=4))
    pool.sort(key=lambda a: a.get("width", 0), reverse=True)     # sharper pictures are offered first
    print(f"wiki photos: {len(pool)} (search hits {_commons_stats['hits']}, "
          f"too small {_commons_stats['small_or_type']}, licence not allowed {_commons_stats['license']}, "
          f"download failures {dict(_download_failures) or 0})")
    return pool


def _real_subject(real, used, rejected, wd):
    """A Commons photo of the specific person/place/event named for this shot, or None.

    The photo's own title must contain the key words of the name, so a search hit that merely
    sounds related is never used.
    """
    key = _words(real)
    if not key:
        return None
    need = min(2, len(key))
    for w in _commons_photos(real, wd, limit=4):
        if w["asset_id"] in used or w["asset_id"] in rejected or w["path"].stem in rejected:
            continue
        overlap = len(w["title_words"] & key)
        if overlap < need:
            continue
        digest = hashlib.sha256(w["path"].read_bytes()).hexdigest()
        if digest in _content_hashes:
            continue
        _content_hashes[digest] = w["asset_id"]
        used.add(w["asset_id"])
        attributions.append(w["credit"])
        credits.add("Wikimedia Commons")
        return {"path": w["path"], "kind": "image", "reused": False, "source": "Wikimedia Commons",
                "asset_id": w["asset_id"], "source_url": w["source_url"], "license": w["license"],
                "license_url": w["license_url"], "license_status": w["license_status"],
                "illustrative": False, "credit": w["credit"], "content_hash": digest,
                "match_words": w["words"], "match_score": max(2, overlap)}
    return None


# ---------------- one asset per shot ----------------
def _commons_videos(q):
    """Real video clips on Wikimedia Commons (CC0 / public domain / CC BY only, under 60 MB)."""
    out = []
    try:
        d = _get("https://commons.wikimedia.org/w/api.php", UA,
                 params={"action": "query", "generator": "search", "gsrnamespace": 6,
                         "gsrsearch": f"filetype:video {q}", "gsrlimit": 8, "prop": "imageinfo",
                         "iiprop": "url|extmetadata|size|mime", "format": "json"})
        for pg in (d.get("query") or {}).get("pages", {}).values():
            ii = (pg.get("imageinfo") or [{}])[0]
            if not str(ii.get("mime", "")).startswith("video/") or ii.get("size", 1 << 30) > 60 << 20:
                continue
            md = ii.get("extmetadata", {})
            lic = md.get("LicenseShortName", {}).get("value", "")
            if not re.match(r"(?i)^(cc0|public domain|pd\b|cc by \d)", lic):
                continue
            title = pg.get("title", "").replace("File:", "")[:90]
            artist = re.sub(r"<[^>]+>", "", html.unescape(md.get("Artist", {}).get("value", ""))).strip()[:60]
            out.append(("video", f"commonsvideo-{pg['pageid']}", ii["url"], "Wikimedia Commons", title, {
                "license": lic,
                "license_url": _license_url(lic, md.get("LicenseUrl", {}).get("value", ""),
                                            f"https://commons.wikimedia.org/wiki/{quote(pg.get('title', '').replace(' ', '_'))}"),
                "license_status": "allowed_attribution" if lic.lower().startswith("cc by") else "allowed_public_domain",
                "creator": artist, "asset_page": f"https://commons.wikimedia.org/wiki/{quote(pg.get('title', '').replace(' ', '_'))}"}))
    except Exception as exc:
        print(f"commons video search failed ({type(exc).__name__})")
    return out


def _commons_maps(q):
    """Maps on Wikimedia Commons whose own title says 'map' (CC0 / public domain / CC BY only)."""
    out = []
    try:
        d = _get("https://commons.wikimedia.org/w/api.php", UA,
                 params={"action": "query", "generator": "search", "gsrnamespace": 6,
                         "gsrsearch": f"{q} map", "gsrlimit": 12, "prop": "imageinfo",
                         "iiprop": "url|extmetadata|size|mime", "iiurlwidth": 1920, "format": "json"})
        for pg in (d.get("query") or {}).get("pages", {}).values():
            ii = (pg.get("imageinfo") or [{}])[0]
            title = pg.get("title", "").replace("File:", "")[:90]
            if ii.get("mime") not in ("image/jpeg", "image/png") or ii.get("width", 0) < 320:
                continue
            if not re.search(r"(?i)\bmaps?\b|\bkarte\b|\bcarte\b|\bmapa\b", title):
                continue
            md = ii.get("extmetadata", {})
            lic = md.get("LicenseShortName", {}).get("value", "")
            if not re.match(r"(?i)^(cc0|public domain|pd\b|cc by \d)", lic):
                continue
            artist = re.sub(r"<[^>]+>", "", html.unescape(md.get("Artist", {}).get("value", ""))).strip()[:60]
            page = f"https://commons.wikimedia.org/wiki/{quote(pg.get('title', '').replace(' ', '_'))}"
            out.append(("image", f"commonsmap-{pg['pageid']}", ii.get("thumburl") or ii["url"], "Wikimedia Commons",
                        title + " map", {"license": lic, "license_url": _license_url(lic, md.get("LicenseUrl", {}).get("value", ""), page),
                                         "license_status": "allowed_attribution" if lic.lower().startswith("cc by") else "allowed_public_domain",
                                         "creator": artist, "asset_page": page}))
    except Exception as exc:
        print(f"commons map search failed ({type(exc).__name__})")
    return out


def _chronicling(q):
    """Chronicling America newspaper pages (Library of Congress) published 1929 or earlier, i.e. public domain."""
    years = [int(y) for y in re.findall(r"\b(1[789]\d\d)\b", str(q))]
    year = min((y for y in years if y <= 1929), default=None)
    if year is None:
        return []
    words = " ".join(w for w in re.findall(r"[A-Za-z]{4,}", re.sub(r"\b1[789]\d\d\b", " ", str(q)))[:5])
    if not words:
        return []
    out = []
    try:
        d = _get("https://www.loc.gov/collections/chronicling-america/", UA,
                 params={"q": words, "dates": f"{year}/{min(year + 1, 1929)}", "fo": "json", "c": 6})
        for row in (d.get("results") or [])[:6]:
            urls = [u for u in (row.get("image_url") or []) if str(u).lower().split("#")[0].endswith((".jpg", ".jpeg"))]
            date = str(row.get("date") or "")[:4]
            if not urls or not date.isdigit() or int(date) > 1929:
                continue
            url = str(urls[-1]).split("#")[0]
            url = re.sub(r"/full/pct:[\d.]+/0/default\.jpg", "/full/pct:30/0/default.jpg", url)
            title = str(row.get("title") or "")[:120]
            out.append(("image", "chronam-" + hashlib.sha1(url.encode()).hexdigest()[:16], url,
                        "Library of Congress - Chronicling America", f"{title} {date} newspaper " + str(row.get("description") or "")[:200],
                        {"asset_page": str(row.get("url") or row.get("id") or ""),
                         "license": "Public domain (US newspaper published " + date + ")",
                         "license_url": "https://chroniclingamerica.loc.gov/about/",
                         "license_status": "allowed_public_domain", "creator": title}))
    except Exception as exc:
        print(f"chronicling america search failed ({type(exc).__name__})")
    return out


def _smithsonian(q):
    """Smithsonian Open Access images marked CC0 (needs the free SMITHSONIAN_API_KEY; skipped without it)."""
    key = _key("SMITHSONIAN_API_KEY")
    if not key:
        return []
    out = []
    try:
        d = _get("https://api.si.edu/openaccess/api/v1.0/search", UA,
                 params={"q": f"{q} AND online_media_type:Images", "rows": 12, "api_key": key})
        for row in ((d.get("response") or {}).get("rows") or []):
            desc = (row.get("content") or {}).get("descriptiveNonRepeating") or {}
            title = str((desc.get("title") or {}).get("content", ""))[:120]
            for media in ((desc.get("online_media") or {}).get("media") or []):
                if str(media.get("type")) != "Images" or str((media.get("usage") or {}).get("access")) != "CC0":
                    continue
                url = media.get("content")
                if url:
                    out.append(("image", f"si-{row.get('id', hash(url))}", url, "Smithsonian Open Access", title, {
                        "license": "CC0", "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                        "license_status": "allowed_public_domain", "asset_page": desc.get("record_link") or url}))
                    break
    except Exception as exc:
        print(f"smithsonian search failed ({type(exc).__name__})")
    return out


def _dvids(q):
    """DVIDS photos (U.S. DoD imagery is public domain unless a copyright is indicated); needs DVIDS_API_KEY.

    The API has no licence field, so any item whose title, description or keywords mention a
    copyright or a (c) mark is skipped. Images only; the largest thumbnail rendition is downloaded.
    """
    key = _key("DVIDS_API_KEY")
    if not key:
        return []
    out = []
    try:
        d = _get("https://api.dvidshub.net/search", UA,
                 params={"api_key": key, "q": q, "type": "image", "max_results": 12, "sort": "score",
                         "thumb_width": 1920, "thumb_height": 1080, "fields": "title,short_description,keywords,"
                         "thumbnail,url,unit_name,date,credit,width,height,id"})
        for row in d.get("results", []) or []:
            blob = " ".join(str(row.get(k, "")) for k in ("title", "short_description", "keywords", "credit"))
            if re.search(r"copyright|\u00a9|\(c\)", blob, re.I):
                continue
            if int(row.get("width") or 0) and int(row.get("width") or 0) < 400:
                continue
            thumb = row.get("thumbnail")
            if isinstance(thumb, dict):
                thumb = thumb.get("url")
            if not thumb or not str(row.get("id", "")).startswith("image:"):
                continue
            unit = str(row.get("unit_name") or "U.S. Department of Defense")[:60]
            out.append(("image", f"dvids-{str(row['id']).split(':')[1]}", thumb, "DVIDS",
                        str(row.get("title", ""))[:120], {
                "license": "U.S. Government work, public domain unless a copyright is indicated (DVIDS)",
                "license_url": "https://www.dvidshub.net/about/copyright",
                "license_status": "allowed_public_domain", "creator": unit,
                "asset_page": row.get("url") or thumb}))
    except Exception as exc:
        print(f"dvids search failed ({type(exc).__name__})")
    return out


def _europeana(q):
    """Europeana images with open rights (public domain, CC0, CC BY); needs the free EUROPEANA_API_KEY."""
    key = _key("EUROPEANA_API_KEY")
    if not key:
        return []
    out = []
    try:
        d = _get("https://api.europeana.eu/record/v2/search.json", UA,
                 params={"wskey": key, "query": q, "qf": "TYPE:IMAGE", "media": "true",
                         "reusability": "open", "rows": 12, "profile": "rich"})
        for item in d.get("items", []) or []:
            rights = " ".join(item.get("rights") or [])
            if not re.search(r"publicdomain|/zero/|/by/", rights) or re.search(r"-(sa|nc|nd)", rights):
                continue
            shown = (item.get("edmIsShownBy") or [None])[0]
            title = str((item.get("title") or [""])[0])[:120]
            if shown:
                out.append(("image", f"eu-{str(item.get('id', ''))[:60].strip('/').replace('/', '_')}", shown,
                            "Europeana", title, {
                    "license": "Open rights (Europeana)", "license_url": rights.split()[0] if rights else "",
                    "license_status": "allowed_attribution" if "/by/" in rights else "allowed_public_domain",
                    "creator": str((item.get("dcCreator") or [""])[0])[:60],
                    "asset_page": item.get("guid") or shown}))
    except Exception as exc:
        print(f"europeana search failed ({type(exc).__name__})")
    return out


def _openverse(q):
    """Openverse (keyless, anonymous): images licensed CC0, public domain mark or CC BY only; never scraped."""
    out = []
    try:
        d = _get("https://api.openverse.org/v1/images/", UA,
                 params={"q": q, "license": "cc0,pdm,by", "page_size": 12, "mature": "false"})
        for row in (d.get("results") or [])[:12]:
            lic = str(row.get("license") or "").lower()
            url = row.get("url")
            if lic not in ("cc0", "pdm", "by") or not url or int(row.get("width") or 0) < 320:
                continue
            title = str(row.get("title") or "")[:120]
            tags = " ".join(str(t.get("name", "")) for t in (row.get("tags") or [])[:8] if isinstance(t, dict))
            out.append(("image", "ov-" + str(row.get("id", hashlib.sha1(url.encode()).hexdigest()[:16])), url,
                        "Openverse / " + str(row.get("source") or row.get("provider") or "")[:30], f"{title} {tags}", {
                "license": f"{lic.upper()} (Openverse)", "license_url": row.get("license_url") or "",
                "license_status": "allowed_attribution" if lic == "by" else "allowed_public_domain",
                "creator": str(row.get("creator") or "")[:60],
                "asset_page": row.get("foreign_landing_url") or url}))
    except Exception as exc:
        print(f"openverse search failed ({type(exc).__name__})")
    return out


def _pd_meta(source, title, creator, page, uid, url, text, license_name, license_url):
    return ("image", uid, url, source, text or title, {
        "license": license_name, "license_url": license_url, "license_status": "allowed_public_domain",
        "creator": str(creator or "")[:60], "asset_page": page or url})


def _met(q):
    """Metropolitan Museum Open Access (keyless, CC0): only objects flagged public domain."""
    out = []
    try:
        d = _get("https://collectionapi.metmuseum.org/public/collection/v1/search", UA,
                 params={"q": q, "hasImages": "true", "isPublicDomain": "true"})
        for oid in (d.get("objectIDs") or [])[:4]:
            o = _get(f"https://collectionapi.metmuseum.org/public/collection/v1/objects/{int(oid)}", UA)
            if not o.get("isPublicDomain") or not o.get("primaryImage"):
                continue
            title = str(o.get("title") or "")[:120]
            out.append(_pd_meta("Metropolitan Museum of Art", title, o.get("artistDisplayName"),
                                o.get("objectURL"), f"met-{int(oid)}", o["primaryImage"],
                                f"{title} {o.get('culture', '')} {o.get('period', '')} {o.get('objectName', '')}",
                                "CC0 (Met Open Access)", "https://creativecommons.org/publicdomain/zero/1.0/"))
    except Exception as exc:
        print(f"met museum search failed ({type(exc).__name__})")
    return out


def _artic(q):
    """Art Institute of Chicago (keyless): public-domain artworks only, served over IIIF."""
    out = []
    try:
        d = _get("https://api.artic.edu/api/v1/artworks/search", UA,
                 params={"q": q, "query[term][is_public_domain]": "true", "limit": 8,
                         "fields": "id,title,image_id,artist_display,place_of_origin,subject_titles"})
        for row in d.get("data") or []:
            if not row.get("image_id"):
                continue
            title = str(row.get("title") or "")[:120]
            out.append(_pd_meta("Art Institute of Chicago", title, row.get("artist_display"),
                                f"https://www.artic.edu/artworks/{row.get('id')}", f"artic-{row.get('id')}",
                                f"https://www.artic.edu/iiif/2/{row['image_id']}/full/1200,/0/default.jpg",
                                f"{title} {row.get('place_of_origin') or ''} {' '.join(row.get('subject_titles') or [])}",
                                "CC0 (Art Institute of Chicago public domain)",
                                "https://creativecommons.org/publicdomain/zero/1.0/"))
    except Exception as exc:
        print(f"art institute search failed ({type(exc).__name__})")
    return out


def _cleveland(q):
    """Cleveland Museum of Art Open Access (keyless, CC0 filter)."""
    out = []
    try:
        d = _get("https://openaccess-api.clevelandart.org/api/artworks/", UA,
                 params={"q": q, "cc0": 1, "has_image": 1, "limit": 8})
        for row in d.get("data") or []:
            url = ((row.get("images") or {}).get("web") or {}).get("url")
            if not url or str(row.get("share_license_status")) != "CC0":
                continue
            title = str(row.get("title") or "")[:120]
            creators = ", ".join(str(c.get("description", "")) for c in row.get("creators") or [] if isinstance(c, dict))
            out.append(_pd_meta("Cleveland Museum of Art", title, creators, row.get("url"),
                                f"cma-{row.get('id')}", url, f"{title} {row.get('culture') or ''} {row.get('type') or ''}",
                                "CC0 (Cleveland Museum of Art Open Access)",
                                "https://creativecommons.org/publicdomain/zero/1.0/"))
    except Exception as exc:
        print(f"cleveland museum search failed ({type(exc).__name__})")
    return out


def _wellcome(q):
    """Wellcome Collection (keyless): images with public-domain mark or CC0 only (history of science and medicine)."""
    out = []
    try:
        d = _get("https://api.wellcomecollection.org/catalogue/v2/images", UA,
                 params={"query": q, "locations.license": "pdm,cc0", "pageSize": 8})
        for row in d.get("results") or []:
            loc = next((l for l in (row.get("locations") or []) if l.get("url")), None)
            lic = str(((loc or {}).get("license") or {}).get("id") or "").lower()
            if not loc or lic not in ("pdm", "cc-0", "cc0"):
                continue
            url = str(loc["url"])
            if url.endswith("/info.json"):
                url = url[:-len("info.json")] + "full/1200,/0/default.jpg"
            title = str((row.get("source") or {}).get("title") or "")[:120]
            out.append(_pd_meta("Wellcome Collection", title, "", f"https://wellcomecollection.org/works/{(row.get('source') or {}).get('id', '')}",
                                f"wellcome-{row.get('id')}", url, title,
                                "Public domain (Wellcome Collection)", "https://creativecommons.org/publicdomain/mark/1.0/"))
    except Exception as exc:
        print(f"wellcome search failed ({type(exc).__name__})")
    return out


def _rijks_follow(uri, field):
    """Resolve one Rijksmuseum Linked Art URI and return the first id under `field` (host swapped to data.*)."""
    rec = _get(str(uri).replace("id.rijksmuseum.nl", "data.rijksmuseum.nl"), UA, params={"_profile": "la-framed"})
    items = rec.get(field) or []
    first = items[0] if items else None
    return (first.get("id") if isinstance(first, dict) else None), rec


def _rijksmuseum(q):
    """Rijksmuseum (keyless, public-domain collection data): object -> VisualItem -> DigitalObject -> IIIF image.

    The chain exposes no per-image licence field; the museum publishes its open data under CC0 / public domain
    (data.rijksmuseum.nl/policy), so that is what is recorded. Title search only, at most 3 objects, never raises.
    """
    words = " ".join(sorted(_words(q))[:2])
    if not words:
        return []
    out = []
    try:
        d = _get("https://data.rijksmuseum.nl/search/collection", UA, params={"title": words, "imageAvailable": "true"})
        for item in (d.get("orderedItems") or [])[:3]:
            oid = str(item.get("id") or "")
            visual, rec = _rijks_follow(oid, "shows")
            digital, _ = _rijks_follow(visual, "digitally_shown_by") if visual else (None, {})
            access, _ = _rijks_follow(digital, "access_point") if digital else (None, {})
            if not access or "iiif.micr.io/" not in access:
                continue
            ident = access.split("iiif.micr.io/")[1].split("/")[0]
            title = next((str(n.get("content")) for n in rec.get("identified_by") or []
                          if isinstance(n, dict) and n.get("type") == "Name" and n.get("content")), words)[:120]
            out.append(_pd_meta("Rijksmuseum", title, "", oid.replace("id.rijksmuseum.nl", "data.rijksmuseum.nl"),
                                "rijks-" + oid.rstrip("/").split("/")[-1], f"https://iiif.micr.io/{ident}/full/max/0/default.jpg",
                                f"{title} {words}", "CC0 / public domain (Rijksmuseum open data)",
                                "https://data.rijksmuseum.nl/policy/"))
    except Exception as exc:
        print(f"rijksmuseum search failed ({type(exc).__name__})")
    return out


def _try(cands, q, used, wd, min_score, strict=True):
    # Strict searches require two shared words for specific multi-word queries.
    # The later non-strict pass accepts one, only to avoid a text card.
    if strict:
        min_score = max(int(min_score), min(2, max(1, len(_words(q)))))
    cands = [c for c in cands if not RELEVANCE.vetoed(c[4], _veto_context[0] or q)]    # plainly off-subject: never
    ranked = sorted((c for c in cands if c[1] not in used and _score(q, c[4]) >= min_score),
                    key=lambda c: (-_score(q, c[4]), c[0] != "video", random.random()))
    for candidate in ranked[:4]:
        kind, uid, url, source, match_text = candidate[:5]
        source_meta = candidate[5] if len(candidate) > 5 and isinstance(candidate[5], dict) else {}
        dest = Path(wd) / f"{uid}.{'mp4' if kind == 'video' else 'jpg'}"
        if dest.exists() or _download(url, dest):
            if kind == "video":
                yavg = _video_yavg(dest)
                if yavg is None or yavg < 6.0:          # only near-black or unreadable clips are dropped
                    used.add(uid)
                    dest.unlink(missing_ok=True)
                    reason = "could not measure" if yavg is None else f"YAVG {yavg:.1f} < 6"
                    print(f"video candidate rejected for low visibility: {uid} ({reason})")
                    continue
                if yavg < 23.0:
                    if _brighten(dest, yavg):
                        print(f"dark video brightened: {uid} (YAVG {yavg:.1f})")
            used.add(uid)
            credits.add(source)
            defaults = {
                "Pexels": ("Pexels License", "https://www.pexels.com/license/", "provider_terms"),
                "Pixabay": ("Pixabay Content License", "https://pixabay.com/service/license/", "provider_terms"),
            }
            license_name, license_url, license_status = defaults.get(
                source, ("unknown", "", "review_required"))
            license_name = source_meta.get("license", license_name)
            license_url = source_meta.get("license_url", license_url)
            license_status = source_meta.get("license_status", license_status)
            if license_status == "review_required":
                dest.unlink(missing_ok=True)
                continue
            if not dest.is_file() or dest.stat().st_size == 0:
                dest.unlink(missing_ok=True)
                continue
            digest = hashlib.sha256(dest.read_bytes()).hexdigest()
            if digest in _content_hashes:
                dest.unlink(missing_ok=True)
                continue
            _content_hashes[digest] = uid
            credit = f"{match_text} ({source}; {license_name})"
            if license_status == "allowed_attribution":
                creator = source_meta.get("creator")
                if creator:
                    credit += f"; creator: {creator}"
                attributions.append(f"{credit} - {source_meta.get('asset_page', url)}")
            a = {"path": dest, "kind": kind, "reused": False, "source": source,
                 "asset_id": uid, "source_url": source_meta.get("asset_page", url),
                 "license": license_name, "license_url": license_url,
                 "license_status": license_status, "illustrative": source in ("Pexels", "Pixabay", "Coverr"),
                 "credit": credit, "content_hash": digest}
            a.update({"match_words": _words(q + " " + match_text),
                      "match_score": _score(q, match_text)})
            _all.append(a)
            return a
    return None


def _brighten(path, yavg):
    """Lift a dark clip in place with a gamma curve (stronger the darker it is). True on success."""
    path = Path(path)
    gamma = 2.0 if yavg < 12 else 1.7 if yavg < 18 else 1.45
    tmp = path.with_name(path.stem + ".bright.mp4")
    try:
        done = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-vf", f"eq=gamma={gamma}:contrast=1.05",
             "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", str(tmp)],
            capture_output=True, text=True, timeout=300)
        if done.returncode == 0 and tmp.exists() and tmp.stat().st_size > 1000:
            tmp.replace(path)
            return True
    except Exception:
        pass
    tmp.unlink(missing_ok=True)
    return False


def _video_yavg(path):
    """Measure mean video luma from 1 fps signalstats samples (0-255 scale)."""
    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats", "-v", "info", "-i", str(path),
             "-vf", "scale=160:90:flags=bilinear,fps=1,signalstats,"
                    "metadata=print:key=lavfi.signalstats.YAVG",
             "-an", "-f", "null", "-"],
            capture_output=True, text=True, timeout=90,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    values = [float(value) for value in re.findall(r"lavfi\.signalstats\.YAVG=([0-9.]+)", result.stderr)]
    return sum(values) / len(values) if values else None


def _atmosphere(text, key):
    """A text-free atmospheric backdrop (soft light, fog, particles) tinted to the story's mood (PIL only)."""
    rnd = random.Random(int(key, 16))
    t = text.lower()
    palettes = [
        (("snow", "ice", "winter", "arctic", "frozen", "mountain", "cold"), ((18, 34, 58), (90, 140, 190), (210, 228, 245))),
        (("space", "star", "planet", "galaxy", "telescope", "universe", "orbit"), ((8, 8, 28), (70, 50, 140), (180, 150, 230))),
        (("ocean", "sea", "water", "underwater", "ship", "lake", "river"), ((6, 24, 40), (20, 90, 120), (120, 190, 200))),
        (("fire", "war", "battle", "explosion", "volcano", "burn", "bomb"), ((24, 8, 6), (140, 50, 20), (240, 160, 70))),
        (("forest", "jungle", "animal", "wildlife", "nature", "plant", "tree"), ((8, 22, 14), (40, 100, 60), (170, 210, 130))),
        (("ancient", "temple", "desert", "pyramid", "egypt", "roman", "empire", "history"), ((30, 20, 10), (150, 100, 50), (230, 190, 120))),
    ]
    # No keyword match: pick a cinematic palette per scene (never the same blue twice in a row).
    neutral = [((26, 18, 12), (150, 96, 48), (235, 196, 140)),      # amber / sepia
               ((18, 20, 18), (84, 96, 70), (190, 200, 160)),       # olive / moss
               ((30, 14, 16), (132, 52, 48), (232, 170, 140)),      # oxblood
               ((16, 22, 26), (52, 96, 104), (170, 210, 205)),      # teal
               ((24, 22, 26), (110, 90, 120), (210, 195, 225)),     # dusk violet
               ((20, 20, 20), (112, 108, 100), (225, 220, 205))]    # graphite
    base, mid, light = neutral[int(key, 16) % len(neutral)]
    for words_, pal in palettes:
        if any(w in t for w in words_):
            base, mid, light = pal
            break
    w, h = 480, 270
    img = Image.new("RGB", (w, h), base)
    top = Image.new("RGB", (w, h), tuple(min(255, int(c * 1.5)) for c in base))
    img = Image.composite(top, img, Image.linear_gradient("L").rotate(180).resize((w, h)))
    for _ in range(6):                                     # soft light blobs
        rad = rnd.randint(50, 130)
        cx, cy = rnd.randint(0, w), rnd.randint(0, int(h * 0.8))
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=int(255 * rnd.uniform(0.25, 0.5)))
        mask = mask.filter(ImageFilter.GaussianBlur(rad * 0.55))
        img.paste(Image.new("RGB", (w, h), mid if rnd.random() < 0.7 else light), (0, 0), mask)
    fog = Image.effect_noise((w // 6, h // 6), 60).resize((w, h), Image.BICUBIC).filter(ImageFilter.GaussianBlur(10))
    img.paste(Image.new("RGB", (w, h), light), (0, 0), fog.point(lambda v: int(v * 0.16)))
    draw = ImageDraw.Draw(img)
    for _ in range(45):                                    # drifting particles
        x, y = rnd.randint(0, w - 2), rnd.randint(0, h - 2)
        draw.rectangle((x, y, x + 1, y + 1), fill=light)
    vignette = Image.radial_gradient("L").resize((w, h)).filter(ImageFilter.GaussianBlur(6)).point(lambda v: int(v * 0.75))
    img = Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), img, vignette)
    return img.filter(ImageFilter.GaussianBlur(2.2)).resize((1920, 1080), Image.LANCZOS)


def _context_card(query, beat, setting, wd, variant=0):
    """Relevant, visibly labeled graphic fallback; never substitute unrelated stock."""
    key = hashlib.sha1(f"{query}|{beat}|{setting}|{variant}".encode("utf-8")).hexdigest()[:12]
    dest = Path(wd) / f"context-{key}.png"
    if not dest.exists():
        im = _atmosphere(f"{query} {beat} {setting}", key)
        im.save(dest)
    return {"path": dest, "kind": "image", "reused": False, "source": "Generated context card",
            "asset_id": key, "source_url": f"urn:yt-auto24:context:{key}",
            "license": "Original generated graphic", "license_url": "",
            "license_status": "original_generated", "illustrative": True,
            "match_words": _words(" ".join(str(x) for x in (query, beat, setting) if x)), "match_score": 0,
            "is_context_fallback": True}


def _timeline_card(beat, setting, wd):
    """Render a chronology only from distinct years explicitly present in narration."""
    years = list(dict.fromkeys(re.findall(r"\b(?:1[0-9]{3}|20[0-2][0-9])\b", str(beat))))
    years = sorted(years, key=int)[:5]
    if len(years) < 2:
        return None
    sentences = re.split(r"(?<=[.!?])\s+", str(beat))
    labels = {}
    for year in years:
        sentence = next((row for row in sentences if year in row), "")
        sentence = re.sub(r"\b(?:1[0-9]{3}|20[0-2][0-9])\b", "", sentence)
        sentence = re.sub(r"[^A-Za-z0-9 ,'-]", "", sentence)
        labels[year] = " ".join(sentence.split())[:42] or "Documented event"
    key = hashlib.sha1(("timeline|" + "|".join(years) + "|" + str(beat)).encode()).hexdigest()[:12]
    dest = Path(wd) / f"timeline-{key}.png"
    if not dest.is_file():
        width, height = 1920, 1080
        image = Image.new("RGB", (width, height), (34, 28, 24))
        draw = ImageDraw.Draw(image)
        for x in range(90, width, 90):
            draw.line((x, 0, x, height), fill=(48, 40, 33), width=1)
        for y in range(90, height, 90):
            draw.line((0, y, width, y), fill=(48, 40, 33), width=1)
        def font(names, size):
            for name in names:
                try:
                    return ImageFont.truetype(name, size)
                except OSError:
                    continue
            return ImageFont.load_default()
        kicker = font(["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                       "C:/Windows/Fonts/arialbd.ttf"], 28)
        year_font = font(["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                          "C:/Windows/Fonts/arialbd.ttf"], 64)
        body = font(["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                     "C:/Windows/Fonts/arial.ttf"], 27)
        title_font = font(["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                           "C:/Windows/Fonts/arialbd.ttf"], 48)
        draw.text((110, 92), "CHRONOLOGY · FROM NARRATION", font=kicker, fill=(210, 164, 91))
        draw.text((110, 150), str(setting or "Documented sequence")[:62],
                  font=title_font, fill=(242, 239, 229))
        left, right, line_y = 160, width - 160, 505
        draw.line((left, line_y, right, line_y), fill=(201, 157, 88), width=5)
        for i, year in enumerate(years):
            x = left + round((right - left) * i / max(1, len(years) - 1))
            top = i % 2 == 0
            elbow = line_y - 105 if top else line_y + 105
            draw.ellipse((x - 13, line_y - 13, x + 13, line_y + 13), fill=(242, 206, 140))
            draw.line((x, line_y, x, elbow), fill=(111, 132, 155), width=2)
            draw.text((x - 55, elbow - 82 if top else elbow + 22), year,
                      font=year_font, fill=(244, 221, 176))
            label = labels[year]
            words, rows, row = label.split(), [], ""
            for word in words:
                trial = (row + " " + word).strip()
                if draw.textlength(trial, font=body) > 340 and row:
                    rows.append(row); row = word
                else:
                    row = trial
            if row:
                rows.append(row)
            text_x = min(max(105, x - 170), width - 445)
            text_y = elbow - 8 if top else elbow + 70
            for j, line in enumerate(rows[:3]):
                draw.text((text_x, text_y + j * 38), line, font=body, fill=(207, 216, 226))
        draw.text((110, 940), "EVENTS AND DATES ARE TAKEN FROM CHECKED NARRATION",
                  font=kicker, fill=(151, 164, 181))
        image.save(dest)
    return {"path": dest, "kind": "image", "reused": False, "source": "Generated timeline",
            "asset_id": key, "source_url": f"urn:yt-auto24:timeline:{key}",
            "license": "Original generated graphic", "license_url": "",
            "license_status": "original_generated", "illustrative": True,
            "match_words": _words(str(beat) + " " + str(setting)), "match_score": 1,
            "is_generated_graphic": True}


def gather_shot(q, alt, beat, setting, used, wd, wiki, wiki_cap=0.3, total_shots=100,
                rejected=None, real=""):
    """Find a semantically related asset or create a labeled context graphic."""
    rejected = {str(value) for value in (rejected or [])}
    used.update(rejected)
    bw = _words(beat)
    qwords = _words(q + " " + alt)
    target = bw | qwords
    _veto_context[0] = " ".join((str(beat), q, alt, str(setting or ""), _topic_text[0]))
    if re.search(r"\b(?:before|after|later|earlier|between|by|from|until|century|decade)\b",
                 str(beat), re.I):
        timeline = _timeline_card(beat, setting, wd)
        if timeline:
            credits.add("Generated timeline graphics")
            return timeline
    if wiki and _wiki_used[0] < wiki_cap * total_shots:
        for w in wiki:
            if not w["used"] and (w["words"] & target) and not RELEVANCE.vetoed(" ".join(w["words"]), _veto_context[0]):
                w["used"] = True
                _wiki_used[0] += 1
                attributions.append(w["credit"])
                credits.add("Wikimedia Commons")
                return {"path": w["path"], "kind": "image", "reused": False, "source": "Wikimedia Commons",
                        "asset_id": w["asset_id"], "source_url": w["source_url"],
                        "license": w["license"], "license_url": w["license_url"],
                        "license_status": w["license_status"], "illustrative": False,
                        "credit": w["credit"],
                        "match_words": w["words"], "match_score": len(w["words"] & target)}
    if real:
        # The narrator names a specific person, place or event: look for that exact subject first.
        try:
            hit = _real_subject(real, used, rejected, wd)
        except Exception as exc:
            print(f"named-subject search failed ({type(exc).__name__})")
            hit = None
        if hit:
            return hit
    setting_q = " ".join((setting or "").split()[:5])
    queries = list(dict.fromkeys(x for x in (q, alt, setting_q) if x))
    # Query rights-annotated archives before provider-term stock. The helpers
    # use documented catalog/API endpoints; they do not scrape pages.
    for query in (real, q, alt):
        if query:
            a = _try(_archive(query), query, used, wd, 1)
            if a:
                return a
            a = _try(_loc_free_to_use(query), query, used, wd, 1)
            if a:
                return a
            providers = [_commons_videos, _smithsonian, _europeana, _dvids, _openverse]
            if re.search(r"\b(?:map|located|border|route|region|territory|path|across|spread)\b", str(beat), re.I):
                providers.insert(0, _commons_maps)
            if _historical_flag[0] or re.search(r"\b1[789]\d\d\b", query):
                providers.append(_chronicling)
            providers += [_wellcome, _met, _artic, _cleveland, _rijksmuseum]
            for provider in providers:
                a = _try(_counted(provider, query), query, used, wd, 1)
                if a:
                    return a
    for query in (q, alt):
        if query and any(w in query.lower() for w in NASA_WORDS):
            a = _try(_nasa(query), query, used, wd, 1)
            if a:
                return a
    # Licensed stock is a later fallback under the same semantic match floor.
    # A historical story skips it: modern stock cannot show 1940s Oak Ridge.
    for query in ([] if _historical_flag[0] else queries):
        a = _try(_stock(query, False), query, used, wd, 1)
        if a:
            return a
        a = _try(_stock(query, True), query, used, wd, 1)
        if a:
            return a
    # Before reuse or a text card, accept licensed stock sharing one query word.
    for query in ((q, alt) if not _historical_flag[0] else ()):
        if query:
            for with_photos in (False, True):
                a = _try(_stock(query, with_photos), query, used, wd, 1, strict=False)
                if a:
                    return a
    # Reuse only an asset whose indexed terms overlap this shot; otherwise show a contextual graphic.
    reusable = [a for a in _all
                if a.get("asset_id") not in rejected
                and Path(a.get("path", "")).stem not in rejected
                and a.get("content_hash") not in rejected
                and len(a.get("match_words", set()) & target) >= min(2, max(1, len(target)))
                and not RELEVANCE.vetoed(RELEVANCE.asset_text(a), _veto_context[0])]
    if reusable:
        a = dict(max(reusable, key=lambda item: len(item.get("match_words", set()) & target)))
        a["reused"] = True
        a["match_score"] = len(a.get("match_words", set()) & target)
        return a
    card = _context_card(q or alt, beat, setting, wd, variant=len(rejected))
    credits.add("Generated context cards")
    return card

def rescue_cards(flat, wiki, on_replace):
    """Replace remaining text-free fallback cards with relevant real photos of the story's subject.

    First an unused Commons photo from the subject searches, then a repeat of a real photo or
    clip already in this video (a different crop is applied when rendering). Reuse is capped so the
    quality gate still passes; whatever is left stays a quiet graphic with no text.
    """
    fixed = 0
    cards = [i for i, a in enumerate(flat) if a.get("is_context_fallback")]
    for i in cards:
        fresh = next((w for w in (wiki or []) if not w["used"]), None)
        if fresh:
            fresh["used"] = True
            attributions.append(fresh["credit"])
            credits.add("Wikimedia Commons")
            flat[i] = {"path": fresh["path"], "kind": "image", "reused": False, "source": "Wikimedia Commons",
                       "asset_id": fresh["asset_id"], "source_url": fresh["source_url"],
                       "license": fresh["license"], "license_url": fresh["license_url"],
                       "license_status": fresh["license_status"], "illustrative": False,
                       "credit": fresh["credit"], "match_words": fresh["words"], "match_score": 1}
            on_replace(i)
            fixed += 1
    total = max(1, len(flat))
    budget = int(0.50 * total) - sum(1 for a in flat if a.get("reused"))
    for i in [i for i, a in enumerate(flat) if a.get("is_context_fallback")]:
        if budget <= 0:
            break
        pool = [a for a in flat if a.get("kind") == "image" and not a.get("is_context_fallback")
                and not a.get("is_illustration") and a.get("source") in ("Wikimedia Commons", "Library of Congress")]
        if not pool:
            break
        a = dict(pool[(i + budget) % len(pool)])
        a["reused"] = True
        flat[i] = a
        on_replace(i)
        budget -= 1
        fixed += 1
    print(f"cards replaced by real photos: {fixed} of {len(cards)}", flush=True)
    return fixed


def credit_line():
    src = ", ".join(sorted(credits)) or "no external footage"
    line = f"Visual sources: {src}."
    if "Generated illustrations" in credits:
        line += ("\nSome scenes use AI-generated illustrations (not real photographs or footage) "
                 "where no suitable real footage was available.")
    if attributions:
        line += "\nPhotos: " + "; ".join(dict.fromkeys(attributions))[:1500] + " - via Wikimedia Commons."
    return line

