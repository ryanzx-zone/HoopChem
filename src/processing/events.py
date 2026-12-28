"""Small helpers for reading play-by-play (V3) events."""

import re
import unicodedata

_CLOCK = re.compile(r"PT(\d+)M([\d.]+)S")
_SUB = re.compile(r"SUB:\s*(.+?)\s+FOR\s+(.+)$")
_FT = re.compile(r"(\d) of (\d)")

# These can be charged to someone on the bench, so they don't prove a player is on court
OFF_COURT_TYPES = {"Substitution", "Timeout", "Instant Replay", "Ejection", "period", "Violation"}


def period_seconds(period: int) -> int:
    return 720 if period <= 4 else 300


def clock_seconds(clock: str) -> float:
    """'PT11M42.00S' -> 702.0 seconds left in the period."""
    minutes, seconds = _CLOCK.match(clock).groups()
    return int(minutes) * 60 + float(seconds)


def box_seconds(minutes: str) -> int:
    """'36:03' -> 2163. Players who did not play have an empty string."""
    if not minutes:
        return 0
    if minutes.startswith("PT"):
        return round(clock_seconds(minutes))
    mins, secs = minutes.split(":")
    return int(mins) * 60 + int(secs)


def norm(name: str) -> str:
    """Lower-case, accent-free name for matching."""
    text = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z ]", "", text.lower()).strip()


def sub_names(description: str):
    """'SUB: Eason FOR Smith Jr.' -> ('Eason', 'Smith Jr.')"""
    match = _SUB.search(description or "")
    return match.groups() if match else (None, None)


def is_missed(action) -> bool:
    return "MISS" in (action["description"] or "")


def points(action) -> int:
    if action["actionType"] == "Made Shot":
        return int(action["shotValue"])
    if action["actionType"] == "Free Throw" and not is_missed(action):
        return 1
    return 0


def event_team(action, team_ids):
    """Team rebounds and shot-clock turnovers carry the team in personId instead of teamId."""
    if action["teamId"] in team_ids:
        return action["teamId"]
    return action["personId"] if action["personId"] in team_ids else None


def free_throw_position(action):
    """('Free Throw 1 of 2') -> (1, 2). Technicals have no position and return None."""
    if is_technical(action):
        return None
    match = _FT.search(action["subType"] or "")
    return tuple(map(int, match.groups())) if match else None


def is_technical(action) -> bool:
    """Technical fouls and their free throws. Defensive three seconds is a technical too."""
    sub = action["subType"] or ""
    return "echnical" in sub or sub == "Defense 3 Second"


def proves_on_court(action) -> bool:
    if action["actionType"] in OFF_COURT_TYPES or not action["personId"]:
        return False
    return not (action["actionType"] == "Foul" and is_technical(action))
