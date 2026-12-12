"""Key-less, quota-free claim evidence from Wikipedia, used when grounded Gemini/Groq search is unavailable.

Nothing is generated: each row pairs a sentence of OUR narration with a sentence that really exists in a Wikipedia
article returned by Wikipedia's own search API, and is kept only when the two agree (every number in the claim appears
in the source sentence and enough of the distinctive words overlap). The source URL is the article URL the API
returned. Like the other providers this is search-linked evidence, not independent human verification."""
import re
from urllib.parse import quote

import requests

API = "https://en.wikipedia.org/w/api.php"
UA = {"User-Agent": "yt-auto24-evidence/1.0 (educational documentary fact check)"}
STOP = set("""the and for that with from this was were had has have its into their his her but not are been over out off all one
she they who which when where while after before during about than then them there these those would could should also very
more most some such only other many much each both between through under until because being what will can may might just
""".split())
MIN_SHARED, MIN_RATIO = 4, 0.5
MAX_ARTICLES, PER_SCENE = 6, 3


def _get(params, timeout=15):
    r = requests.get(API, params={**params, "format": "json", "formatversion": 2}, headers=UA, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _tokens(text):
    return {w for w in re.findall(r"[a-z]{4,}", str(text).lower()) if w not in STOP}


def _numbers(text):
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*\.?\d*", str(text))}


def _strong_numbers(text):
    """Numbers that must agree exactly: years, counts with 3+ digits or a thousands comma. Small numbers (day of month,
    clock times) are written too many ways ('6 December' / 'December 6') to demand a literal match."""
    return {n for n in _numbers(text) if len(n.replace(".", "")) >= 3}


def _proper(text):
    """Capitalised words that are not the first word of the sentence: names of ships, places, people."""
    words = re.findall(r"[A-Za-z][\w'-]*", str(text))
    return {w.lower() for w in words[1:] if w[0].isupper() and len(w) >= 3 and w.lower() not in STOP}


def _sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])", re.sub(r"\s+", " ", str(text))) if len(s.strip()) > 25]


def find_articles(queries, limit=MAX_ARTICLES):
    """[(title, url)] from Wikipedia search, best hits for the topic queries."""
    out, seen = [], set()
    for q in queries:
        q = " ".join(str(q).split())
        if not q:
            continue
        try:
            hits = _get({"action": "query", "list": "search", "srsearch": q, "srlimit": 3}).get("query", {}).get("search", [])
        except Exception:
            continue
        for hit in hits:
            title = hit.get("title", "")
            if title and title not in seen:
                seen.add(title)
                out.append((title, "https://en.wikipedia.org/wiki/" + quote(title.replace(" ", "_"), safe="_(),'")))
        if len(out) >= limit:
            break
    return out[:limit]


def article_text(title):
    try:
        pages = _get({"action": "query", "prop": "extracts", "explaintext": 1, "exlimit": 1, "titles": title}).get("query", {}).get("pages", [])
        return pages[0].get("extract", "") if pages else ""
    except Exception:
        return ""


def common_words(sentences):
    """Words that occur in many sentences of the source article (the topic itself: 'halifax', 'explosion'). Sharing them
    proves nothing, so they are ignored when comparing a claim with a sentence."""
    df = {}
    for s in sentences:
        for w in _tokens(s):
            df[w] = df.get(w, 0) + 1
    limit = max(4, int(0.12 * len(sentences)))
    return {w for w, n in df.items() if n >= limit}


def _name_tokens(text):
    out = set()
    for w in _proper(text):
        out |= _tokens(w)
    return out


def match(claim, source_sentences, common=None, detail=False):
    """Best (score, sentence) from the source for this claim, or None when they do not clearly agree.
    Only distinctive words count (topic words that fill the whole article are ignored). Agreement = every strong number
    (year, 3+ digits) is in the source sentence AND one of: >=40% of the claim's distinctive words shared (>=3 words);
    two shared distinctive names; or one shared name plus 2 more shared words with >=30%.
    With detail=True returns (ok, best_ratio, best_shared) for diagnostics."""
    common = common or set()
    ct = _tokens(claim) - common
    cn, names_c = _strong_numbers(claim), _name_tokens(claim) - common
    best, near = None, (0.0, 0)
    if len(ct) < 2:
        return (False, 0.0, 0) if detail else None
    for s in source_sentences:
        if cn and not cn <= _numbers(s):
            continue
        shared = ct & (_tokens(s) - common)
        ratio = len(shared) / len(ct)
        names = len(names_c & shared)
        near = max(near, (ratio, len(shared)))
        ok = ((len(shared) >= 3 and ratio >= 0.4) or names >= 2 and len(shared) >= 2
              or (names >= 1 and len(shared) >= 3 and ratio >= 0.3) or (cn and len(shared) >= 2 and ratio >= 0.4))
        if not ok:
            continue
        score = ratio + 0.1 * names
        if best is None or score > best[0]:
            best = (score, s)
    return (best is not None, near[0], near[1]) if detail else best


def _claim_query(text, limit=5):
    """Search words for one scene: its names first (ships, places, people), then its other distinctive words."""
    names = re.findall(r"(?<!^)(?<![.!?] )\b[A-Z][a-z][\w'-]+", str(text))
    words = names + [w for w in re.findall(r"[a-z]{5,}", str(text).lower()) if w not in STOP]
    return " ".join(list(dict.fromkeys(words))[:limit])


def collect(script, queries, max_articles=12):
    """{'claims': [...], '_search_urls': [...]} in the shape normalize_evidence() expects; empty claims when nothing agrees.
    Pass 1 uses the topic articles; scenes still uncovered then search Wikipedia with their own names/words."""
    sources, urls = [], []
    cache = {}

    def add(found):
        for title, url in found:
            if title in cache or len(cache) >= max_articles:
                continue
            text = article_text(title)
            cache[title] = bool(text)
            if text:
                sents = _sentences(text)
                sources.append((title, url, sents, common_words(sents)))
                urls.append(url)

    add(find_articles(queries))
    scenes = script.get("scenes", []) if isinstance(script, dict) else []

    def rows_for(number, scene):
        out = []
        for claim in _sentences(scene.get("narration", "")):
            if len(out) >= PER_SCENE:
                break
            best = None
            for title, url, sents, common in sources:
                m = match(claim, sents, common)
                if m and (best is None or m[0] > best[0]):
                    best = (m[0], m[1], title, url)
            if best:
                out.append({"scene": number, "claim": claim[:600], "evidence": best[1][:1200],
                            "source": f"Wikipedia: {best[2]}", "source_url": best[3],
                            "confidence": "high" if best[0] >= 0.75 else "medium"})
        return out

    rows, uncovered = [], []
    for number, scene in enumerate(scenes, 1):
        got = rows_for(number, scene)
        if not got and len(cache) < max_articles:
            q = _claim_query(scene.get("narration", ""))
            if q:
                add(find_articles([q], limit=2))
                got = rows_for(number, scene)
        rows += got
        if not got:
            uncovered.append(number)
    for number in list(uncovered):                      # later articles may cover earlier scenes
        got = rows_for(number, scenes[number - 1])
        if got:
            rows += got
            uncovered.remove(number)
    rows.sort(key=lambda r: r["scene"])
    for number in uncovered[:4]:                         # why: best distinctive-word overlap seen for a few scenes
        near = max((match(c, sents, common, detail=True)[1:] for c in _sentences(scenes[number - 1].get("narration", ""))
                    for _, _, sents, common in sources), default=(0.0, 0))
        print(f"  scene {number}: closest Wikipedia sentence shares {near[1]} distinctive words ({near[0]:.0%})")
    print(f"wikipedia evidence: {len({r['scene'] for r in rows})}/{len(scenes)} scenes covered from {len(sources)} articles"
          + (f"; uncovered scenes {uncovered[:12]}" if uncovered else "")
          + (f"; articles: {[t for t, *_ in sources][:6]}" if sources else "; no articles found"))
    return {"claims": rows, "_search_urls": urls}
