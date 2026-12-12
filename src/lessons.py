"""Validation for the extra teaching panels (pie, line, Q&A, pros/cons, risk, cutaway).

Every sanitizer takes the model's proposal plus the scene narration and returns a clean dict or None. Rules shared by all:
numbers must appear in the narration, wording must be built from narration words, and where a rule needs a cue in the
narration (advantages, risks, a layer order) that cue must be there. Anything unproven is dropped, never repaired."""
import re

from .explain import _key, _number, _text, _words


def _nums(text):
    return {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*\.?\d*", str(text))}


def _grounded(text, narration, share=0.7):
    words = _words(text)
    if not words:
        return False
    return len(words & _words(narration)) >= max(1, int(len(words) * share + 0.5)) and _nums(text) <= _nums(narration)


def _in_narration(token, narration):
    return bool(_key(token)) and f" {_key(token)} " in f" {_key(narration)} "


def sanitize_pie(raw, narration):
    """2-5 shares stated in the narration. Percentages must not exceed 100 in total; plain amounts become shares
    computed here (amount / total), so no percentage is ever invented."""
    if not isinstance(raw, dict):
        return None
    items = []
    for it in (raw.get("items") or [])[:5]:
        if not isinstance(it, dict):
            continue
        label, shown = _text(it.get("label"))[:16], _text(it.get("value"))[:12]
        number = _number(shown)
        if label and number and number > 0 and _in_narration(shown, narration) and _words(label) & _words(narration):
            items.append({"label": label, "value": shown, "number": number, "pct": shown.endswith("%")})
    title = _text(raw.get("title"))[:26]
    if not title or not 2 <= len(items) <= 5 or len({i["label"].lower() for i in items}) != len(items):
        return None
    if len({i["pct"] for i in items}) != 1:            # do not mix percentages with plain amounts
        return None
    total = sum(i["number"] for i in items)
    if items[0]["pct"] and total > 100.5:
        return None
    for i in items:
        i["share"] = (i["number"] / (100.0 if i["pct"] else total))
    return {"title": title, "items": items}


def sanitize_line(raw, narration):
    """3-6 (x, y) points in increasing x, both numbers stated in the narration, e.g. a value per year."""
    if not isinstance(raw, dict):
        return None
    pts = []
    for p in (raw.get("points") or [])[:6]:
        if not isinstance(p, dict):
            continue
        x, y = _text(p.get("x"))[:10], _text(p.get("y"))[:12]
        if x and _number(x) is not None and _number(y) is not None and _in_narration(x, narration) \
                and _in_narration(y, narration):
            pts.append({"x": x, "y": y, "xn": _number(x), "yn": _number(y)})
    title = _text(raw.get("title"))[:26]
    xs = [p["xn"] for p in pts]
    if not title or len(pts) < 3 or xs != sorted(xs) or len(set(xs)) != len(xs) or len({p["yn"] for p in pts}) < 2:
        return None
    out = {"title": title, "unit": _text(raw.get("unit"))[:14], "points": pts}
    if str(raw.get("style", "")).lower() == "area":
        out["style"] = "area"                  # same validated points, drawn with the area under the line filled
    return out


def sanitize_qa(raw, narration):
    """A question and an answer taken from ONE sentence of the narration (>= 75% of the answer's words and all its
    numbers must appear in that sentence)."""
    if not isinstance(raw, dict):
        return None
    question, answer = _text(raw.get("question"))[:80], _text(raw.get("answer"))[:90]
    if not question.endswith("?") or not _words(question) & _words(narration):
        return None
    aw = _words(answer)
    if len(aw) < 2:
        return None
    for sentence in re.split(r"(?<=[.!?])\s+", str(narration)):
        if len(aw & _words(sentence)) >= int(len(aw) * 0.75 + 0.5) and _nums(answer) <= _nums(sentence):
            return {"question": question, "answer": answer}
    return None


PRO_CUES = re.compile(r"\b(advantage\w*|benefit\w*|help\w*|allow\w*|improv\w+|strength\w*|gain\w*|saved|safer|faster|cheaper)\b", re.I)
CON_CUES = re.compile(r"\b(disadvantage|drawback|problem\w*|cost\w*|failed|risk\w*|danger\w*|harm\w*|loss\w*|however|but|"
                      r"unfortunately|weak\w*|slow\w*)\b", re.I)


def sanitize_proscons(raw, narration):
    if not isinstance(raw, dict) or not PRO_CUES.search(str(narration)) or not CON_CUES.search(str(narration)):
        return None
    sides = {}
    for key in ("pros", "cons"):
        sides[key] = [t for t in (_text(x)[:36] for x in (raw.get(key) or [])[:3]) if t and _grounded(t, narration)]
    title = _text(raw.get("title"))[:26] or "Pros and cons"
    if not sides["pros"] or not sides["cons"] or len(sides["pros"]) + len(sides["cons"]) < 3:
        return None
    return {"title": title, **sides}


LEVEL_CUES = {"HIGH": r"high|severe|deadly|major|serious|dangerous|fatal|extreme|critical",
              "MEDIUM": r"moderate|medium|some",
              "LOW": r"low|minor|small|slight|limited|rare"}
RISK_CUE = re.compile(r"\b(risk\w*|danger\w*|threat\w*|hazard\w*|deadly|toxic|collapse\w*|explo\w+|fatal|unsafe)\b", re.I)


def sanitize_risk(raw, narration):
    """2-4 risks, each 'risk -> effect' built from the narration. A HIGH/MEDIUM/LOW badge is shown only when the
    narration itself uses a matching severity word."""
    if not isinstance(raw, dict) or not RISK_CUE.search(str(narration)):
        return None
    items = []
    for it in (raw.get("items") or [])[:4]:
        if not isinstance(it, dict):
            continue
        risk, effect = _text(it.get("risk"))[:30], _text(it.get("effect"))[:34]
        if not (risk and effect and _grounded(risk, narration) and _grounded(effect, narration)):
            continue
        level = _text(it.get("level")).upper()
        if level not in LEVEL_CUES or not re.search(rf"\b({LEVEL_CUES[level]})\b", str(narration), re.I):
            level = ""
        items.append({"risk": risk, "effect": effect, "level": level})
    title = _text(raw.get("title"))[:26] or "Risk analysis"
    return {"title": title, "items": items} if len(items) >= 2 else None


CUTAWAY_CUE = re.compile(r"\b(underground|beneath|below|under|layer\w*|inside|within|depth|deep|cross.section|surface|"
                         r"beneath|core|chamber|shaft|floor\w*)\b", re.I)


def sanitize_cutaway(raw, narration):
    """3-5 labelled layers from top to bottom. Every label (and each note) must come from the narration and the
    narration must describe a vertical / inside structure. Drawn as a schematic, and tagged SCHEMATIC."""
    if not isinstance(raw, dict) or not CUTAWAY_CUE.search(str(narration)):
        return None
    layers = []
    for it in (raw.get("layers") or [])[:5]:
        if not isinstance(it, dict):
            continue
        label, note = _text(it.get("label"))[:20], _text(it.get("note"))[:34]
        if label and _in_narration(label, narration) and (not note or _grounded(note, narration)):
            layers.append({"label": label, "note": note})
    # the order must follow the narration: labels first appear in the same sequence
    low = _key(narration)
    pos = [low.find(_key(l["label"])) for l in layers]
    if len(layers) < 3 or pos != sorted(pos) or len(set(pos)) != len(pos):
        return None
    return {"title": _text(raw.get("title"))[:26] or "Cutaway", "layers": layers}


def sanitize_all(raw, narration):
    """{pie, line, qa, proscons, risk, cutaway} - only the ones that validate."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key, fn in (("pie", sanitize_pie), ("line", sanitize_line), ("qa", sanitize_qa), ("proscons", sanitize_proscons),
                    ("risk", sanitize_risk), ("cutaway", sanitize_cutaway)):
        try:
            value = fn(raw.get(key), narration)
        except Exception:
            value = None
        if value:
            out[key] = value
    return out
