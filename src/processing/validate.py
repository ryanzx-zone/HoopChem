"""Check a processed game against the official box score."""

from collections import defaultdict

from src.processing.events import box_seconds

# Substitution times are logged to the nearest event, so allow a little drift
SECONDS_TOLERANCE = 5


def player_totals(stints):
    totals = defaultdict(lambda: {"seconds": 0.0, "plus_minus": 0})
    for s in stints:
        diff = s.home_points - s.away_points
        for p in s.home:
            totals[p]["seconds"] += s.seconds
            totals[p]["plus_minus"] += diff
        for p in s.away:
            totals[p]["seconds"] += s.seconds
            totals[p]["plus_minus"] -= diff
    return totals


def check_game(doc, stints):
    """Return a report. 'score_ok' and 'lineups_ok' are hard checks; the rest measures accuracy."""
    home, away = doc["game"]["homeTeam"], doc["game"]["awayTeam"]
    score = (sum(s.home_points for s in stints), sum(s.away_points for s in stints))
    totals = player_totals(stints)
    players = minutes_ok = pm_ok = 0
    worst = 0.0
    for team in (home, away):
        for p in team["players"]:
            official = box_seconds(p["statistics"]["minutes"])
            ours = totals.get(p["personId"], {"seconds": 0.0, "plus_minus": 0})
            if not official and not ours["seconds"]:
                continue
            players += 1
            gap = abs(official - ours["seconds"])
            worst = max(worst, gap)
            minutes_ok += gap <= SECONDS_TOLERANCE
            pm_ok += int(p["statistics"]["plusMinusPoints"]) == ours["plus_minus"]
    # A team's plus/minus must add up to five times the margin. Now and then the NBA's doesn't.
    margin = int(home["score"]) - int(away["score"])
    official = [sum(int(p["statistics"]["plusMinusPoints"]) for p in t["players"]) for t in (home, away)]
    return {
        "official_plus_minus_ok": official == [5 * margin, -5 * margin],
        "score_ok": score == (int(home["score"]), int(away["score"])),
        "lineups_ok": all(len(s.home) == 5 and len(s.away) == 5 for s in stints),
        "players": players,
        "minutes_ok": minutes_ok,
        "plus_minus_ok": pm_ok,
        "worst_seconds": round(worst, 1),
    }
