"""
Print this season's best and worst chemistry from the database.

    python report.py              whole league
    python report.py --team OKC   one team
    python report.py --past       include lineups broken up by trades or releases
"""

import argparse
import sys
from collections import defaultdict

from sqlalchemy import func, select

from src.storage import database as db


def main():
    parser = argparse.ArgumentParser(description="HoopChem report")
    parser.add_argument("--team", type=str.upper, help="three-letter team code")
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--past", action="store_true", help="include lineups that can no longer play together")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # names such as Dončić on Windows

    p, r, s, t = db.players.c, db.player_ratings.c, db.lineup_synergy.c, db.teams.c
    with db.connect().connect() as conn:
        latest, count = conn.execute(select(func.max(db.games.c.game_date), func.count()).select_from(db.games)).one()
        names, members = {}, defaultdict(list)
        for row in conn.execute(select(p.player_id, p.first_name, p.last_name)):
            names[row.player_id] = row.last_name or row.first_name
        for row in conn.execute(select(db.lineup_players)):
            members[row.lineup_id].append(names[row.player_id])
        ratings = select(p.first_name, p.last_name, t.tricode, r.net, r.offense, r.defense).select_from(
            db.player_ratings.join(db.players, r.player_id == p.player_id).join(db.teams, p.team_id == t.team_id)
        ).where(r.possessions >= 1500).order_by(r.net.desc())
        lineups = select(db.lineup_synergy, t.tricode).join(db.teams, s.team_id == t.team_id).order_by(s.synergy.desc())
        if args.team:
            ratings, lineups = ratings.where(t.tricode == args.team), lineups.where(t.tricode == args.team)
        ratings, lineups = conn.execute(ratings).all(), conn.execute(lineups).all()
        if not args.past:
            intact = db.intact_lineups(conn)
            lineups = [x for x in lineups if x.lineup_id in intact]

    print(f"{count} games up to {latest}")
    if any(x.synergy for x in lineups):
        positive = [x for x in lineups if x.synergy > 0][: args.top]
        negative = [x for x in reversed(lineups) if x.synergy < 0][: args.top]
        for title, rows in (("BEST LINEUP CHEMISTRY", positive), ("WORST LINEUP CHEMISTRY", negative)):
            print(f"\n{title} (points per 100 possessions beyond what the players predict)")
            for x in rows:
                print(f"  {x.tricode}  {x.synergy:+5.1f}  {x.minutes:5.0f} min  {', '.join(sorted(members[x.lineup_id]))}")
    else:
        print("\nLINEUP CHEMISTRY: nothing can be told apart from luck yet")

    print("\nPLAYER IMPACT (points per 100 possessions vs an average player)")
    for x in ratings[: args.top]:
        name = f"{x.first_name} {x.last_name}".strip()
        print(f"  {x.tricode}  {name:<26} {x.net:+5.1f}   offence {x.offense:+5.1f}   defence {x.defense:+5.1f}")


if __name__ == "__main__":
    main()
