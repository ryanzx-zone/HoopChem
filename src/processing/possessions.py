"""
Count possessions.

A possession ends when the offence scores and doesn't earn a free throw with it, makes
the last free throw of a trip, turns the ball over, or misses and the defence rebounds.
A possession still going when the period ends counts only if the team did something with it.
"""

from src.processing.events import event_team, free_throw_position, is_missed

_KEEPS_BALL = ("lagrant", "lear Path", "Take", "3 Second")


def _and_one(actions, i):
    """Made shot followed by the shooter's bonus free throw before the clock moves."""
    shot = actions[i]
    for a in actions[i + 1 :]:
        if a["period"] != shot["period"] or a["clock"] != shot["clock"]:
            return False
        if a["actionType"] == "Free Throw" and a["teamId"] == shot["teamId"] and free_throw_position(a) == (1, 1):
            return True
    return False


def possession_ends(actions, team_ids):
    """Return {event index: team whose possession ended there}."""
    ends = {}
    home, away = team_ids
    other = {home: away, away: home}
    last_miss = None     # team that missed the live shot
    open_team = None     # team with an unfinished possession
    retained = False     # current free throws come with the ball afterwards

    for i, a in enumerate(actions):
        kind, sub = a["actionType"], a["subType"] or ""
        team = event_team(a, team_ids)

        if kind == "period":
            if sub == "end" and open_team:
                ends[i] = open_team
            last_miss, open_team, retained = None, None, False
        elif kind == "Foul":
            if "echnical" not in sub:
                retained = any(k in sub for k in _KEEPS_BALL)
        elif kind == "Made Shot":
            last_miss, open_team = None, team
            if not _and_one(actions, i):
                ends[i], open_team = team, None
        elif kind in ("Missed Shot", "Heave"):
            last_miss = open_team = team
        elif kind == "Free Throw":
            position = free_throw_position(a)
            if position is None or "lagrant" in sub or "lear Path" in sub or retained:
                continue
            open_team = team
            if position[0] == position[1]:
                if is_missed(a):
                    last_miss = team
                else:
                    ends[i], open_team, last_miss = team, None, None
        elif kind == "Turnover" and team:
            ends[i], open_team, last_miss = team, None, None
        elif kind == "Rebound" and team and last_miss:
            if team == other[last_miss]:
                ends[i], open_team = last_miss, None
            last_miss = None
    return ends
