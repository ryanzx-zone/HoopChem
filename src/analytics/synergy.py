"""
Measure chemistry: how a group performs compared with what its players' own ratings predict.

1. Rate every player with regularised adjusted plus/minus (RAPM), a ridge regression over
   all stints. It estimates each player's effect on scoring at both ends while accounting
   for the nine others on court.
2. `raw_synergy` is a group's actual net rating minus what those ratings, the opponents and
   home court predict. With small samples it is mostly luck.
3. `synergy` is the reliable part. Each group gets its own term in the regression, shrunk
   by an amount chosen on held-out games. If group terms don't improve predictions of games
   the model hasn't seen, chemistry can't be told apart from luck yet and synergy is 0.
"""

from collections import defaultdict
from itertools import combinations

import numpy as np
from sqlalchemy import select

from src.storage import database as db

PENALTIES = (500, 1000, 2000, 4000, 8000, 16000)
GROUP_PENALTIES = (1000, 2000, 5000, 10000, 20000, 50000)
MIN_GAIN = 1.0  # standard errors by which group terms must improve held-out predictions
FOLDS = 5
MIN_LINEUP_POSSESSIONS = 100  # offence + defence, about 24 minutes
MIN_PAIR_POSSESSIONS = 400


class StintData:
    """One row per team per stint: that team on offence against the other on defence."""

    def __init__(self, engine):
        s = db.stints
        with engine.connect() as conn:
            rows = conn.execute(select(s).order_by(s.c.game_id, s.c.stint_id)).mappings().all()
            self.team = dict(conn.execute(select(db.lineups.c.lineup_id, db.lineups.c.team_id)).all())
        self.off, self.de, self.game, self.minutes = [], [], [], defaultdict(float)
        points, poss, home = [], [], []
        for r in rows:
            for side in ("home", "away"):
                self.minutes[r[f"{side}_lineup_id"]] += (r["start_seconds"] - r["end_seconds"]) / 60
            for side, other, at_home in (("home", "away", 1), ("away", "home", 0)):
                self.off.append(r[f"{side}_lineup_id"])
                self.de.append(r[f"{other}_lineup_id"])
                self.game.append(r["game_id"])
                points.append(r[f"{side}_points"])
                poss.append(r[f"{side}_possessions"])
                home.append(at_home)
        self.points = np.array(points, float)
        self.poss = np.array(poss, float)
        self.home = np.array(home, float)
        self.members = {k: [int(p) for p in k.split("-")] for k in self.team}
        ids = sorted({p for m in self.members.values() for p in m})
        self.index = {p: i for i, p in enumerate(ids)}

    def matrix(self):
        """Columns: offence per player, defence per player, home court, intercept."""
        n = len(self.index)
        x = np.zeros((len(self.off), 2 * n + 2), dtype=np.float32)
        for row, (o, d) in enumerate(zip(self.off, self.de)):
            x[row, [self.index[p] for p in self.members[o]]] = 1
            x[row, [n + self.index[p] for p in self.members[d]]] = -1
        x[:, -2] = self.home
        x[:, -1] = 1
        return x


class Regression:
    """Ridge regression weighted by possessions, scored on games left out of the fit."""

    def __init__(self, x, y, w, games):
        self.x, self.y, self.w = x, y, w
        names, self.game = np.unique(games, return_inverse=True)
        self.n_games = len(names)
        self.fold = self.game % FOLDS
        self.xtx, self.xty = self._products(np.ones(len(y), bool))
        self.parts = [self._products(self.fold == k) for k in range(FOLDS)] if self.n_games >= FOLDS else []

    def _products(self, rows):
        weighted = self.x[rows] * self.w[rows, None]
        return weighted.T @ self.x[rows], weighted.T @ self.y[rows]

    def fit(self, ridge):
        return np.linalg.solve(self.xtx + np.diag(ridge), self.xty)

    def held_out_error(self, ridge):
        """Squared error per game, each predicted by a model that never saw it."""
        error = np.zeros(self.n_games)
        for k, (xtx, xty) in enumerate(self.parts):
            rows = self.fold == k
            beta = np.linalg.solve(self.xtx - xtx + np.diag(ridge), self.xty - xty)
            np.add.at(error, self.game[rows], self.w[rows] * (self.y[rows] - self.x[rows] @ beta) ** 2)
        return error


def _ridge(n_players, penalty, n_groups=0, group_penalty=0.0):
    # Home court and the league average (the last two) are not shrunk
    return np.r_[np.full(2 * n_players, float(penalty)), 0, 0, np.full(2 * n_groups, float(group_penalty))]


def _group_terms(data, players_model, penalty, groups_of, keys):
    """
    Add an offence and a defence term per group and return (shrunk synergy per key, gain).
    gain is the improvement on held-out games in standard errors.
    """
    none = dict.fromkeys(keys, 0.0)
    if not keys or not players_model.parts:
        return none, 0.0
    index = {k: i for i, k in enumerate(keys)}
    n = len(index)
    extra = np.zeros((len(data.off), 2 * n))
    for row, (o, d) in enumerate(zip(data.off, data.de)):
        extra[row, [index[k] for k in groups_of[o] if k in index]] = 1
        extra[row, [n + index[k] for k in groups_of[d] if k in index]] = -1
    used = data.poss > 0
    model = Regression(np.hstack([players_model.x, extra[used]]), players_model.y, players_model.w,
                       np.array(data.game)[used])

    before = players_model.held_out_error(_ridge(len(data.index), penalty))
    best, gain = None, 0.0
    for p in GROUP_PENALTIES:
        better = before - model.held_out_error(_ridge(len(data.index), penalty, n, p))
        if best is None or better.sum() > best[0]:
            best = (better.sum(), p)
            gain = float(better.mean() / (better.std() / np.sqrt(len(better)) or 1))
    if gain < MIN_GAIN:
        return none, gain
    beta = model.fit(_ridge(len(data.index), penalty, n, best[1]))[-2 * n:]
    return {k: float(beta[i] + beta[n + i]) for k, i in index.items()}, gain


def _describe(groups, noise, minimum):
    """groups: {key: [minutes, off poss, def poss, points for, against, expected for, against]}"""
    rows = {}
    for key, (minutes, po, pd, pf, pa, ef, ea) in groups.items():
        if po + pd < minimum or not po or not pd:
            continue
        actual, expected = 100 * (pf / po - pa / pd), 100 * (ef / po - ea / pd)
        rows[key] = {
            "minutes": round(float(minutes), 1), "possessions": int(po + pd),
            "net_rating": round(float(actual), 2), "expected_net": round(float(expected), 2),
            "raw_synergy": round(float(actual - expected), 2),
            "standard_error": round(float(100 * noise * np.sqrt(1 / po + 1 / pd)), 2),
        }
    return rows


def build(engine):
    """Recalculate all ratings and chemistry tables. Returns a short summary."""
    data = StintData(engine)
    if not data.off:
        return {}
    n = len(data.index)
    used = data.poss > 0
    x = data.matrix().astype(np.float64)
    model = Regression(x[used], 100 * data.points[used] / data.poss[used], data.poss[used], np.array(data.game)[used])
    penalty = min(PENALTIES, key=lambda p: model.held_out_error(_ridge(n, p)).sum()) if model.parts else PENALTIES[2]
    beta = model.fit(_ridge(n, penalty))
    predicted = (x @ beta) * data.poss / 100
    noise = float(np.sqrt(np.sum((data.points - predicted)[used] ** 2 / data.poss[used]) / used.sum()))

    seen = np.zeros(n)
    by_lineup = defaultdict(lambda: np.zeros(7))
    for o, d, pts, pred, poss in zip(data.off, data.de, data.points, predicted, data.poss):
        by_lineup[o] += (0, poss, 0, pts, 0, pred, 0)
        by_lineup[d] += (0, 0, poss, 0, pts, 0, pred)
    pairs_of = {k: [(data.team[k], a, b) for a, b in combinations(sorted(m), 2)] for k, m in data.members.items()}
    by_pair = defaultdict(lambda: np.zeros(7))
    for key, totals in by_lineup.items():
        totals[0] = data.minutes[key]
        for p in data.members[key]:
            seen[data.index[p]] += totals[1] + totals[2]
        for pair in pairs_of[key]:
            by_pair[pair] += totals

    lineup_rows = _describe(by_lineup, noise, MIN_LINEUP_POSSESSIONS)
    pair_rows = _describe(by_pair, noise, MIN_PAIR_POSSESSIONS)
    lineup_synergy, lineup_gain = _group_terms(data, model, penalty, {k: [k] for k in data.members}, list(lineup_rows))
    pair_synergy, pair_gain = _group_terms(data, model, penalty, pairs_of, list(pair_rows))
    for rows, values in ((lineup_rows, lineup_synergy), (pair_rows, pair_synergy)):
        for key, row in rows.items():
            row["synergy"] = round(values[key], 2)

    # Centre ratings so 0 is an average player, weighted by playing time
    off, de = beta[:n], beta[n : 2 * n]
    off, de = off - np.average(off, weights=seen), de - np.average(de, weights=seen)
    db.save_results(engine, {
        db.player_ratings: [
            {"player_id": p, "possessions": int(seen[i]), "offense": round(float(off[i]), 2),
             "defense": round(float(de[i]), 2), "net": round(float(off[i] + de[i]), 2)}
            for p, i in data.index.items()
        ],
        db.lineup_synergy: [{"lineup_id": k, "team_id": data.team[k], **r} for k, r in lineup_rows.items()],
        db.pair_synergy: [
            {"team_id": t, "player1_id": a, "player2_id": b, **r} for (t, a, b), r in pair_rows.items()
        ],
    })
    return {
        "players": n, "lineups": len(lineup_rows), "pairs": len(pair_rows), "penalty": penalty,
        "home_court": round(float(beta[2 * n]), 2), "lineup_gain": round(lineup_gain, 2),
        "pair_gain": round(pair_gain, 2),
    }
