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
MAX_ARTICLES, PER_SCENE = 4, 2


def _get(params, timeout=15):
    r = requests.get(API, params={**params, "format": "json", "formatversion": 2}, headers=UA, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _tokens(text):
    return {w for w in re.findall(r"[a-z]{4,}", str(text).lower()) if w not in STOP}


def _numbers(text):
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*\.?\d*", str(text))}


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


def match(claim, source_sentences):
    """Best (score, sentence) from the source for this claim, or None when they do not clearly agree."""
    ct, cn = _tokens(claim), _numbers(claim)
    need = MIN_SHARED - 1 if cn else MIN_SHARED     # a matching number is itself strong evidence
    if len(ct) < need:
        return None
    best = None
    for s in source_sentences:
        st = _tokens(s)
        shared = ct & st
        if len(shared) < need or len(shared) / len(ct) < MIN_RATIO:
            continue
        if cn and not cn <= _numbers(s):          # every number we state must be in the source sentence
            continue
        score = len(shared) / len(ct)
        if best is None or score > best[0]:
            best = (score, s)
    return best


def collect(script, queries):
    """{'claims': [...], '_search_urls': [...]} in the shape normalize_evidence() expects; empty claims when nothing agrees."""
    articles = find_articles(queries)
    sources = []
    for title, url in articles:
        text = article_text(title)
        if text:
            sources.append((title, url, _sentences(text)))
    rows = []
    for number, scene in enumerate(script.get("scenes", []) if isinstance(script, dict) else [], 1):
        found = 0
        for claim in _sentences(scene.get("narration", "")):
            if found >= PER_SCENE:
                break
            best = None
            for title, url, sents in sources:
                m = match(claim, sents)
                if m and (best is None or m[0] > best[0]):
                    best = (m[0], m[1], title, url)
            if best:
                rows.append({"scene": number, "claim": claim[:600], "evidence": best[1][:1200],
                             "source": f"Wikipedia: {best[2]}", "source_url": best[3],
                             "confidence": "high" if best[0] >= 0.75 else "medium"})
                found += 1
    return {"claims": rows, "_search_urls": [url for _, url in articles]}
