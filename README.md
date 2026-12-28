# HoopChem 🏀

**Which NBA lineups are better, or worse, than the sum of their players?**

HoopChem is a data pipeline for the current NBA season. Every day it collects the latest games, works out which ten players were on court for every second, and measures lineup chemistry: how a five-man group performs compared with what its players' individual ratings predict.

## Results so far

2026-27 season, 478 games up to 27 December 2026.

| Lineup | Minutes | Chemistry |
|---|---|---|
| CLE: Allen, Harden, Merrill, Mitchell, Mobley | 114 | +4.6 |
| WAS: Davis, Dybantsa, George, Sarr, Young | 263 | +4.5 |
| SAS: Castle, Fox, Harper, Vassell, Wembanyama | 161 | +4.5 |
| BOS: González, Hauser, Pritchard, Robinson, Tatum | 38 | -3.7 |
| DET: Collins, Cunningham, Reed, Robinson, Thompson | 72 | -3.3 |

Chemistry is in points per 100 possessions beyond what the players predict. Only lineups whose five players are all still on the team are shown. Trades, releases and retirements remove a lineup, injuries don't.

**How sure is this?** Not very, yet. Adding lineup chemistry improves predictions of unseen games by 1.2 standard errors, which is a hint and not proof. Two-man chemistry can't be told apart from luck at this point in the season, so the pipeline reports it as zero. Both should firm up as more games are played.

## Accuracy

Every game is checked against the official box score before it is saved. A game whose points don't add up to the final score is rejected.

| Check | Result |
|---|---|
| Final scores | 478 of 478 games |
| Player minutes, within 5 seconds | 10,522 of 10,526 |
| Player plus/minus, exact | 10,510 of 10,526 |
| Season averages for points, rebounds and assists | 506 of 506 players |

The remaining differences are in three games where the official numbers contradict themselves. In two, a team's plus/minus doesn't add up to five times the margin. In the third, four players' minutes don't match the logged substitutions.

Possession counts were compared with [pbpstats](https://www.pbpstats.com) on 308 games from 2023-24. The typical difference was one possession out of about 196.

## How it works

```
nba_api ──┐
          ├─► raw games ─► lineups and stints ─► checks ─► database ─► ratings and chemistry
nba.com ──┘   (.json.gz)                                   (SQLite or PostgreSQL)
```

1. **Collect.** `nba_api` is tried first. If it is blocked or down, the same data is read from the public game pages on nba.com. Requests are spaced out.
2. **Rebuild lineups.** Play-by-play doesn't say who starts each quarter, and names incoming substitutes by surname only. Lineups are inferred from who appears in each period, and official minutes settle anything ambiguous.
3. **Split into stints.** Points and possessions go to the ten players on court. Free throws go to the players on court when the foul happened.
4. **Rate players.** Regularised adjusted plus/minus (ridge regression) estimates each player's effect at both ends, accounting for teammates and opponents.
5. **Measure chemistry.** Each lineup with 100 or more possessions gets its own term in the regression. It is only reported if it improves predictions on held-out games.

## Run it

```bash
git clone https://github.com/ryanzx-zone/HoopChem.git
cd HoopChem
python -m venv .venv
.venv\Scripts\activate          # macOS or Linux: source .venv/bin/activate
pip install -r requirements.txt

python update_games.py          # first run downloads the whole season, later runs only new games
python report.py                # add --team OKC for one team, --past for broken-up lineups
python -m pytest                # tests
```

To update every day on Windows, run this once in PowerShell. It runs at 06:00 UTC (2pm in Singapore), or as soon as the computer is next on.

```powershell
powershell -ExecutionPolicy Bypass -File .\schedule_daily.ps1
```

Recent games are downloaded again for three days because the NBA corrects box scores. Anything that fails is retried on the next run.

To use PostgreSQL, install `psycopg2-binary` and set `DATABASE_URL`, for example `postgresql+psycopg2://user:password@localhost/hoopchem`.

## Database

| Table | One row per |
|---|---|
| `games` | game, with its accuracy checks |
| `players`, `teams` | player on the current rosters, team |
| `player_games` | player per game, including DNPs and inactives |
| `stints` | stretch with the same ten players on court |
| `lineups`, `lineup_players` | five-man group and its members |
| `player_ratings` | player's impact per 100 possessions |
| `lineup_synergy`, `pair_synergy` | group's chemistry, with its uncertainty |

## Next

- [ ] Dashboard
- [ ] Past seasons with PySpark
- [ ] Measure when chemistry becomes reliable over a full season

## License

MIT. See [LICENSE](LICENSE). Data belongs to the NBA; this is a personal, non-commercial project.
