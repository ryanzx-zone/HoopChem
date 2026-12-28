"""
Two ways to get the same official NBA data.

ApiSource  - stats.nba.com through the nba_api package (tried first)
WebSource  - the JSON embedded in the public game pages on www.nba.com (fallback)

Both return the same shapes, so nothing downstream cares which one was used:

    finished_games(start, end) -> [{"game_id", "date", "home", "away", ...}]
    game(game_id)              -> {"game": {...box score...}, "playByPlay": {"actions": [...]}}
    players()                  -> [{"player_id", "first_name", "last_name", "team_id", ...}]
"""

import json
import logging
import re
import time
from datetime import date, timedelta

import requests

from src.config import REQUEST_DELAY, SEASON

log = logging.getLogger(__name__)

FINAL = 3
# The first three digits of a game ID give its type. Preseason (001) and All-Star (003) are left out.
SEASON_TYPES = {"002": "regular", "004": "playoffs", "005": "play-in", "006": "cup final"}


class SourceError(RuntimeError):
    """The source could not be reached or returned something unusable."""


class AccessRefused(SourceError):
    """The site refused the request. Stop instead of retrying."""


class ApiSource:
    name = "nba_api"

    def __init__(self, timeout=30):
        self.timeout = timeout

    def _call(self, endpoint, **kwargs):
        time.sleep(REQUEST_DELAY)
        try:
            return endpoint(timeout=self.timeout, **kwargs).get_dict()
        except (requests.RequestException, ValueError, KeyError) as exc:
            raise SourceError(f"nba_api {endpoint.__name__}: {exc}") from exc

    def finished_games(self, start: date, end: date):
        from nba_api.stats.endpoints import scheduleleaguev2

        data = self._call(scheduleleaguev2.ScheduleLeagueV2, season=SEASON)
        games = []
        for day in data["leagueSchedule"]["gameDates"]:
            for g in day["games"]:
                played = date.fromisoformat(g["gameDateEst"][:10])
                if g["gameStatus"] == FINAL and start <= played <= end and g["gameId"][:3] in SEASON_TYPES:
                    games.append(_schedule_row(g, played))
        return games

    def game(self, game_id):
        from nba_api.stats.endpoints import boxscoretraditionalv3, playbyplayv3

        box = self._call(boxscoretraditionalv3.BoxScoreTraditionalV3, game_id=game_id)["boxScoreTraditional"]
        actions = self._call(playbyplayv3.PlayByPlayV3, game_id=game_id)["game"]["actions"]
        for side in ("homeTeam", "awayTeam"):
            box[side]["score"] = box[side]["statistics"]["points"]
        return {"game": box, "playByPlay": {"actions": actions}}

    def players(self):
        from nba_api.stats.endpoints import playerindex

        table = self._call(playerindex.PlayerIndex, season=SEASON)["resultSets"][0]
        return [_player_row(dict(zip(table["headers"], row))) for row in table["rowSet"]]


class WebSource:
    name = "www.nba.com"
    BASE = "https://www.nba.com"
    _DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)

    def __init__(self, timeout=30):
        self.timeout = timeout
        self.session = requests.Session()

    def _page(self, path):
        time.sleep(REQUEST_DELAY)
        try:
            resp = self.session.get(self.BASE + path, timeout=self.timeout)
        except requests.RequestException as exc:
            raise SourceError(f"{path}: {exc}") from exc
        if resp.status_code in (401, 403, 429):
            raise AccessRefused(f"{path}: HTTP {resp.status_code}")
        if resp.status_code != 200:
            raise SourceError(f"{path}: HTTP {resp.status_code}")
        return self.parse(resp.text)

    @classmethod
    def parse(cls, html):
        match = cls._DATA.search(html)
        if not match:
            raise SourceError("page has no embedded data; NBA.com may have changed its layout")
        return json.loads(match.group(1))["props"]["pageProps"]

    def finished_games(self, start: date, end: date):
        games, day = [], start
        while day <= end:
            feed = self._page(f"/games?date={day.isoformat()}").get("gameCardFeed") or {}
            for module in feed.get("modules", []):
                for card in module.get("cards", []):
                    g = card.get("cardData") or {}
                    if g.get("gameStatus") == FINAL and str(g.get("gameId"))[:3] in SEASON_TYPES:
                        games.append(_schedule_row(g, day))
            day += timedelta(days=1)
        return games

    def game(self, game_id):
        # Now and then the first address lands on another page, so check before using it
        for path in (f"/game/{game_id}/play-by-play?period=All", f"/game/{game_id}/play-by-play"):
            props = self._page(path)
            actions = (props.get("playByPlay") or {}).get("actions")
            if props.get("game") and actions:
                return {"game": props["game"], "playByPlay": {"actions": actions}}
        raise SourceError(f"{game_id}: page has no play-by-play")

    def players(self):
        return [_player_row(p) for p in self._page("/players")["players"]]


class FallbackSource:
    """Use the first source that works and stay on it."""

    def __init__(self, sources):
        self.sources = list(sources)

    @property
    def name(self):
        return self.sources[0].name

    def _try(self, method, *args):
        while True:
            source = self.sources[0]
            try:
                return getattr(source, method)(*args)
            except SourceError as exc:
                if len(self.sources) == 1:
                    raise
                log.warning("%s failed (%s). Switching to %s.", source.name, exc, self.sources[1].name)
                self.sources.pop(0)

    def finished_games(self, start, end):
        return self._try("finished_games", start, end)

    def game(self, game_id):
        return self._try("game", game_id)

    def players(self):
        return self._try("players")


def _schedule_row(g, played):
    return {
        "game_id": g["gameId"],
        "date": played,
        "home": g["homeTeam"]["teamTricode"],
        "away": g["awayTeam"]["teamTricode"],
        "home_score": int(g["homeTeam"]["score"]),
        "away_score": int(g["awayTeam"]["score"]),
    }


def _player_row(p):
    return {
        "player_id": int(p["PERSON_ID"]),
        "first_name": p["PLAYER_FIRST_NAME"] or "",
        "last_name": p["PLAYER_LAST_NAME"] or "",
        "team_id": int(p["TEAM_ID"] or 0) or None,
        "position": p.get("POSITION") or None,
        "jersey": p.get("JERSEY_NUMBER") or None,
        "height": p.get("HEIGHT") or None,
        "weight": int(p["WEIGHT"]) if str(p.get("WEIGHT") or "").isdigit() else None,
        "on_roster": bool(p.get("ROSTER_STATUS")),
    }
