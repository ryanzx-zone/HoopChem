"""
Split a game into stints: stretches where the same ten players are on court.

A stint ends when either team changes its lineup or the period ends. Every point and
possession belongs to exactly one stint, so adding the stints up gives the final score.
"""

from dataclasses import dataclass

from src.processing.events import clock_seconds, event_team, is_technical, period_seconds, points
from src.processing.lineups import solve_team
from src.processing.live_format import standardise
from src.processing.possessions import possession_ends


@dataclass
class Stint:
    period: int
    start: float  # seconds left in the period
    end: float
    home: frozenset
    away: frozenset
    home_points: int = 0
    away_points: int = 0
    home_possessions: int = 0
    away_possessions: int = 0

    @property
    def seconds(self):
        return self.start - self.end

    @property
    def is_empty(self):
        return self.seconds == 0 and not (
            self.home_points or self.away_points or self.home_possessions or self.away_possessions
        )


def detect_stints(doc):
    """doc is one raw game: {"game": box score, "playByPlay": {"actions": [...]}}"""
    actions = standardise(doc["playByPlay"]["actions"])
    home, away = doc["game"]["homeTeam"], doc["game"]["awayTeam"]
    ids = (home["teamId"], away["teamId"])
    solved = {t["teamId"]: solve_team(actions, t["teamId"], t["players"]) for t in (home, away)}
    subs = {
        t: {idx: (out, incoming) for option in periods.values() for idx, out, incoming in option.subs}
        for t, periods in solved.items()
    }
    ends = possession_ends(actions, ids)
    credit = _free_throw_credit(actions)

    stints = []
    court, current = {}, None
    # Which stint each event happened in, so free throws can be credited to the foul's lineup
    where = {}

    for i, a in enumerate(actions):
        clock = clock_seconds(a["clock"])
        if current is None or a["period"] != current.period:
            court = {t: set(solved[t][a["period"]].starters) for t in ids}
            current = Stint(a["period"], period_seconds(a["period"]), 0, frozenset(court[ids[0]]), frozenset(court[ids[1]]))
            stints.append(current)

        for t in ids:
            if i in subs[t]:
                out, incoming = subs[t][i]
                court[t].discard(out)
                court[t].add(incoming)
                current.end = clock
                current = Stint(a["period"], clock, 0, frozenset(court[ids[0]]), frozenset(court[ids[1]]))
                stints.append(current)

        where[i] = current
        scored = points(a)
        if scored:
            stint = where.get(credit.get(i, i), current)
            if event_team(a, ids) == ids[0]:
                stint.home_points += scored
            else:
                stint.away_points += scored
        if i in ends:
            stint = where.get(credit.get(i, i), current)
            if ends[i] == ids[0]:
                stint.home_possessions += 1
            else:
                stint.away_possessions += 1

    return [s for s in stints if not s.is_empty]


def _free_throw_credit(actions):
    """
    Map each free throw to the foul that caused it.

    Teams often substitute between free throws. The players who were on court when the
    foul happened get the credit, which is also how official plus/minus works.
    """
    credit = {}
    latest = {}  # last ordinary foul and last technical, kept apart so one can't claim the other's shots
    for i, a in enumerate(actions):
        if a["actionType"] == "Foul":
            latest[is_technical(a)] = i
        elif a["actionType"] == "Free Throw" and is_technical(a) in latest:
            foul = latest[is_technical(a)]
            if (actions[foul]["period"], actions[foul]["clock"]) == (a["period"], a["clock"]):
                credit[i] = foul
    return credit
