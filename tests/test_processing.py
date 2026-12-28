"""Real 2026-27 games, checked against the official box score."""

import pytest

from src.processing.events import box_seconds, clock_seconds, points, sub_names
from src.processing.lineups import _candidates
from src.processing.stint_detector import detect_stints
from src.processing.validate import check_game

GAMES = [
    "0022600124",  # technical free throw in the middle of a three-shot trip
    "0022600146",  # Yang Hansen, listed by his first name in play-by-play
]


@pytest.mark.parametrize("game_id", GAMES)
def test_matches_official_box_score(load_game, game_id):
    doc = load_game(game_id)
    report = check_game(doc, detect_stints(doc))
    assert report["score_ok"] and report["lineups_ok"]
    assert report["minutes_ok"] == report["players"]
    assert report["plus_minus_ok"] == report["players"]


@pytest.mark.parametrize("game_id", GAMES)
def test_stints_cover_every_second(load_game, game_id):
    stints = detect_stints(load_game(game_id))
    for period in {s.period for s in stints}:
        assert sum(s.seconds for s in stints if s.period == period) == pytest.approx(720 if period <= 4 else 300)


@pytest.mark.parametrize("game_id", GAMES)
def test_teams_get_similar_possessions(load_game, game_id):
    stints = detect_stints(load_game(game_id))
    home = sum(s.home_possessions for s in stints)
    away = sum(s.away_possessions for s in stints)
    assert 85 <= home <= 125
    assert abs(home - away) <= 5


def test_checker_catches_a_wrong_lineup(load_game):
    doc = load_game(GAMES[0])
    stints = detect_stints(doc)
    long_one = max(stints, key=lambda s: s.seconds)
    bench = next(p["personId"] for p in doc["game"]["homeTeam"]["players"] if p["personId"] not in long_one.home)
    long_one.home = frozenset(list(long_one.home)[:4] + [bench])
    report = check_game(doc, stints)
    assert report["minutes_ok"] < report["players"]


def test_missed_free_throws_score_nothing():
    shot = {"actionType": "Free Throw", "shotValue": 0}
    assert points({**shot, "description": "MISS McCain Free Throw 1 of 3"}) == 0
    assert points({**shot, "description": "McCain Free Throw 2 of 3 (17 PTS)"}) == 1


def test_parsing():
    assert clock_seconds("PT11M42.50S") == 702.5
    assert box_seconds("36:03") == 2163
    assert box_seconds("") == 0
    assert sub_names("SUB: Eason FOR Smith Jr.") == ("Eason", "Smith Jr.")


def test_shared_surnames_stay_ambiguous_until_solved():
    roster = [
        {"personId": 1, "firstName": "Jalen", "familyName": "Williams"},
        {"personId": 2, "firstName": "Jaylin", "familyName": "Williams"},
    ]
    assert _candidates("Williams", roster) == [1, 2]
    assert _candidates("Jal. Williams", roster) == [1]
