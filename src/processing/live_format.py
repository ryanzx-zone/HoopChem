"""
Some NBA.com game pages carry the live-feed version of play-by-play, which names events
differently ("3pt" instead of "Made Shot") and logs each substitution as two events.
This converts it to the standard format so the rest of the pipeline sees only one.
"""

from collections import defaultdict

_SIMPLE = {"rebound": "Rebound", "turnover": "Turnover", "timeout": "Timeout", "violation": "Violation",
           "jumpball": "Jump Ball", "ejection": "Ejection", "heave": "Heave", "period": "period"}
_FOULS = (("3-second", "Defense 3 Second"), ("3 second", "Defense 3 Second"), ("technical", "Technical"),
          ("flagrant", "Flagrant"), ("clear", "Clear Path"), ("transition", "Transition Take"),
          ("take", "Personal Take"), ("loose", "Loose Ball"), ("shooting", "Shooting"), ("offensive", "Offensive"))


def _foul_type(text):
    return next((name for key, name in _FOULS if key in text), "Personal")


def standardise(actions):
    if not any(a["actionType"] == "substitution" for a in actions):
        return actions

    out = []
    waiting = defaultdict(lambda: {"out": [], "in": []})
    for a in actions:
        kind, sub = a["actionType"], a["subType"] or ""
        detail = f"{sub} {a.get('descriptor') or ''}".lower()
        b = {**a, "teamId": a["teamId"] or 0, "personId": a.get("personId") or 0, "description": a["description"] or ""}
        if kind == "game":
            continue
        if kind == "substitution":
            pair = waiting[(a["period"], a["clock"], a["teamId"])]
            pair[sub].append(b)
            if pair["out"] and pair["in"]:
                leaving, entering = pair["out"].pop(0), pair["in"].pop(0)
                out.append({**leaving, "actionType": "Substitution", "subType": "",
                            "incomingPersonId": entering["personId"]})
            continue
        if kind in ("2pt", "3pt"):
            made = a.get("shotResult") == "Made"
            b.update(actionType="Made Shot" if made else "Missed Shot", shotValue=int(kind[0]))
        elif kind == "freethrow":
            special = next((s for s in ("Technical", "Flagrant", "Clear Path") if s.lower()[:5] in detail), "")
            b.update(actionType="Free Throw", subType=f"Free Throw {special} {sub}".replace("  ", " "))
            if a.get("shotResult") == "Missed" and "MISS" not in b["description"]:
                b["description"] = "MISS " + b["description"]
        elif kind == "foul":
            b.update(actionType="Foul", subType=_foul_type(detail))
        else:
            b["actionType"] = _SIMPLE.get(kind, "" if kind in ("steal", "block") else kind)
        out.append(b)
    return out
