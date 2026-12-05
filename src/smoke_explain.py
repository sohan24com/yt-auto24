"""Tiny live check of the on-screen explainers with the real model (no video, a few model calls).

Run from the 'explainers-smoke' workflow. Prints what the model proposed and what survived the checks.
"""
from . import explain

SCENES = [
    {"title": "The tank", "narration": "On January 15, 1919, a steel tank in Boston burst open. A wave of molasses "
     "ran down the street at about 35 miles per hour and killed 21 people."},
    {"title": "The court case", "narration": "In 1920 the company was sued. By 1925 the court ruled that the company was "
     "responsible, because it had ignored warning signs and rushed the tank's construction."},
    {"title": "A tall tower", "narration": "The wave was about 25 feet high, and the tank held over 2 million gallons."},
]


def main():
    scenes = [dict(s) for s in SCENES]
    n = explain.plan(scenes, "The 1919 Boston Molasses Flood")
    print(f"surviving explainer items: {n}")
    for i, s in enumerate(scenes, 1):
        print(i, s.get("explain"))
    if not n:
        raise SystemExit("no explainer survived (model unavailable or answers rejected) - see log above")


if __name__ == "__main__":
    main()
