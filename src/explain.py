"""On-screen explainers that help viewers follow the footage.

Three small, text-only overlays, all planned by one optional model call after the script is final:
  * place / date label  - where and when the scene happens
  * callout             - a key number or name, shown at the moment it is spoken
  * cause -> effect chain - 2-4 steps that build up while the narration explains how/why

Everything is checked against the narration: nothing is shown that the voice does not say.
A failure here never stops a video; the overlays are simply left out.
"""
import re

from .common import cfg, gemini

PLACE_MAX, DATE_MAX, CALLOUT_MAX, STEP_MAX = 40, 24, 28, 26
BOARD_TITLE_MAX, BOARD_LINE_MAX = 22, 30
CHART_TITLE_MAX, CHART_LABEL_MAX = 24, 12

# Modern pictograms from DejaVu Sans (always present with the subtitle font), picked by keyword.
ICONS = [
    (r"nuclear|atomic|radiation|uranium|reactor", "\u2622"), (r"war|battle|army|soldier|weapon|military", "\u2694"),
    (r"electric|power|energy|lightning|voltage", "\u26a1"), (r"flood|rain|storm|dam|river|lake|water", "\u2614"),
    (r"ship|ocean|sea|navy|harbor|harbour|port", "\u2693"), (r"plane|aircraft|flight|airport|aviation", "\u2708"),
    (r"space|rocket|moon|planet|orbit|star", "\u2605"), (r"death|died|killed|victim|fatal", "\u2620"),
    (r"danger|risk|warning|collapse|failure|fail|burst|crash", "\u26a0"), (r"machine|engine|gear|factory|industr", "\u2699"),
    (r"build|construct|bridge|tower|repair", "\u2692"), (r"letter|message|news|report|paper", "\u2709"),
    (r"cold|ice|snow|freez|winter", "\u2744"), (r"recycl|nature|forest|plant|animal", "\u267b"),
]


def icon_for(*texts):
    """One pictograph glyph for the first keyword found in the given texts, else a neutral diamond."""
    blob = " ".join(str(t) for t in texts).lower()
    for pattern, glyph in ICONS:
        if re.search(pattern, blob):
            return glyph
    return "\u25c6"
CUE_RE = re.compile(r"\b(before|after|then|now|today|used to|once|later|earlier)\b", re.I)
EVENT_LABEL_MAX = 22

# Well-known reference sizes (kind -> [(value, name)]). The model only extracts the number from the
# narration; the comparison itself always comes from this table, so it cannot be invented.
REFERENCES = {
    "distance_km": [(0.105, "a football pitch"), (0.33, "the Eiffel Tower laid on its side"), (344, "London to Paris"),
                    (1100, "London to Rome"), (3940, "New York to Los Angeles"), (5570, "London to New York"),
                    (40075, "the distance around the Earth"), (384400, "Earth to the Moon")],
    "height_m": [(12, "a school bus"), (93, "the Statue of Liberty"), (330, "the Eiffel Tower"),
                 (443, "the Empire State Building"), (828, "the Burj Khalifa"), (8849, "Mount Everest")],
    "speed_kmh": [(5, "a walking person"), (45, "Usain Bolt at top speed"), (110, "a cheetah"),
                  (320, "a bullet train"), (900, "a passenger jet"), (1235, "the speed of sound")],
    "area_km2": [(0.007, "a football pitch"), (0.49, "Vatican City"), (59, "Manhattan"), (1572, "London")],
    "mass_t": [(6, "an African elephant"), (150, "a blue whale")],
}


def compare(value, kind):
    """'about 3x the Eiffel Tower' from the reference table, or '' when no sensible comparison exists."""
    refs = REFERENCES.get(kind)
    try:
        value = float(value)
    except (TypeError, ValueError):
        return ""
    if not refs or value <= 0:
        return ""
    ref_value, name = min(refs, key=lambda r: abs(__import__("math").log(value / r[0])))
    ratio = value / ref_value
    if ratio < 0.25 or ratio > 40:
        return ""
    if 0.85 <= ratio <= 1.15:
        return f"about the same as {name}"
    if ratio < 1:
        return f"about {round(ratio * 100 / 5) * 5:.0f}% of {name}"
    return f"about {ratio:.1f}x {name}" if ratio < 10 else f"about {ratio:.0f}x {name}"


def _number(text):
    import re as _re
    m = _re.search(r"\d[\d,]*\.?\d*", str(text))
    return float(m.group(0).replace(",", "")) if m else None


def _text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _key(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value).lower()).strip()


def _words(value):
    return {w for w in re.findall(r"[a-z]{4,}", str(value).lower())}


def _grounded_place(place, corpus):
    return bool(place) and bool(_words(place) & _words(corpus))


def _grounded_date(date, corpus):
    if not date:
        return False
    digits = re.findall(r"\d+", date)
    if digits:
        return all(d in corpus for d in digits)
    return bool(_words(date) & _words(corpus))


def sanitize(raw, narration, corpus):
    """Return a clean explain dict for one scene (possibly empty)."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    place = _text(raw.get("place"))[:PLACE_MAX]
    date = _text(raw.get("date"))[:DATE_MAX]
    if _grounded_place(place, corpus):
        out["place"] = place
    if _grounded_date(date, corpus):
        out["date"] = date
    key_narration = f" {_key(narration)} "
    callouts = []
    for item in (raw.get("callouts") or [])[:3]:
        item = _text(item)[:CALLOUT_MAX]
        if item and f" {_key(item)} " in key_narration and item not in callouts:
            callouts.append(item)
    if callouts:
        out["callouts"] = callouts[:2]
    chain = [_text(x)[:STEP_MAX] for x in (raw.get("chain") or []) if _text(x)]
    narration_words = _words(narration)
    if 2 <= len(chain) <= 4 and sum(1 for step in chain if _words(step) & narration_words) >= max(2, int(len(chain) * 0.6 + 0.5)):
        out["chain"] = chain
    events = []
    for ev in (raw.get("timeline") or [])[:4]:
        if not isinstance(ev, dict):
            continue
        date, label = _text(ev.get("date"))[:12], _text(ev.get("label"))[:EVENT_LABEL_MAX]
        if date and label and _grounded_date(date, narration) and _words(label) & narration_words:
            events.append({"date": date, "label": label})
    if len(events) >= 2:
        out["timeline"] = events
    cmp_ = raw.get("compare")
    if isinstance(cmp_, dict) and CUE_RE.search(str(narration)):
        left, right = _text(cmp_.get("left"))[:16], _text(cmp_.get("right"))[:16]
        low = str(narration).lower()
        if left and right and left.lower() != right.lower() and left.lower() in low and right.lower() in low:
            out["compare"] = {"left": left, "right": right}
    ctx = raw.get("context")
    if isinstance(ctx, dict):
        title, text = _text(ctx.get("title"))[:18], _text(ctx.get("text"))[:120]
        used = _words(text)
        if title and len(used) >= 4 and len(used & _words(corpus)) >= max(3, int(len(used) * 0.6)):
            out["context"] = {"title": title, "text": text}
    route = raw.get("route")
    if isinstance(route, dict):
        start, end = _text(route.get("from"))[:PLACE_MAX], _text(route.get("to"))[:PLACE_MAX]
        if start and end and start.lower() != end.lower() and f" {_key(start)} " in key_narration \
                and f" {_key(end)} " in key_narration:
            out["route"] = {"from": start, "to": end}
    board = raw.get("board")
    if isinstance(board, dict):
        title = _text(board.get("title"))[:BOARD_TITLE_MAX]
        lines = [_text(x)[:BOARD_LINE_MAX] for x in (board.get("lines") or []) if _text(x)][:5]
        grounded = sum(1 for line in lines if _words(line) & narration_words)
        if title and 3 <= len(lines) <= 5 and grounded >= max(3, int(len(lines) * 0.75 + 0.5)):
            out["board"] = {"title": title, "lines": lines}
    chart = raw.get("chart")
    if isinstance(chart, dict):
        title = _text(chart.get("title"))[:CHART_TITLE_MAX]
        items = []
        for it in (chart.get("items") or [])[:4]:
            if not isinstance(it, dict):
                continue
            shown, label = _text(it.get("value"))[:CALLOUT_MAX], _text(it.get("label"))[:CHART_LABEL_MAX]
            number = _number(shown)
            if shown and label and number and number > 0 and f" {_key(shown)} " in key_narration \
                    and (_words(label) & narration_words or f" {_key(label)} " in key_narration):
                items.append({"label": label, "value": shown, "number": float(number)})
        if title and 2 <= len(items) <= 4 and len({round(i["number"], 6) for i in items}) >= 2:
            out["chart"] = {"title": title, "items": items}
    sc = raw.get("scale")
    if isinstance(sc, dict) and sc.get("kind") in REFERENCES:
        shown = _text(sc.get("value"))[:CALLOUT_MAX]
        number = _number(shown)
        note = compare(sc.get("number", number), sc["kind"]) if number else ""
        if shown and note and f" {_key(shown)} " in key_narration:
            out["scale"] = {"value": shown, "note": note}
    if out.get("board"):                      # the board owns the left side of the picture
        for key in ("chain", "context", "scale"):
            out.pop(key, None)
    return out


CASE_ORDER = (("when", "WHEN"), ("where", "WHERE"), ("who", "WHO"), ("with_whom", "WITH WHOM"), ("what", "WHAT"),
              ("why", "WHY"), ("how", "HOW"), ("result", "RESULT"), ("evidence", "EVIDENCE"))
CASE_VALUE_MAX = 30


def sanitize_casefile(raw, corpus):
    """[(LABEL, value)] for the on-screen case file. Every value must be built from words (and every number from
    digits) that appear in the narration, otherwise that row is dropped; fewer than 4 rows means no case file."""
    if not isinstance(raw, dict):
        return []
    corpus_words, corpus_numbers = _words(corpus), set(re.findall(r"\d+", str(corpus)))
    rows = []
    for key, label in CASE_ORDER:
        value = _text(raw.get(key))[:CASE_VALUE_MAX].strip(" .,;:-")
        if not value or value.lower() in ("unknown", "n/a", "none", "not stated"):
            continue
        numbers = set(re.findall(r"\d+", value))
        words = _words(value)
        if numbers and not numbers <= corpus_numbers:
            continue
        if words and len(words & corpus_words) < max(1, int(len(words) * 0.6 + 0.5)):
            continue
        if not words and not numbers:
            continue
        rows.append((label, value))
    return rows if len(rows) >= 4 else []


def plan(scenes, topic=""):
    """Attach scene['explain'] to each scene. Never raises."""
    conf = (cfg().get("explain") or {})
    if conf.get("enabled", True) is False or not scenes:
        return 0
    try:
        rows = [{"number": i + 1, "title": s.get("title", ""), "narration": s.get("narration", "")}
                for i, s in enumerate(scenes)]
        import json
        prompt = (
            "You add short on-screen explainers to a documentary so viewers understand what they see.\n"
            f"Topic: {topic}\n"
            "For each scene return: place (where it happens), date (when), callouts (1-2 key numbers or names "
            "copied EXACTLY as they appear in that scene's narration), chain (2-4 very short steps showing "
            "cause -> effect, only for scenes whose narration explains why/how something happened), "
            "timeline (2-4 dated events in order, each {date, label<=22 chars}, only when the narration states those dates), "
            "scale ({value: the measurement copied EXACTLY from the narration, number: its numeric value, "
            "kind: one of distance_km/height_m/speed_kmh/area_km2/mass_t}, only for one striking measurement; do NOT "
            "write any comparison yourself), "
            "compare ({left, right: two short labels such as '1919' and 'Today' ONLY when the narration itself contrasts the "
            "situation before and after an event; copy the words from the narration}, at most 1 scene), "
            "board (a teacher's blackboard: {title<=22 chars, lines: 3-5 very short lines <=30 chars that walk through the "
            "idea step by step like a maths teacher - the problem or situation, an example or key fact, the steps, and the final "
            "answer/result as the LAST line; every line must use words from the narration}, only for scenes that explain how/why "
            "or a process, at most 4 scenes in the whole video), "
            "route ({from, to}: two real place names, each copied EXACTLY as written in that scene's narration, ONLY when the narration "
            "says something travelled, spread, flowed or moved from one place to the other; the map then shows an arrow, "
            "pins and the distance; at most 4 scenes), "
            "chart (an animated bar chart: {title<=24 chars, items: 2-4 of {label<=12 chars, value: a number copied EXACTLY as it "
            "is written in the narration}} ONLY when the narration states 2-4 comparable numbers of the same kind, e.g. deaths "
            "per year or heights; at most 3 scenes in the whole video), "
            "context ({title: 1-2 words such as BACKGROUND or WHY IT MATTERED, text: one plain sentence <=120 chars of "
            "historical background or aftermath, using only facts stated somewhere in the narration}, for at most 3 scenes).\n"
            "ALSO return one top-level casefile for the whole documentary: {when, where, who, with_whom, what, why, how, result, "
            "evidence}, each a very short phrase <=30 chars (2-5 words) built ONLY from facts and words stated in the narration; "
            "use an empty string for any field the narration does not clearly state or that is still debated (never guess a "
            "cause); evidence = what proof the narration mentions (records, photographs, wreckage, measurements).\n"
            "Be generous but truthful: give a chain for at least 4 scenes that explain why/how, a timeline for every scene "
            "that states two or more dates, and a scale for the 3 most striking measurements in the whole video.\n"
            "Rules: use ONLY facts stated in the narration; never invent. Use empty values when not applicable. "
            f"place <= {PLACE_MAX} chars, date <= {DATE_MAX} chars, each callout <= {CALLOUT_MAX} chars, each chain step "
            f"<= {STEP_MAX} chars (use words from the narration). Use a chain in at most one scene out of three.\n"
             'Return ONLY JSON: {"casefile":{"when":"","where":"","who":"","with_whom":"","what":"","why":"","how":"","result":"","evidence":""},"scenes":[{"number":1,"place":"","date":"","callouts":[],"chain":[],"timeline":[],"scale":null,"context":null,"compare":null,"board":null,"chart":null,"route":null}]}\n'
            "SCENES:\n" + json.dumps(rows, ensure_ascii=False))
        result = gemini(prompt, temperature=0.2, tries=2, total_timeout=120)
        items = result.get("scenes") if isinstance(result, dict) else result
        by_number = {}
        for item in items or []:
            if isinstance(item, dict):
                try:
                    by_number[int(item.get("number"))] = item
                except (TypeError, ValueError):
                    pass
        corpus = " ".join(f"{s.get('title', '')} {s.get('narration', '')}" for s in scenes) + f" {topic}"
        counts = {"place": 0, "callouts": 0, "chain": 0, "timeline": 0, "scale": 0, "board": 0, "chart": 0, "route": 0}
        proposed = {k: sum(1 for item in by_number.values() if item.get(k)) for k in ("chain", "timeline", "scale")}
        for i, scene in enumerate(scenes):
            clean = sanitize(by_number.get(i + 1), scene.get("narration", ""), corpus)
            scene["explain"] = clean
            for k in counts:
                counts[k] += 1 if clean.get(k) else 0
        case = sanitize_casefile(result.get("casefile") if isinstance(result, dict) else None, corpus)
        if case and scenes:
            scenes[0].setdefault("explain", {})["casefile"] = case
        print(f"case file: {len(case)} rows")
        print(f"explainers: place/date {counts['place']}, callouts {counts['callouts']}, chains {counts['chain']}, "
              f"timelines {counts['timeline']}, scale comparisons {counts['scale']}, boards {counts['board']}, charts {counts['chart']}, routes {counts['route']} "
              f"(model proposed: chains {proposed['chain']}, timelines {proposed['timeline']}, scale {proposed['scale']})")
        return sum(counts.values())
    except Exception as exc:
        print(f"explainers skipped ({type(exc).__name__})")
        return 0
