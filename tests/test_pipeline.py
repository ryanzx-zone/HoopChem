from datetime import date

import pytest
from sqlalchemy import func, select

import update_games
from src.analytics import synergy
from src.ingestion.sources import AccessRefused, FallbackSource, SourceError, WebSource
from src.storage import database as db


@pytest.fixture
def engine():
    return db.connect("sqlite://")


def test_loading_twice_changes_nothing(engine, load_game):
    doc = load_game("0022600124")
    counts = []
    for _ in range(2):
        assert update_games.process(engine, doc)
        with engine.connect() as conn:
            counts.append([conn.scalar(select(func.count()).select_from(t)) for t in db.meta.sorted_tables])
    assert counts[0] == counts[1]


def test_bad_game_is_not_loaded(engine, load_game):
    doc = load_game("0022600124")
    doc["game"]["homeTeam"]["score"] += 1
    assert not update_games.process(engine, doc)
    with engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(db.games)) == 0


def test_players_who_leave_are_marked_off_roster(engine):
    row = {"player_id": 1, "first_name": "A", "last_name": "B", "team_id": 10, "position": "G",
           "jersey": "1", "height": "6-1", "weight": 190, "on_roster": True}
    db.save_players(engine, [row])
    db.save_players(engine, [{**row, "player_id": 2}])
    with engine.connect() as conn:
        rows = dict(conn.execute(select(db.players.c.player_id, db.players.c.on_roster)).all())
    assert rows == {1: False, 2: True}


class Fake:
    def __init__(self, name, fail=False):
        self.name, self.fail = name, fail

    def players(self):
        if self.fail:
            raise SourceError("timed out")
        return [self.name]


def test_falls_back_to_the_website():
    source = FallbackSource([Fake("api", fail=True), Fake("web")])
    assert source.players() == ["web"]
    assert source.name == "web"


def test_stops_when_everything_fails():
    with pytest.raises(SourceError):
        FallbackSource([Fake("api", fail=True), Fake("web", fail=True)]).players()


def test_refused_page_raises(monkeypatch):
    monkeypatch.setattr("src.ingestion.sources.REQUEST_DELAY", 0)
    web = WebSource()
    monkeypatch.setattr(web.session, "get", lambda *a, **k: type("R", (), {"status_code": 403, "text": ""})())
    with pytest.raises(AccessRefused):
        web.players()


def test_reads_schedule_from_page():
    card = {"gameId": "0022600124", "gameStatus": 3,
            "homeTeam": {"teamTricode": "PHX", "score": 100}, "awayTeam": {"teamTricode": "OKC", "score": 99}}
    upcoming = {**card, "gameId": "0022600999", "gameStatus": 1}
    preseason = {**card, "gameId": "0012600001"}
    web = WebSource()
    web._page = lambda path: {"gameCardFeed": {"modules": [{"cards": [{"cardData": c} for c in (card, upcoming, preseason)]}]}}
    games = web.finished_games(date(2026, 11, 5), date(2026, 11, 5))
    assert [g["game_id"] for g in games] == ["0022600124"]


def test_ratings_need_enough_playing_time(engine, load_game):
    update_games.process(engine, load_game("0022600124"))
    result = synergy.build(engine)
    assert result["players"] > 0
    assert result["lineups"] == 0  # one game is never enough


def test_one_bad_page_does_not_stop_the_update(engine, load_game, monkeypatch, tmp_path):
    monkeypatch.setattr(update_games, "RAW_DIR", tmp_path)
    good = load_game("0022600124")
    row = {"game_id": "0022600124", "date": date(2026, 11, 5),
           "home_score": good["game"]["homeTeam"]["score"], "away_score": good["game"]["awayTeam"]["score"]}

    class Source:
        name = "fake"

        def players(self):
            return []

        def finished_games(self, start, end):
            return [{**row, "game_id": "0022600001"}, row]

        def game(self, game_id):
            if game_id == "0022600001":
                raise SourceError("timed out")
            return good

    assert update_games.download(engine, Source()) == (1, 2)
    assert (tmp_path / "0022600124.json.gz").exists()


def test_lineups_broken_up_by_a_trade_are_dropped(engine):
    def player(n, team, on_roster=True):
        return {"player_id": n, "first_name": "P", "last_name": str(n), "team_id": team, "position": "G",
                "jersey": "1", "height": "6-1", "weight": 190, "on_roster": on_roster}

    with engine.begin() as conn:
        conn.execute(db.lineups.insert(), [{"lineup_id": "five", "team_id": 10}])
        conn.execute(db.lineup_players.insert(), [{"lineup_id": "five", "player_id": n} for n in range(1, 6)])

    def intact(roster):
        db.save_players(engine, roster)
        with engine.connect() as conn:
            return db.intact_lineups(conn)

    five = [player(n, 10) for n in range(1, 6)]
    assert intact(five) == {"five"}                        # injured players are still listed
    assert intact(five[:4] + [player(5, 20)]) == set()     # traded
    assert intact(five[:4]) == set()                       # released or retired
    assert intact(five) == {"five"}                        # back again
