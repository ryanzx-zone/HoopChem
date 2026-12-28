"""
Bring the HoopChem database up to date with the current NBA season.

    python update_games.py                 fetch new games and refresh rosters
    python update_games.py --rebuild       reprocess every saved game without downloading
    python update_games.py --source web    skip nba_api and read www.nba.com directly
"""

import argparse
import gzip
import json
import logging
import sys
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select

from src.analytics import synergy
from src.config import RAW_DIR, SEASON, SEASON_START
from src.ingestion.sources import AccessRefused, ApiSource, FallbackSource, SourceError, WebSource
from src.processing.stint_detector import detect_stints
from src.processing.validate import check_game
from src.storage import database as db

log = logging.getLogger("hoopchem")

# The NBA corrects box scores for a few days after a game, so recent ones are downloaded again
RECHECK_DAYS = 3
MAX_FAILURES_IN_A_ROW = 3

# Left behind when a run ends with games missing, so the next run checks the whole season
FULL_CHECK = RAW_DIR / "incomplete"


def raw_path(game_id):
    return RAW_DIR / f"{game_id}.json.gz"


def save_raw(doc):
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path = raw_path(doc["game"]["gameId"])
    partial = path.with_suffix(".tmp")
    with gzip.open(partial, "wt", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    partial.replace(path)


def load_raw(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def process(engine, doc):
    """Load one game if it passes the hard checks. Returns True when loaded."""
    game_id = doc["game"]["gameId"]
    try:
        found = detect_stints(doc)
    except (ValueError, KeyError, AttributeError) as exc:
        log.error("%s not loaded: %s", game_id, exc)
        return False
    report = check_game(doc, found)
    if not (report["score_ok"] and report["lineups_ok"]):
        log.error("%s not loaded: stints don't add up to the official score", game_id)
        return False
    if report["minutes_ok"] < report["players"] or report["plus_minus_ok"] < report["players"]:
        log.info("%s: minutes match for %d of %d players, plus/minus for %d%s", game_id,
                 report["minutes_ok"], report["players"], report["plus_minus_ok"],
                 "" if report["official_plus_minus_ok"] else " (the NBA's own plus/minus doesn't add up)")
    db.save_game(engine, doc, date.fromisoformat(doc["date"]), found, report)
    return True


def rebuild(engine):
    files = sorted(RAW_DIR.glob("*.json.gz"))
    return sum(process(engine, load_raw(f)) for f in files), len(files)


def download(engine, source):
    """Fetch finished games that are missing or recent enough to have been corrected."""
    today = datetime.now(timezone.utc).date()
    db.save_players(engine, source.players())
    log.info("Rosters refreshed from %s", source.name)

    with engine.connect() as conn:
        stored = dict(conn.execute(select(db.games.c.game_id, db.games.c.game_date)).all())
    # Usually only the last week is checked. A full check runs on Mondays, or while games are missing.
    latest = max(stored.values(), default=None)
    routine = latest and today - latest <= timedelta(days=10) and today.weekday() != 0 and not FULL_CHECK.exists()
    start = max(SEASON_START, latest - timedelta(days=7)) if routine else SEASON_START
    finished = source.finished_games(start, today)
    recent = today - timedelta(days=RECHECK_DAYS)
    wanted = [g for g in finished if g["game_id"] not in stored or g["date"] >= recent]
    log.info("%d games to download", len(wanted))

    loaded = failures = 0
    for n, g in enumerate(wanted, 1):
        try:
            doc = source.game(g["game_id"])
            failures = 0
        except AccessRefused:
            raise
        except SourceError as exc:
            failures += 1
            log.warning("%s will be retried next run: %s", g["game_id"], exc)
            if failures == MAX_FAILURES_IN_A_ROW:
                raise
            continue
        doc["date"] = g["date"].isoformat()
        score = (int(doc["game"]["homeTeam"]["score"]), int(doc["game"]["awayTeam"]["score"]))
        if score != (g["home_score"], g["away_score"]) or not doc["playByPlay"]["actions"]:
            log.error("%s skipped: box score and schedule disagree, will retry next run", g["game_id"])
            continue
        save_raw(doc)
        loaded += process(engine, doc)
        if n % 25 == 0:
            log.info("%d of %d done", n, len(wanted))
    return loaded, len(wanted)


def summary(engine):
    g = db.games.c
    with engine.connect() as conn:
        count, latest, checked, minutes, pm = conn.execute(select(
            func.count(), func.max(g.game_date), func.sum(g.players_checked),
            func.sum(g.minutes_matched), func.sum(g.plus_minus_matched),
        )).one()
    if count:
        log.info("%s: %d games up to %s", SEASON, count, latest)
        log.info("Player lines matching the official box score: minutes %.1f%%, plus/minus %.1f%%",
                 100 * minutes / checked, 100 * pm / checked)


def main():
    parser = argparse.ArgumentParser(description="Update the HoopChem database")
    parser.add_argument("--source", choices=("auto", "api", "web"), default="auto")
    parser.add_argument("--rebuild", action="store_true", help="reprocess saved games without downloading")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")

    engine = db.connect()
    failed = False
    if args.rebuild:
        loaded, wanted = rebuild(engine)
    else:
        options = {"api": [ApiSource()], "web": [WebSource()], "auto": [ApiSource(), WebSource()]}
        loaded = wanted = 0
        try:
            loaded, wanted = download(engine, FallbackSource(options[args.source]))
        except SourceError as exc:
            log.error("Download stopped: %s", exc)
            failed = True
        if failed or loaded < wanted:
            RAW_DIR.mkdir(parents=True, exist_ok=True)
            FULL_CHECK.touch()
        else:
            FULL_CHECK.unlink(missing_ok=True)
    log.info("Loaded %d of %d games", loaded, wanted)
    log.info("Chemistry model: %s", synergy.build(engine))
    summary(engine)
    return 1 if failed or loaded < wanted else 0


if __name__ == "__main__":
    sys.exit(main())
