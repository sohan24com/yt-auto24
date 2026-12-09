"""Last-resort illustrations for shots where no matching real footage exists.

Real footage always comes first. Only a shot that is still weak after every real-footage search
(a text card, a reused clip, or a clip the vision check scored poorly) may be replaced by an
original illustration made with Cloudflare Workers AI (FLUX.1 schnell, free daily allocation).

Rules: painterly style so nobody mistakes it for a photograph, no text, no recognisable real
faces, a hard per-video cap, every failure leaves the existing shot alone, and the description
always says that illustrations were used.
"""
import base64
import hashlib
import io
import os
import time
from pathlib import Path

import requests
from PIL import Image, ImageStat

MODEL = "@cf/black-forest-labs/flux-1-schnell"
STOCK_SOURCES = ("Pexels", "Pixabay", "Coverr")
PASS_SCORE = 2

STYLE = ("Painterly historical documentary illustration, muted cinematic colours, dramatic natural "
         "light, wide 16:9 composition, rich detail, hand-painted look. ")
RULES = (" No text, no letters, no numbers, no logos, no watermark. No recognizable real person: "
         "show people small, from behind, or in silhouette.")


POLLINATIONS_URL = "https://image.pollinations.ai/prompt/"
POLLINATIONS_CAP = 25            # per video: the anonymous tier allows about one image per 15 seconds
NO_KEYLESS_ENV = "YT_AUTO24_NO_KEYLESS_ILLUSTRATIONS"      # set by the test package


class State:
    """Per-build counters so quota trouble stops the whole pass, not just one shot."""

    def __init__(self, cap):
        self.cap, self.calls, self.stopped = int(cap), 0, False
        self.keyless_calls, self.keyless_off = 0, False
        self.last_keyless = 0.0


def _keyless(prompt, dest, state):
    """Last resort without any account: Pollinations' anonymous image endpoint (rate-limited, may be removed).
    Never raises; a 401/402/403/429 or a bad picture switches it off for the rest of this video."""
    if os.environ.get(NO_KEYLESS_ENV) or state.keyless_off or state.keyless_calls >= POLLINATIONS_CAP:
        return False
    wait = 16.0 - (time.time() - state.last_keyless)
    if wait > 0 and state.keyless_calls:
        time.sleep(wait)
    state.keyless_calls += 1
    state.last_keyless = time.time()
    try:
        from urllib.parse import quote
        r = requests.get(POLLINATIONS_URL + quote(prompt[:900], safe=""),
                         params={"width": 1280, "height": 720, "model": "flux", "nologo": "true", "private": "true",
                                 "seed": state.keyless_calls}, timeout=120)
        if r.status_code in (401, 402, 403, 429):
            state.keyless_off = True
            print(f"illustrations: keyless source unavailable, HTTP {r.status_code}; skipping it for this video")
            return False
        if r.status_code != 200 or not str(r.headers.get("content-type", "")).startswith("image"):
            print(f"illustrations: keyless attempt failed, HTTP {r.status_code}")
            return False
        im = Image.open(io.BytesIO(r.content)).convert("RGB")
        if min(im.size) < 512 or ImageStat.Stat(im.convert("L")).stddev[0] < 8:
            raise ValueError("blank or undersized image")
        im.save(dest, quality=92)
        return True
    except Exception as exc:
        print(f"illustrations: keyless attempt failed ({type(exc).__name__})")
        return False


def build_prompt(draw, setting="", beat=""):
    subject = " ".join(str(draw or beat).split())[:420]
    place = " ".join(str(setting or "").split())[:120]
    where = f" Setting and period: {place}." if place else ""
    return (STYLE + "Scene: " + subject + "." + where + RULES)[:1500]


def credentials():
    """Cloudflare (account, token) pairs from the environment; _2, _3 and _4 are spare quotas."""
    pairs = []
    for suffix in ("", "_2", "_3", "_4"):
        account = os.environ.get(f"CLOUDFLARE_ACCOUNT_ID{suffix}", "").strip()
        token = os.environ.get(f"CLOUDFLARE_API_TOKEN{suffix}", "").strip()
        if account and token:
            pairs.append((account, token))
    return pairs


def _call(prompt, dest, state, token, account):
    """True on success, False on an ordinary failure, "quota" when this account is out of allocation."""
    url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{MODEL}"
    for attempt in range(2):
        state.calls += 1
        try:
            r = requests.post(url, headers={"Authorization": f"Bearer {token}"},
                              json={"prompt": prompt, "steps": 4}, timeout=60)
            if r.status_code == 200:
                data = base64.b64decode(r.json()["result"]["image"])
                im = Image.open(io.BytesIO(data)).convert("RGB")
                if min(im.size) < 512 or ImageStat.Stat(im.convert("L")).stddev[0] < 8:
                    raise ValueError("blank or undersized image")
                im.save(dest, quality=92)
                return True
            if r.status_code == 429 and attempt == 0:
                time.sleep(25)              # a burst limit often clears; a daily limit will not
                continue
            if r.status_code in (401, 403, 429):
                try:
                    reason = "; ".join(str(e.get("message", ""))[:140] for e in (r.json().get("errors") or [])[:2])
                except Exception:
                    reason = ""
                print(f"illustrations: account unavailable, HTTP {r.status_code} {reason}".strip())
                return "quota"
            print(f"illustration attempt {attempt + 1}/2 failed: HTTP {r.status_code}")
        except Exception as exc:                # never print bodies or headers
            print(f"illustration attempt {attempt + 1}/2 failed ({type(exc).__name__})")
        time.sleep(2)
    return False


def _stop_if_spent(state):
    if state.keyless_off or state.keyless_calls >= POLLINATIONS_CAP or os.environ.get(NO_KEYLESS_ENV):
        state.stopped = True
    return False


def generate(prompt, dest, state, token=None, account=None):
    """Write one illustration to ``dest``. True on success; sets state.stopped when every account is spent."""
    if token is not None or account is not None:
        creds = [((account or "").strip(), (token or "").strip())]
    else:
        creds = credentials()
    creds = [c for c in creds if c[0] and c[1]]
    if state.stopped or state.calls >= state.cap:
        return False
    if not creds or getattr(state, "cloudflare_spent", False):
        return _keyless(prompt, dest, state) or _stop_if_spent(state)
    while True:
        index = min(getattr(state, "account", 0), len(creds) - 1)
        account_id, api_token = creds[index]
        result = _call(prompt, dest, state, api_token, account_id)
        if result != "quota":
            return bool(result)
        if index + 1 < len(creds):
            state.account = index + 1       # switch to the spare account and retry this shot
            print(f"illustrations: switching to Cloudflare account {index + 2} of {len(creds)}")
            continue
        state.cloudflare_spent = True
        print("illustrations: every Cloudflare account is out of allocation; trying the keyless source")
        return _keyless(prompt, dest, state) or _stop_if_spent(state)


def make_asset(draw, beat, setting, wd, state):
    key = hashlib.sha1(f"{draw}|{beat}|{setting}".encode("utf-8")).hexdigest()[:12]
    dest = Path(wd) / f"illustration-{key}.jpg"
    if not dest.is_file() and not generate(build_prompt(draw, setting, beat), dest, state):
        return None
    return {"path": dest, "kind": "image", "reused": False, "source": "Generated illustrations",
            "asset_id": f"illustration-{key}", "source_url": f"urn:yt-auto24:illustration:{key}",
            "license": "Original AI-generated illustration (FLUX)",
            "license_url": "", "license_status": "original_generated", "illustrative": True,
            "match_words": set(), "match_score": 3, "is_illustration": True}


def is_weak(asset):
    """True when this shot may be swapped for an illustration."""
    if asset.get("is_illustration") or "timeline" in str(asset.get("source", "")).lower():
        return False
    if asset.get("is_context_fallback") or asset.get("reused"):
        return True
    try:                                   # keep real footage even when it is low quality (config footage.keep_low_quality)
        from .common import cfg
        if (cfg().get("footage") or {}).get("keep_low_quality", True):
            return False
    except Exception:
        pass
    score = asset.get("vision_score")
    if score is not None:
        return score < PASS_SCORE
    return asset.get("source") in STOCK_SOURCES and int(asset.get("match_score", 0) or 0) < 2


def fill_weak(flat, beats, draws, wd, setting, on_replace, verifier=None, cap=60):
    """Replace weak shots in ``flat`` (mutated) with illustrations; returns how many were replaced."""
    state = State(cap)
    todo = [i for i, a in enumerate(flat) if is_weak(a)]
    replaced = 0
    for i in todo:
        if state.stopped or state.calls >= state.cap:
            break
        draw = draws[i] if i < len(draws) else ""
        new = make_asset(draw, beats[i], setting, wd, state)
        if not new:
            continue
        old = flat[i]
        old_score = old.get("vision_score")
        if old_score is None:
            old_score = 0
        if verifier is not None and verifier.enabled:
            got = verifier.check([(i, new["path"], beats[i])])
            if i in got:
                new["vision_score"] = got[i]
                if got[i] <= old_score or got[i] < PASS_SCORE:
                    Path(new["path"]).unlink(missing_ok=True)
                    continue
            elif not (old.get("is_context_fallback") or old.get("reused")):
                Path(new["path"]).unlink(missing_ok=True)
                continue
        elif old.get("vision_score", 0) >= 1 and not (old.get("is_context_fallback") or old.get("reused")):
            Path(new["path"]).unlink(missing_ok=True)   # cannot verify; keep the real clip
            continue
        flat[i] = new
        on_replace(i)
        replaced += 1
    print(f"illustrations: {len(todo)} weak shots, {replaced} replaced, {state.calls} image requests", flush=True)
    return replaced
