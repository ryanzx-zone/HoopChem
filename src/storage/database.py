"""Database tables and loading. Works with SQLite (default) or PostgreSQL via DATABASE_URL."""

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer, MetaData, String, Table,
    create_engine, delete, func, insert, select, update,
)

from src.config import DATABASE_URL, SEASON
from src.ingestion.sources import SEASON_TYPES
from src.processing.events import box_seconds

meta = MetaData()

teams = Table(
    "teams", meta,
    Column("team_id", Integer, primary_key=True, autoincrement=False),
    Column("tricode", String(3), nullable=False),
    Column("city", String(50)),
    Column("name", String(50)),
)

# team_id is the player's team today. Use player_games for who he played for on a given date.
players = Table(
    "players", meta,
    Column("player_id", Integer, primary_key=True, autoincrement=False),
    Column("first_name", String(60)),
    Column("last_name", String(60)),
    Column("team_id", Integer),
    Column("position", String(10)),
    Column("jersey", String(10)),
    Column("height", String(10)),
    Column("weight", Integer),
    Column("on_roster", Boolean, nullable=False, default=False),
)

games = Table(
    "games", meta,
    Column("game_id", String(10), primary_key=True),
    Column("season", String(7), nullable=False),
    Column("season_type", String(10), nullable=False),  # regular, cup final, play-in or playoffs
    Column("game_date", Date, nullable=False),
    Column("home_team_id", Integer, ForeignKey("teams.team_id"), nullable=False),
    Column("away_team_id", Integer, ForeignKey("teams.team_id"), nullable=False),
    Column("home_score", Integer, nullable=False),
    Column("away_score", Integer, nullable=False),
    Column("periods", Integer, nullable=False),
    Column("players_checked", Integer, nullable=False),
    Column("minutes_matched", Integer, nullable=False),
    Column("plus_minus_matched", Integer, nullable=False),
    Column("official_plus_minus_ok", Boolean, nullable=False),  # False when the NBA's own numbers don't add up
    Column("loaded_at", DateTime, nullable=False),
)

STATS = {
    "points": "points", "assists": "assists", "steals": "steals", "blocks": "blocks", "turnovers": "turnovers",
    "fouls": "foulsPersonal", "offensive_rebounds": "reboundsOffensive", "defensive_rebounds": "reboundsDefensive",
    "rebounds": "reboundsTotal", "fgm": "fieldGoalsMade", "fga": "fieldGoalsAttempted", "tpm": "threePointersMade",
    "tpa": "threePointersAttempted", "ftm": "freeThrowsMade", "fta": "freeThrowsAttempted",
    "plus_minus": "plusMinusPoints",
}

player_games = Table(
    "player_games", meta,
    Column("game_id", String(10), ForeignKey("games.game_id"), primary_key=True),
    Column("player_id", Integer, ForeignKey("players.player_id"), primary_key=True),
    Column("team_id", Integer, ForeignKey("teams.team_id"), nullable=False),
    Column("status", String(10), nullable=False),  # played, dnp or inactive
    Column("started", Boolean, nullable=False),
    Column("seconds", Integer, nullable=False),
    *[Column(name, Integer, nullable=False) for name in STATS],
)

lineups = Table(
    "lineups", meta,
    Column("lineup_id", String(60), primary_key=True),  # sorted player IDs joined with "-"
    Column("team_id", Integer, ForeignKey("teams.team_id"), nullable=False),
)

lineup_players = Table(
    "lineup_players", meta,
    Column("lineup_id", String(60), ForeignKey("lineups.lineup_id"), primary_key=True),
    Column("player_id", Integer, ForeignKey("players.player_id"), primary_key=True),
)

stints = Table(
    "stints", meta,
    Column("stint_id", Integer, primary_key=True),
    Column("game_id", String(10), ForeignKey("games.game_id"), nullable=False),
    Column("period", Integer, nullable=False),
    Column("start_seconds", Float, nullable=False),
    Column("end_seconds", Float, nullable=False),
    Column("home_lineup_id", String(60), ForeignKey("lineups.lineup_id"), nullable=False),
    Column("away_lineup_id", String(60), ForeignKey("lineups.lineup_id"), nullable=False),
    Column("home_points", Integer, nullable=False),
    Column("away_points", Integer, nullable=False),
    Column("home_possessions", Integer, nullable=False),
    Column("away_possessions", Integer, nullable=False),
    Index("ix_stints_game", "game_id"),
    Index("ix_stints_home", "home_lineup_id"),
    Index("ix_stints_away", "away_lineup_id"),
)

# Results tables, rebuilt from the stints on every update
player_ratings = Table(
    "player_ratings", meta,
    Column("player_id", Integer, primary_key=True, autoincrement=False),
    Column("possessions", Integer), Column("offense", Float), Column("defense", Float), Column("net", Float),
)


def _chemistry_columns():
    return [
        Column("minutes", Float), Column("possessions", Integer),
        Column("net_rating", Float), Column("expected_net", Float),
        Column("raw_synergy", Float), Column("standard_error", Float), Column("synergy", Float),
    ]


lineup_synergy = Table(
    "lineup_synergy", meta,
    Column("lineup_id", String(60), primary_key=True), Column("team_id", Integer), *_chemistry_columns(),
)
pair_synergy = Table(
    "pair_synergy", meta,
    Column("team_id", Integer, primary_key=True, autoincrement=False),
    Column("player1_id", Integer, primary_key=True, autoincrement=False),
    Column("player2_id", Integer, primary_key=True, autoincrement=False), *_chemistry_columns(),
)


def connect(url=DATABASE_URL):
    engine = create_engine(url)
    meta.create_all(engine)
    return engine


def intact_lineups(conn):
    """
    IDs of lineups whose five players are all still on that team's current roster.

    Trades, releases and retirements break a lineup up for good. Injured players stay on
    the roster, so their lineups still count. A lineup comes back if the player returns.
    """
    here = players.c.on_roster.is_(True) & (players.c.team_id == lineups.c.team_id)
    joined = lineups.join(lineup_players, lineup_players.c.lineup_id == lineups.c.lineup_id).join(
        players, players.c.player_id == lineup_players.c.player_id
    )
    query = select(lineups.c.lineup_id).select_from(joined).where(here).group_by(lineups.c.lineup_id)
    return set(conn.scalars(query.having(func.count() == 5)))


def lineup_id(lineup):
    return "-".join(str(p) for p in sorted(lineup))


def _add_missing(conn, table, key, rows):
    """Insert rows whose key isn't there yet."""
    rows = {r[key]: r for r in rows}
    have = set(conn.scalars(select(table.c[key]).where(table.c[key].in_(rows))))
    new = [r for k, r in rows.items() if k not in have]
    if new:
        conn.execute(insert(table), new)
    return new


def save_players(engine, rows):
    """Refresh rosters. Anyone no longer listed is marked as off the roster."""
    with engine.begin() as conn:
        conn.execute(update(players).values(on_roster=False, team_id=None))
        new = {r["player_id"] for r in _add_missing(conn, players, "player_id", rows)}
        for r in rows:
            if r["player_id"] not in new:
                values = {k: v for k, v in r.items() if k != "player_id"}
                conn.execute(update(players).where(players.c.player_id == r["player_id"]).values(**values))


def _player_rows(doc):
    for side in ("homeTeam", "awayTeam"):
        team = doc["game"][side]
        listed = set()
        for p in team["players"]:
            listed.add(p["personId"])
            s = p["statistics"]
            seconds = box_seconds(s["minutes"])
            yield p, {
                "game_id": doc["game"]["gameId"], "player_id": p["personId"], "team_id": team["teamId"],
                "status": "played" if s["minutes"] else "dnp", "started": bool(p["position"]), "seconds": seconds,
                **{ours: int(s[theirs]) for ours, theirs in STATS.items()},
            }
        for p in team.get("inactives") or []:
            if p["personId"] not in listed:
                yield p, {
                    "game_id": doc["game"]["gameId"], "player_id": p["personId"], "team_id": team["teamId"],
                    "status": "inactive", "started": False, "seconds": 0, **dict.fromkeys(STATS, 0),
                }


def save_game(engine, doc, game_date, found, report):
    """Replace everything stored for one game in a single transaction, so re-running is safe."""
    g = doc["game"]
    home, away = g["homeTeam"], g["awayTeam"]
    with engine.begin() as conn:
        for table in (stints, player_games, games):
            conn.execute(delete(table).where(table.c.game_id == g["gameId"]))
        _add_missing(conn, teams, "team_id", [
            {"team_id": t["teamId"], "tricode": t["teamTricode"], "city": t["teamCity"], "name": t["teamName"]}
            for t in (home, away)
        ])
        conn.execute(insert(games), {
            "game_id": g["gameId"], "season": SEASON,
            "season_type": SEASON_TYPES[g["gameId"][:3]], "game_date": game_date,
            "home_team_id": home["teamId"], "away_team_id": away["teamId"],
            "home_score": int(home["score"]), "away_score": int(away["score"]),
            "periods": max(a["period"] for a in doc["playByPlay"]["actions"]),
            "players_checked": report["players"], "minutes_matched": report["minutes_ok"],
            "plus_minus_matched": report["plus_minus_ok"],
            "official_plus_minus_ok": report["official_plus_minus_ok"],
            "loaded_at": datetime.now(timezone.utc).replace(tzinfo=None),
        })
        rows = list(_player_rows(doc))
        _add_missing(conn, players, "player_id", [
            {"player_id": p["personId"], "first_name": p["firstName"], "last_name": p["familyName"],
             "team_id": None, "position": None, "jersey": None, "height": None, "weight": None, "on_roster": False}
            for p, _ in rows
        ])
        conn.execute(insert(player_games), [r for _, r in rows])

        used = {}
        for s in found:
            used[lineup_id(s.home)] = (home["teamId"], s.home)
            used[lineup_id(s.away)] = (away["teamId"], s.away)
        new = _add_missing(conn, lineups, "lineup_id", [{"lineup_id": k, "team_id": t} for k, (t, _) in used.items()])
        members = [{"lineup_id": r["lineup_id"], "player_id": p} for r in new for p in used[r["lineup_id"]][1]]
        if members:
            conn.execute(insert(lineup_players), members)
        conn.execute(insert(stints), [{
            "game_id": g["gameId"], "period": s.period, "start_seconds": s.start, "end_seconds": s.end,
            "home_lineup_id": lineup_id(s.home), "away_lineup_id": lineup_id(s.away),
            "home_points": s.home_points, "away_points": s.away_points,
            "home_possessions": s.home_possessions, "away_possessions": s.away_possessions,
        } for s in found])


def save_results(engine, tables):
    with engine.begin() as conn:
        for table, rows in tables.items():
            conn.execute(delete(table))
            if rows:
                conn.execute(insert(table), rows)
