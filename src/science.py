"""Schematic science diagrams (DNA, atom, cell, water cycle, earthquake, volcano, solar system, heart, brain, blood
circulation, ecosystem, food chain).

Rules that keep them honest: a diagram is only made when the narration of that scene names its subject; every label is
standard textbook terminology (fixed here, nothing generated); sizes and distances are NOT to scale, and each card
says SCHEMATIC. The diagram appears when the narrator says the trigger word. One diagram per scene, and each subject
at most once per video."""
import math
import re
from pathlib import Path

from .mapview import _font
from .panels import _card, _finish, _fit_font, GOLD, WHITE, GREY

TRIGGERS = [
    ("dna", r"\b(dna|double helix|genes?|genetic code|chromosomes?)\b"),
    ("atom", r"\b(atoms?|atomic structure|electrons?|protons?|neutrons?|nucleus of an atom)\b"),
    ("cell", r"\b(cells?|cell membrane|mitochondri\w+|organelles?)\b"),
    ("water_cycle", r"\b(water cycle|evaporat\w+|condensation|precipitation)\b"),
    ("earthquake", r"\b(earthquakes?|seismic|epicent\w+|tremors?|fault line)\b"),
    ("volcano", r"\b(volcano\w*|magma|lava|eruption|erupted)\b"),
    ("solar", r"\b(solar system|planets?|mercury|venus|jupiter|saturn|neptune)\b"),
    ("heart", r"\b(heart|heartbeat|ventricle|atrium|aorta)\b"),
    ("brain", r"\b(brain|cerebrum|cerebellum|neurons?)\b"),
    ("circulation", r"\b(blood circulation|circulatory|bloodstream|arteries|veins|blood vessels?)\b"),
    ("ecosystem", r"\b(ecosystems?|habitat|biodiversity)\b"),
    ("food_chain", r"\b(food chains?|food web|predators?|prey|herbivores?|carnivores?)\b"),
]


def pick(narration, used=()):
    """(subject, trigger word) for the first subject the narration names that has not been used, else (None, None)."""
    for name, pattern in TRIGGERS:
        if name in used:
            continue
        m = re.search(pattern, str(narration), re.I)
        if m:
            return name, m.group(0)
    return None, None


def _tag(d, text, xy, size=22, fill=WHITE, anchor="l"):
    x, y = xy
    f = _font(size)
    while size > 13 and (d.textlength(text, font=f) + (x if anchor == "l" else 0) > 628):   # never run off the card
        size -= 1
        f = _font(size)
    w = d.textlength(text, font=f)
    if anchor == "c":
        x -= w / 2
    elif anchor == "r":
        x -= w
    d.text((x, y), text, font=f, fill=fill)


def _arrow(d, a, b, fill=GOLD, width=4):
    d.line([a, b], fill=fill, width=width)
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    for s in (-0.45, 0.45):
        d.line([b, (b[0] - 14 * math.cos(ang + s), b[1] - 14 * math.sin(ang + s))], fill=fill, width=width)


def _dot(d, c, r, fill, outline=None):
    d.ellipse([c[0] - r, c[1] - r, c[0] + r, c[1] + r], fill=fill, outline=outline)


def _base(title):
    img, d = _card(title, "SCHEMATIC")
    return img, d


def dna(path):
    img, d = _base("DNA double helix")
    cx0, cx1, cy, amp = 70, 400, 280, 70
    pairs = [("A", "T", (255, 214, 10, 255)), ("C", "G", (120, 200, 255, 255))]
    prev = None
    for i in range(0, 331, 6):
        x = cx0 + i
        y1, y2 = cy + amp * math.sin(i / 38), cy - amp * math.sin(i / 38)
        if prev:
            d.line([prev[0], (x, y1)], fill=WHITE, width=5)
            d.line([prev[1], (x, y2)], fill=GREY, width=5)
        prev = ((x, y1), (x, y2))
        if i % 30 == 0:
            a, b, col = pairs[(i // 30) % 2]
            d.line([(x, y1), (x, y2)], fill=col, width=4)
    _tag(d, "Sugar-phosphate", (420, 170), 22)
    _tag(d, "backbone", (420, 196), 22)
    d.line([(415, 190), (385, 215)], fill=GOLD, width=2)
    _tag(d, "Base pairs", (420, 270), 22)
    _tag(d, "A pairs with T", (420, 300), 22, GOLD)
    _tag(d, "C pairs with G", (420, 328), 22, (120, 200, 255, 255))
    return _finish_save(img, path)


def atom(path):
    img, d = _base("Atom structure")
    c = (250, 290)
    for r, n in ((60, 2), (105, 8)):
        d.ellipse([c[0] - r, c[1] - r, c[0] + r, c[1] + r], outline=GREY, width=2)
        for k in range(n):
            a = 2 * math.pi * k / n + 0.5
            _dot(d, (c[0] + r * math.cos(a), c[1] + r * math.sin(a)), 8, (120, 200, 255, 255))
    for k, (dx, dy) in enumerate(((-9, -9), (9, -9), (0, 9), (-10, 8), (11, 8))):
        _dot(d, (c[0] + dx, c[1] + dy), 11, GOLD if k % 2 == 0 else GREY)
    _tag(d, "Nucleus", (400, 200), 24, GOLD)
    _tag(d, "protons + neutrons", (400, 230), 21)
    _tag(d, "Electrons", (400, 290), 24, (120, 200, 255, 255))
    _tag(d, "orbit in shells", (400, 320), 21)
    return _finish_save(img, path)


def cell(path):
    img, d = _base("Animal cell")
    d.ellipse([40, 130, 400, 430], outline=GOLD, width=5, fill=(60, 60, 60, 120))
    d.ellipse([140, 230, 240, 330], fill=(120, 140, 255, 255), outline=WHITE, width=3)
    d.ellipse([270, 180, 350, 220], fill=(255, 140, 90, 255))
    d.ellipse([90, 340, 170, 380], fill=(255, 140, 90, 255))
    for x, y in ((100, 200), (120, 260), (290, 350), (340, 290)):
        _dot(d, (x, y), 6, GREY)
    for text, y in (("Cell membrane", 150), ("Nucleus", 270), ("Mitochondrion", 210), ("Cytoplasm", 340)):
        _tag(d, text, (420, y), 22, WHITE)
    d.line([(415, 160), (385, 170)], fill=GOLD, width=2)
    d.line([(418, 282), (240, 282)], fill=GOLD, width=2)
    d.line([(418, 222), (352, 205)], fill=GOLD, width=2)
    d.line([(418, 352), (330, 352)], fill=GOLD, width=2)
    return _finish_save(img, path)


def water_cycle(path):
    img, d = _base("Water cycle")
    d.rectangle([40, 400, 600, 440], fill=(60, 110, 200, 255))
    d.polygon([(380, 400), (600, 400), (600, 300), (520, 250), (440, 330)], fill=(90, 90, 90, 255))
    _dot(d, (90, 150), 34, GOLD)
    for dx in (0, 70, 140):
        d.ellipse([300 + dx - 30, 140, 300 + dx + 40, 190], fill=(210, 210, 210, 255))
    _arrow(d, (150, 395), (170, 260)); _tag(d, "Evaporation", (40, 300), 22, GOLD)
    _arrow(d, (230, 250), (290, 190)); _tag(d, "Condensation", (230, 215), 21, GOLD)
    _arrow(d, (360, 205), (360, 300)); _tag(d, "Precipitation", (380, 235), 22, GOLD)
    _arrow(d, (470, 330), (430, 395)); _tag(d, "Collection", (240, 450), 22, GOLD)
    return _finish_save(img, path)


def earthquake(path):
    img, d = _base("Earthquake")
    d.rectangle([40, 190, 600, 450], fill=(110, 80, 60, 255))
    d.line([(300, 190), (360, 450)], fill=(20, 20, 20, 255), width=6)
    focus = (330, 340)
    for r in (22, 44, 66):
        d.ellipse([focus[0] - r, focus[1] - r, focus[0] + r, focus[1] + r], outline=GOLD, width=3)
    _dot(d, focus, 8, (255, 90, 60, 255))
    epi = (330, 190)
    _dot(d, epi, 8, (255, 255, 255, 255))
    d.line([focus, epi], fill=GREY, width=2)
    _tag(d, "Epicenter (surface)", (350, 150), 22, WHITE)
    _tag(d, "Focus (underground)", (352, 360), 22, WHITE)
    _tag(d, "Fault", (390, 410), 22, GOLD)
    _tag(d, "Seismic waves spread outwards", (60, 200), 21, WHITE)
    return _finish_save(img, path)


def volcano(path):
    img, d = _base("Volcano cross-section")
    d.polygon([(40, 450), (230, 230), (260, 230), (340, 230), (370, 230), (560, 450)], fill=(110, 80, 60, 255))
    d.polygon([(290, 450), (300, 230), (320, 230), (330, 450)], fill=(255, 110, 40, 255))
    d.ellipse([220, 400, 400, 460], fill=(255, 90, 40, 255))
    d.polygon([(245, 230), (275, 205), (345, 205), (375, 230)], fill=(255, 140, 60, 255))
    for x, y, r in ((300, 165, 26), (330, 140, 34), (360, 115, 40)):
        _dot(d, (x, y), r, (150, 150, 150, 230))
    _tag(d, "Ash cloud", (400, 100), 21)
    _tag(d, "Crater", (380, 205), 21, WHITE)
    _tag(d, "Conduit", (345, 320), 21, WHITE)
    _tag(d, "Magma chamber", (410, 425), 21, GOLD)
    return _finish_save(img, path)


def solar(path):
    img, d = _base("Solar system")
    names = ["Mercury", "Venus", "Earth", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune"]
    sizes = [7, 11, 12, 9, 26, 22, 16, 16]
    _dot(d, (30, 270), 24, GOLD)
    x = 85
    for n, r in zip(names, sizes):
        _dot(d, (x, 270), r, (120, 190, 255, 255) if n == "Earth" else (190, 190, 190, 255))
        f = _font(15)
        d.text((x - d.textlength(n, font=f) / 2, 310 + (22 if names.index(n) % 2 else 0)), n, font=f, fill=WHITE)
        x += 38 + r
    _tag(d, "Order from the Sun - sizes and distances not to scale", (30, 400), 19, GREY)
    return _finish_save(img, path)


def heart(path):
    img, d = _base("The human heart")
    d.polygon([(250, 430), (130, 300), (125, 220), (170, 180), (250, 215), (330, 180), (375, 220), (370, 300)], fill=(190, 50, 60, 255))
    d.line([(250, 215), (250, 400)], fill=(20, 20, 20, 255), width=5)
    d.line([(135, 295), (365, 295)], fill=(20, 20, 20, 255), width=5)
    for text, xy in (("Right atrium", (62, 245)), ("Left atrium", (262, 245)), ("Right ventricle", (80, 340)), ("Left ventricle", (262, 340))):
        _tag(d, text, xy, 18, WHITE)
    _tag(d, "4 chambers: 2 atria (top), 2 ventricles (bottom)", (40, 440), 19, GOLD)
    _arrow(d, (250, 180), (250, 130)); _tag(d, "Aorta: oxygen-rich blood to the body", (150, 100), 19, WHITE)
    return _finish_save(img, path)


def brain(path):
    img, d = _base("The human brain")
    d.ellipse([60, 150, 460, 380], fill=(200, 140, 150, 255), outline=WHITE, width=3)
    d.ellipse([300, 330, 440, 410], fill=(150, 120, 190, 255), outline=WHITE, width=3)
    d.rectangle([250, 360, 290, 440], fill=(120, 150, 170, 255))
    for text, xy in (("Frontal lobe", (80, 220)), ("Parietal lobe", (200, 175)), ("Occipital", (350, 230)), ("Temporal lobe", (160, 320))):
        _tag(d, text, xy, 18, (30, 30, 30, 255))
    _tag(d, "Cerebellum", (450, 365), 20, GOLD)
    _tag(d, "Brainstem", (300, 425), 20, GOLD)
    _tag(d, "Cerebrum = the large upper part", (60, 120), 19, WHITE)
    return _finish_save(img, path)


def circulation(path):
    img, d = _base("Blood circulation")
    _dot(d, (260, 280), 46, (190, 50, 60, 255)); _tag(d, "Heart", (238, 270), 20)
    d.rounded_rectangle([60, 360, 200, 410], radius=20, fill=(90, 120, 200, 255)); _tag(d, "Lungs", (100, 372), 22)
    d.rounded_rectangle([330, 190, 530, 240], radius=20, fill=(200, 120, 70, 255)); _tag(d, "Body organs", (355, 202), 22)
    _arrow(d, (305, 270), (400, 245), (255, 90, 90, 255)); _tag(d, "Arteries: oxygen-rich", (330, 150), 19, (255, 120, 120, 255))
    _arrow(d, (440, 245), (310, 310), (120, 160, 255, 255)); _tag(d, "Veins: oxygen-poor", (330, 330), 19, (140, 180, 255, 255))
    _arrow(d, (225, 305), (160, 360), (120, 160, 255, 255)); _arrow(d, (120, 355), (225, 300), (255, 90, 90, 255))
    _tag(d, "Capillaries link arteries and veins", (60, 440), 19, GREY)
    return _finish_save(img, path)


def ecosystem(path):
    img, d = _base("Ecosystem")
    _dot(d, (80, 160), 30, GOLD); _tag(d, "Sun: energy", (125, 150), 20, GOLD)
    for text, xy, col in (("Producers", (30, 330), (90, 190, 90, 255)), ("Consumers", (225, 330), (230, 160, 70, 255)), ("Decomposers", (420, 330), (170, 130, 100, 255))):
        d.rounded_rectangle([xy[0], xy[1], xy[0] + 160, xy[1] + 70], radius=14, fill=col)
        _tag(d, text, (xy[0] + 80, xy[1] + 22), 19, (20, 20, 20, 255), "c")
    _arrow(d, (80, 195), (110, 325)); _arrow(d, (192, 365), (222, 365)); _arrow(d, (387, 365), (417, 365))
    _tag(d, "Living things and their surroundings,", (60, 450), 19, GREY); _tag(d, "linked by energy and nutrients", (60, 476), 19, GREY)
    return _finish_save(img, path)


def food_chain(path):
    img, d = _base("Food chain")
    steps = [("Sun", GOLD), ("Producer", (90, 190, 90, 255)), ("Primary consumer", (230, 200, 90, 255)),
             ("Secondary consumer", (230, 150, 70, 255)), ("Top predator", (210, 90, 70, 255))]
    y = 130
    for k, (text, col) in enumerate(steps):
        d.rounded_rectangle([140, y, 480, y + 52], radius=14, fill=col)
        _tag(d, text, (310, y + 12), 24, (20, 20, 20, 255), "c")
        if k < len(steps) - 1:
            _arrow(d, (310, y + 54), (310, y + 78))
        y += 80
    _tag(d, "Energy passes up the chain (arrows = who feeds whom)", (50, y + 6), 18, GREY)
    return _finish_save(img, path)


def _finish_save(img, path):
    out = _finish(img)
    out.save(path)
    return path


RENDER = {"dna": dna, "atom": atom, "cell": cell, "water_cycle": water_cycle, "earthquake": earthquake, "volcano": volcano,
          "solar": solar, "heart": heart, "brain": brain, "circulation": circulation, "ecosystem": ecosystem, "food_chain": food_chain}


def attach(scenes, wd):
    """Adds ex['panel_pngs'] + ex['science'] to scenes whose narration names a subject and that have no other teaching
    panel. Never raises."""
    made, used = 0, set()
    for i, sc in enumerate(scenes):
        ex = sc.get("explain") if isinstance(sc.get("explain"), dict) else None
        if ex is None or ex.get("panel_pngs") or ex.get("takeaways") or ex.get("board") or ex.get("chart"):
            continue
        name, word = pick(sc.get("narration", ""), used)
        if not name:
            continue
        try:
            out = RENDER[name](Path(wd) / f"panel_{i:02d}_sci_{name}.png")
            ex["panel_pngs"] = [str(out)]
            ex["science"] = {"subject": name, "cue": word}
            used.add(name)
            made += 1
        except Exception as exc:
            print(f"science diagram skipped in scene {i + 1} ({type(exc).__name__})")
    print(f"science diagrams: {made}")
    return made
