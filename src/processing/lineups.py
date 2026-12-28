"""
Work out which five players each team has on court at every moment.

Play-by-play makes this harder than it sounds:

* Lineup changes made during quarter breaks are not logged, so the five players who
  start each period have to be inferred from who acts before being subbed in.
* Substitutions give the ID of the player leaving, but only the surname of the player
  entering, so teammates who share a surname are ambiguous.

When the events leave more than one possible answer, the official box-score minutes
decide: we keep the combination whose playing time matches the box score best.
"""

from dataclasses import dataclass
from itertools import combinations, product

from src.processing.events import box_seconds, clock_seconds, norm, period_seconds, proves_on_court, sub_names

MAX_OPTIONS = 400


class LineupError(ValueError):
    pass


@dataclass
class PeriodOption:
    """One possible reading of a period: who started and who came in on each substitution."""

    starters: frozenset
    subs: list  # [(event index, player out, player in)]
    conflicts: int
    seconds: dict


def _candidates(name, roster):
    """Roster players a surname in a substitution could refer to."""
    target = norm(name)
    exact = [p["personId"] for p in roster if norm(p["familyName"]) == target]
    if exact:
        return exact
    # Shared surnames are sometimes written with an initial or first name: "Ja. Williams"
    out = []
    for p in roster:
        family = norm(p["familyName"])
        prefix = target[: -len(family)].strip() if family and target.endswith(family) else None
        if prefix is not None and norm(p["firstName"]).startswith(prefix):
            out.append(p["personId"])
    if out:
        return out
    # Some players go by their first name in play-by-play: Yang Hansen is listed as "Hansen"
    first = [p["personId"] for p in roster if norm(p["firstName"]) == target]
    return first or [p["personId"] for p in roster if norm(p["familyName"]).split(" ")[0] == target.split(" ")[0]]


def _period_options(events, team_id, roster, length):
    """All readings of one period with the fewest contradictions. events: [(index, action)]"""
    played = {p["personId"] for p in roster if box_seconds(p["statistics"]["minutes"]) > 0}
    known = {p["personId"] for p in roster}

    timeline = []  # ("act", idx, clock, player) or ("sub", idx, clock, out, [possible in])
    for idx, a in events:
        if a["teamId"] != team_id:
            continue
        clock = clock_seconds(a["clock"])
        if a["actionType"] == "Substitution":
            if a.get("incomingPersonId"):
                options = [a["incomingPersonId"]]
            else:
                name_in, _ = sub_names(a["description"])
                options = [c for c in _candidates(name_in, roster) if c != a["personId"]]
                # Someone can come on for a dead ball and officially play 0:00, so only use
                # playing time to choose between namesakes
                options = [c for c in options if c in played] or options
            if not options:
                raise LineupError(f"cannot match {a['description']!r} to the roster")
            timeline.append(("sub", idx, clock, a["personId"], options))
        elif a["personId"] in known and proves_on_court(a):
            timeline.append(("act", idx, clock, a["personId"]))

    # Events at the same clock time are not always logged in order, so ignore what a player
    # does at the moment he is substituted
    switching = {(item[2], p) for item in timeline if item[0] == "sub" for p in (item[3], *item[4])}
    timeline = [item for item in timeline if item[0] == "sub" or (item[2], item[3]) not in switching]

    # Walk forward, branching only where a surname is ambiguous
    branches = [(set(), set(), set(), [], 0)]  # starters, on court, off court, subs, conflicts
    for item in timeline:
        step = []
        for starters, on, off, subs, bad in branches:
            player = item[3]
            starters, on, off = set(starters), set(on), set(off)
            if player not in on:
                if player in off:
                    bad += 1  # acted (or left) while we thought he was on the bench
                    off.discard(player)
                else:
                    starters.add(player)
                on.add(player)
            if item[0] == "act":
                step.append((starters, on, off, subs, bad))
                continue
            for incoming in item[4]:
                on2, off2 = set(on), set(off)
                on2.discard(player)
                off2.add(player)
                penalty = 1 if incoming in on2 else 0
                on2.add(incoming)
                off2.discard(incoming)
                step.append((starters, on2, off2, subs + [(item[1], player, incoming)], bad + penalty))
        best = min(b[4] for b in step)
        branches = sorted((b for b in step if b[4] <= best + 1), key=lambda b: b[4])[:MAX_OPTIONS]

    clocks = {item[1]: item[2] for item in timeline}
    options = []
    for starters, _, _, subs, bad in branches:
        if len(starters) > 5:
            continue
        # Anyone who played the whole period without appearing in an event is still missing
        came_in = {s[2] for s in subs}
        silent = [p for p in played if p not in starters and p not in came_in]
        for extra in combinations(silent, 5 - len(starters)):
            five = frozenset(starters | set(extra))
            options.append(PeriodOption(five, subs, bad, _seconds(five, subs, clocks, length)))
    if not options:
        raise LineupError("no valid five-player lineup for this period")
    best = min(o.conflicts for o in options)
    return [o for o in options if o.conflicts == best][:MAX_OPTIONS]


def _seconds(starters, subs, clocks, length):
    since = {p: length for p in starters}
    total = dict.fromkeys(starters, 0.0)
    for idx, out, incoming in subs:
        now = clocks[idx]
        if out in since:
            total[out] = total.get(out, 0) + since.pop(out) - now
        since.setdefault(incoming, now)
    for p, start in since.items():
        total[p] = total.get(p, 0) + start
    return total


def _error(options, official):
    """Total gap in seconds between our playing time and the box score."""
    total = dict.fromkeys(official, 0.0)
    for option in options:
        for p, secs in option.seconds.items():
            total[p] = total.get(p, 0) + secs
    return sum(abs(total[p] - official.get(p, 0)) for p in total)


def solve_team(actions, team_id, roster):
    """Return {period: PeriodOption} for one team, matched against box-score minutes."""
    official = {p["personId"]: box_seconds(p["statistics"]["minutes"]) for p in roster}
    periods = sorted({a["period"] for a in actions})
    choices = []
    for period in periods:
        events = [(i, a) for i, a in enumerate(actions) if a["period"] == period]
        choices.append(_period_options(events, team_id, roster, period_seconds(period)))

    size = 1
    for c in choices:
        size *= len(c)
    if size <= 5000:
        best = min(product(*choices), key=lambda combo: _error(combo, official))
    else:
        best = _descend(choices, official)
    return dict(zip(periods, best))


def _descend(choices, official):
    """Improve one or two periods at a time when there are too many combinations to try them all."""
    current = [c[0] for c in choices]
    score = _error(current, official)
    improved = True
    while improved:
        improved = False
        for i, j in combinations(range(len(choices)), 2):
            for a, b in product(choices[i][:150], choices[j][:150]):
                trial = list(current)
                trial[i], trial[j] = a, b
                e = _error(trial, official)
                if e < score:
                    current, score, improved = trial, e, True
    return tuple(current)
