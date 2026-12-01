"""Claim-to-source evidence validation for grounded documentary fact-checks.

This records search-linked evidence supplied by a grounded provider. It does not
claim that an automated model independently proved every statement.
"""
import ipaddress
from urllib.parse import parse_qsl, urlencode, unquote, urlparse, urlunparse

import requests


_REDIRECT_PARAMS = ("url", "q", "uddg", "target", "dest", "destination", "adurl", "u")


def _safe_https_url(value):
    try:
        parsed = urlparse(str(value).strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        if (parsed.scheme.lower() != "https" or not host or parsed.username or parsed.password
                or host == "localhost" or host.endswith((".localhost", ".local", ".internal"))):
            return None
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address and not address.is_global:
            return None
        port = parsed.port
        netloc = host if port in (None, 443) else f"{host}:{port}"
        query = urlencode(sorted(parse_qsl(parsed.query, keep_blank_values=True)), doseq=True)
        return urlunparse(("https", netloc, parsed.path or "/", "", query, ""))
    except (TypeError, ValueError):
        return None


def _url_variants(value):
    """Canonical URL plus direct targets embedded in common search redirect URLs."""
    variants = set()
    current = str(value or "").strip()
    for _ in range(4):
        normalized = _safe_https_url(current)
        if not normalized:
            break
        variants.add(normalized)
        parsed = urlparse(current)
        host = (parsed.hostname or "").lower().rstrip(".")
        redirect_host = (host == "google.com" or host.endswith(".google.com")
                         or host == "vertexaisearch.cloud.google.com"
                         or host == "duckduckgo.com" or host.endswith(".duckduckgo.com"))
        target = None
        if redirect_host:
            for key, item in parse_qsl(parsed.query, keep_blank_values=True):
                if key.lower() in _REDIRECT_PARAMS and item.startswith(("https://", "http://")):
                    target = unquote(item)
                    break
        if not target:
            break
        current = target
    return variants


def _resolve_search_redirect(url):
    """Resolve provider-supplied HTTPS results only; read at most a byte and fail closed."""
    normalized = _safe_https_url(url)
    if not normalized:
        return None
    try:
        address = ipaddress.ip_address(urlparse(normalized).hostname or "")
        if not address.is_global:
            return None
    except ValueError:
        pass
    session = requests.Session()
    session.max_redirects = 5
    response = None
    try:
        response = session.get(
            normalized, allow_redirects=True, stream=True, timeout=(1, 2),
            headers={"Range": "bytes=0-0", "User-Agent": "yt-auto24-source-check/1.0"},
        )
        return _safe_https_url(response.url)
    except requests.RequestException:
        return None
    finally:
        if response is not None:
            response.close()
        session.close()


def gemini_search_urls(payload):
    """Read only provider-returned Google Search grounding chunks, never model text."""
    urls = []
    candidates = payload.get("candidates", []) if isinstance(payload, dict) else []
    for candidate in candidates if isinstance(candidates, list) else []:
        if not isinstance(candidate, dict):
            continue
        metadata = candidate.get("groundingMetadata", candidate.get("grounding_metadata", {}))
        chunks = (metadata.get("groundingChunks", metadata.get("grounding_chunks", []))
                  if isinstance(metadata, dict) else [])
        for chunk in chunks if isinstance(chunks, list) else []:
            web = chunk.get("web", {}) if isinstance(chunk, dict) else {}
            uri = (web.get("uri") or web.get("url")) if isinstance(web, dict) else None
            if uri and _safe_https_url(uri):
                urls.append(str(uri))
    return list(dict.fromkeys(urls))


def groq_search_urls(payload):
    """Read URLs from Groq Responses browser-search results/citation annotations."""
    urls = []
    if not isinstance(payload, dict):
        return urls

    def add_rows(rows):
        if not isinstance(rows, list):
            return
        for row in rows:
            if isinstance(row, dict):
                url = row.get("url") or row.get("uri")
                if url and _safe_https_url(url):
                    urls.append(str(url))

    for key in ("search_results", "browser_search_results", "citations"):
        add_rows(payload.get(key))
    output = payload.get("output", [])
    for item in output if isinstance(output, list) else []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("type", "")).lower()
        if "search" in kind and "message" not in kind:
            for key in ("results", "search_results", "citations"):
                add_rows(item.get(key))
        annotations = list(item.get("annotations", [])) if isinstance(item.get("annotations"), list) else []
        for part in item.get("content", []) if isinstance(item.get("content"), list) else []:
            if isinstance(part, dict) and isinstance(part.get("annotations"), list):
                annotations.extend(part["annotations"])
        for annotation in annotations:
            if not isinstance(annotation, dict):
                continue
            kind = str(annotation.get("type", "url_citation")).lower()
            citation = annotation.get("url_citation", annotation)
            if kind in ("url_citation", "citation", "web_citation") and isinstance(citation, dict):
                url = citation.get("url") or citation.get("uri")
                if url and _safe_https_url(url):
                    urls.append(str(url))
    return list(dict.fromkeys(urls))


def normalize_evidence(result, scene_count, search_urls=None):
    """Return normalized evidence rows or (empty, reason) when evidence is inadequate."""
    raw = result.get("claims") if isinstance(result, dict) else None
    if not isinstance(raw, list) or not raw:
        return [], "no claim evidence returned"

    provider_urls = []
    for provider_url in search_urls or []:
        if _safe_https_url(provider_url):
            provider_urls.append(str(provider_url))
    direct_urls = {variant for provider_url in provider_urls
                   for variant in _url_variants(provider_url)}
    tried_redirects = set()
    resolved_urls = set()

    rows = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        claim = " ".join(str(item.get("claim", "")).split())
        evidence = " ".join(str(item.get("evidence", "")).split())
        source = " ".join(str(item.get("source", "")).split())
        url = str(item.get("source_url", "")).strip()
        scene = item.get("scene")
        try:
            scene_no = int(str(scene).lower().replace("scene", "").replace("_", "").strip())
        except (TypeError, ValueError):
            continue
        normalized_url = _safe_https_url(url)
        url_matches = bool(normalized_url and direct_urls.intersection(_url_variants(url)))
        if normalized_url and not url_matches and provider_urls:
            for provider_url in provider_urls:
                if provider_url not in tried_redirects:
                    tried_redirects.add(provider_url)
                    final_url = _resolve_search_redirect(provider_url)
                    if final_url:
                        resolved_urls.add(final_url)
                if resolved_urls.intersection(_url_variants(url)):
                    url_matches = True
                    break
        if not (1 <= scene_no <= scene_count and len(claim) >= 12 and len(evidence) >= 20
                and source and normalized_url and url_matches):
            continue
        key = (scene_no, claim.casefold(), normalized_url)
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "scene": scene_no,
            "claim": claim[:600],
            "evidence": evidence[:1200],
            "source": source[:200],
            "source_url": normalized_url[:2000],
            "confidence": str(item.get("confidence", "unrated"))[:40],
        })
    if not rows:
        return [], "no valid HTTPS claim-to-source rows"
    required_scenes = min(int(scene_count), 8)
    if len({row["scene"] for row in rows}) < required_scenes:
        return [], f"claim evidence covers fewer than {required_scenes} story scenes"
    return rows, None


def evidence_record(rows, reason=None):
    """Build a public-safe status record; never call model output independently verified."""
    if rows:
        return {
            "status": "search_linked",
            "claims": rows,
            "source_count": len({r["source_url"] for r in rows}),
            "warning": "Search-linked model evidence; editorial review is still required.",
        }
    return {
        "status": "not_verified",
        "claims": [],
        "source_count": 0,
        "warning": "Automated search evidence is unavailable or incomplete; review claims before publishing.",
        "reason": str(reason or "insufficient evidence")[:240],
    }


def manifest_rows(assets):
    """Keep asset provenance/licensing fields in a JSON-serializable manifest."""
    rows = []
    for asset in assets or []:
        rows.append({
            "asset_id": str(asset.get("asset_id", "")),
            "source": str(asset.get("source", "unknown")),
            "source_url": str(asset.get("source_url", "")),
            "license": str(asset.get("license", "unknown")),
            "license_url": str(asset.get("license_url", "")),
            "license_status": str(asset.get("license_status", "review_required")),
            "credit": str(asset.get("credit", "")),
            "illustrative": bool(asset.get("illustrative", True)),
            "match_score": int(asset.get("match_score", 0) or 0),
            "context_fallback": bool(asset.get("is_context_fallback", False)),
            "reused": bool(asset.get("reused", False)),
            "vision_score": asset.get("vision_score"),
            "ai_illustration": bool(asset.get("is_illustration", False)),
        })
    return rows

