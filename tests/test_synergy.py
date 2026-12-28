"""Simulated seasons, where the true chemistry is known."""

import random
from datetime import date, datetime

import numpy as np
import pytest
from sqlalchemy import insert, select

from src.analytics import synergy
from src.storage import database as db


def simulate(bonus, games=60):
    """Four teams of eight. Team 0's starting five scores `bonus` extra points per 100 possessions."""
    rng, pick = np.random.default_rng(1), random.Random(1)
    engine = db.connect("sqlite://")
    rosters = {t: [100 * (t + 1) + i for i in range(8)] for t in range(4)}
    special = frozenset(rosters[0][:5])
    lineups, stints, played = {}, [], []
    for g in range(games):
        home, away = pick.sample(range(4), 2)
        played.append({"game_id": f"{g:010d}", "season": "test", "season_type": "regular", "game_date": date(2026, 11, 1),
                       "home_team_id": home, "away_team_id": away, "home_score": 0, "away_score": 0, "periods": 4,
                       "players_checked": 0, "minutes_matched": 0, "plus_minus_matched": 0,
                       "official_plus_minus_ok": True, "loaded_at": datetime(2026, 11, 1)})
        for _ in range(20):
            five = {}
            for t in (home, away):
                five[t] = special if t == 0 and pick.random() < 0.4 else frozenset(pick.sample(rosters[t], 5))
                lineups[db.lineup_id(five[t])] = t
            row = {"game_id": f"{g:010d}", "period": 1, "start_seconds": 144, "end_seconds": 0,
                   "home_lineup_id": db.lineup_id(five[home]), "away_lineup_id": db.lineup_id(five[away]),
                   "home_possessions": 5, "away_possessions": 5}
            for side, t in (("home", home), ("away", away)):
                rate = 1.1 + (bonus / 100 if five[t] == special else 0)
                row[f"{side}_points"] = int(rng.binomial(10, rate / 2))
            stints.append(row)
    with engine.begin() as conn:
        conn.execute(insert(db.games), played)
        conn.execute(insert(db.lineups), [{"lineup_id": k, "team_id": t} for k, t in lineups.items()])
        conn.execute(insert(db.stints), stints)
    return engine, db.lineup_id(special)


def results(engine):
    summary = synergy.build(engine)
    table = db.lineup_synergy.c
    with engine.connect() as conn:
        return summary, dict(conn.execute(select(table.lineup_id, table.synergy)).all())


def test_finds_real_chemistry():
    engine, special = simulate(bonus=30)
    summary, found = results(engine)
    assert summary["lineup_gain"] > synergy.MIN_GAIN
    assert found[special] == max(found.values())
    assert 5 < found[special] < 40


def test_reports_nothing_when_there_is_only_luck():
    engine, special = simulate(bonus=0)
    _, found = results(engine)
    assert found[special] == pytest.approx(0, abs=5)
