"""Hard relevance rules for footage: a picture that is plainly about something else is never used.

Keyword overlap alone lets "ship" match a cat photo tagged 'ship cat'. These rules add a veto: when a candidate's own
description belongs to a subject domain (space, animals, food and drink, gadgets, sport) that the scene, its query, the
setting and the video topic never mention, the candidate is rejected outright. The same check audits the finished
shot list before export, so a bad pick found late is replaced by a better one or by an honest documentary graphic.
"""
import re

DOMAINS = {
    "space": "astronaut astronauts rocket rockets shuttle spacecraft spaceship satellite galaxy nebula planet telescope "
             "launchpad cosmonaut spacewalk orbit nasa starship falcon apollo",
    "animal": "cat cats kitten kittens dog dogs puppy puppies bird birds parrot horse horses cow cows lion tiger elephant "
              "monkey rabbit bear wolf fox deer pet pets animal animals wildlife butterfly insect",
    "food": "coffee tea cup cups mug saucer espresso latte cappuccino cake pizza burger sandwich fruit vegetable salad "
            "breakfast dessert cocktail wine beer drink cooking recipe kitchen bakery",
    "gadget": "laptop smartphone iphone keyboard gadget robot headphones tablet monitor",
    "sport": "football soccer basketball tennis golf baseball cricket stadium athlete",
    "fashion": "runway fashion lipstick makeup hairstyle swimsuit",
    "industrial": "factory factories refinery refineries warehouse warehouses oilfield oilfields pipeline pipelines "
                 "drill drilling mining mine mines furnace furnaces smelter smelting steelworks foundry foundries "
                 "powerplant turbine turbines generator generators reactor reactors nuclear uranium fuel rods",
    "vehicle": "car cars truck trucks tractor tractors bus buses motorcycle motorcycles airplane aircraft helicopter "
                "ship ships boat boats submarine submarines train trains locomotive locomotives tank tanks",
    "military": "soldier soldiers army navy marines military battlefield weapon weapons rifle rifles artillery "
                "missile missiles warship warships uniform uniforms barracks",
    "medical": "hospital hospitals surgery surgical doctor doctors nurse nurses clinic clinics ambulance ambulances "
               "patient patients medical medicine laboratory lab",
    "legal": "court courtroom courthouse judge judges jury lawyer lawyers trial tribunal prison jail",
    "agriculture": "farm farms farmer farmers tractor tractors crops harvest harvesting cattle livestock barn barns",
}
_WORD = re.compile(r"[a-z]{3,}")


def _tokens(text):
    out = set()
    for w in _WORD.findall(str(text or "").lower()):
        out.add(w)
        if w.endswith("s") and len(w) > 3:
            out.add(w[:-1])
    return out


_DOMAIN_WORDS = {name: _tokens(words) for name, words in DOMAINS.items()}
# Words that only ever name an object (not a person or place), so "Captain Cook" never trips a veto.


def domains_in(text):
    toks = _tokens(text)
    return {name for name, words in _DOMAIN_WORDS.items() if toks & words}


def vetoed(asset_text, context_text):
    """Domains the asset belongs to that the scene context never mentions (empty set = no veto)."""
    return domains_in(asset_text) - domains_in(context_text)


def asset_text(asset):
    """The description a shot was chosen by: its credit line without the '(source; licence)' tail."""
    credit = str(asset.get("credit") or "")
    return re.sub(r"\s*\(.*$", "", credit, flags=re.S) or " ".join(sorted(asset.get("match_words") or []))


GENERATED = ("is_context_fallback", "is_illustration", "is_generated_graphic", "is_map", "is_timeline_card")


def verdict(asset, context_text):
    """(ok, reason) for one chosen shot against its narration/beat/query/topic text."""
    if not isinstance(asset, dict):
        return True, ""
    if any(asset.get(k) for k in GENERATED) or str(asset.get("source", "")).startswith("Generated"):
        return True, ""                                # labelled graphics make no claim to be the real event
    text = asset_text(asset)
    clash = vetoed(text, context_text)
    if clash:
        return False, f"shows {'/'.join(sorted(clash))} but the scene never mentions it ({text[:50]})"
    if asset.get("illustrative") and not (_tokens(text) & _tokens(context_text) - {"video", "stock", "footage"}):
        return False, f"stock clip shares no word with the scene ({text[:50]})"
    return True, ""


def audit(flat, contexts, regather, on_replace, make_card=None):
    """Check every chosen shot; replace a failing one by a fresh search, and if that fails too by a graphic.
    flat: asset dicts in shot order; contexts: scene text per shot. Returns (checked, replaced, kept_wrong)."""
    replaced = kept_wrong = 0
    for i, asset in enumerate(flat):
        ok, reason = verdict(asset, contexts[i] if i < len(contexts) else "")
        if ok:
            continue
        print(f"relevance veto shot {i + 1}: {reason}", flush=True)
        new = None
        try:
            new = regather(i, [asset])
        except Exception as exc:
            print(f"  regather failed ({type(exc).__name__})", flush=True)
        if new is not None and verdict(new, contexts[i])[0]:
            flat[i] = new
        elif make_card is not None:
            flat[i] = make_card(i)
        else:
            kept_wrong += 1
            continue
        on_replace(i)
        replaced += 1
    print(f"relevance audit: {len(flat)} shots checked, {replaced} replaced, {kept_wrong} unresolved", flush=True)
    return len(flat), replaced, kept_wrong
