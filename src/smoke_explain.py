"""Tiny live check of the on-screen explainers with the real model (no video, a few model calls).

Run from the 'explainers-smoke' workflow. Prints what the model proposed and what survived the checks.
"""
from . import explain

SCENES = [
    {"title": "The tank", "narration": "On January 15, 1919, a steel tank in Boston burst open. A wave of molasses "
     "ran down the street at about 35 miles per hour and killed 21 people."},
    {"title": "The court case", "narration": "In 1920 the company was sued. By 1925 the court ruled that the company was "
     "responsible, because it had ignored warning signs and rushed the tank's construction."},
    {"title": "Who was hurt", "narration": "Of the 150 people hurt, 60% were adults and 40% were children, and the wave "
     "left them in the cold harbour."},
    {"title": "Growth", "narration": "The firm held 5 tanks in 1910, 9 tanks in 1915 and 14 tanks in 1919."},
    {"title": "Why it burst", "narration": "Why did the tank burst? The steel walls were far too thin for the pressure inside. "
     "A strong advantage of the design was low cost, but a serious drawback was that nobody tested it, a deadly danger."},
    {"title": "Inside", "narration": "Beneath the steel roof lay the molasses, below it the thin steel wall, and at the bottom "
     "the concrete base."},
    {"title": "The math", "narration": "The tank held 2 million gallons and each gallon weighs 12 pounds, so the molasses "
     "weighed 2 times 12 million, which is 24 million pounds."},
    {"title": "What we learned", "narration": "After 1919 builders had to test every tank and get engineers to sign "
     "off each design, so the same disaster could not happen again."},
    {"title": "A tall tower", "narration": "The wave was about 25 feet high, and the tank held over 2 million gallons."},
]


def main():
    scenes = [dict(s) for s in SCENES]
    n = explain.plan(scenes, "The 1919 Boston Molasses Flood")
    print(f"surviving explainer items: {n}")
    for i, s in enumerate(scenes, 1):
        print(i, s.get("explain"))
    from . import panels, edit
    import tempfile
    dropped = explain.limit_heavy(scenes)
    with tempfile.TemporaryDirectory() as tmp:
        made = panels.attach(scenes, tmp)
        edit.make_ass(scenes, [24.0] * len(scenes), f"{tmp}/smoke.ass")
        print(f"after scheduling: boards dropped {dropped}, panels rendered {made}, ass events "
              f"{sum(1 for l in open(f'{tmp}/smoke.ass', encoding='utf-8') if l.startswith('Dialogue'))}")
    kinds = ("pie", "line", "qa", "proscons", "risk", "cutaway", "board", "term", "takeaways", "casefile")
    for k in kinds:
        print(f"  {k}: {sum(1 for s in scenes if (s.get('explain') or {}).get(k))} scene(s)")
    if not n:
        raise SystemExit("no explainer survived (model unavailable or answers rejected) - see log above")


if __name__ == "__main__":
    main()
