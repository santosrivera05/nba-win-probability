# NBA win probabilities from player RAPTOR ratings

A website that predicts the winner of every NBA game, using a model built on player ratings, and puts each
prediction next to the DraftKings betting line.

**Live site:** https://nba-win-probability-9gap.onrender.com
(the original GitHub Pages copy: https://santosrivera05.github.io/nba-win-probability/)

Each day the site shows:

- **Games:** every game on the schedule, with the model's win probability for each team, DraftKings' probability
  (with the bookmaker's margin removed) and where the two disagree. Scores update live during games, and finished
  games show whether the model picked the winner. Earlier days show the model's results.
- **Season record:** how many winners the model and DraftKings have each picked this season, with log loss (a measure
  of how good the probabilities are, not just the picks).
- **Player ratings:** every player's offensive, defensive and total rating, with a 30-day trend.
- **Team Elo:** a results-only team strength rating for all 30 teams.

## The idea

Most game models rate teams. This one rates **players** and builds each team from the players who are actually
expected to play. When a star is injured or a team changes its lineup, the prediction changes with it, and the
ratings keep updating through the season.

The player rating is **RAPTOR**, a metric FiveThirtyEight published until 2023: how many points per 100 possessions a
player adds compared with an average player, split into offense and defense. FiveThirtyEight no longer publishes it,
so this project recreates it from public stats.

## How it works

```mermaid
flowchart LR
    A[Box scores and season stats<br/>ESPN, Basketball-Reference] --> C[Player RAPTOR<br/>offense + defense]
    B[Hustle and matchup stats<br/>NBA.com] --> C
    C --> D[Shrink toward last season<br/>by minutes played]
    E[Game results] --> F[Team Elo]
    G[Injury report and recent lineups] --> H[Projected starters and bench]
    D --> H
    H --> I[Point-margin model]
    F --> I
    I --> J[Win probability]
    K[DraftKings line] --> L[Site]
    J --> L
```

### 1. Player ratings

**Recreating RAPTOR.** Linear regressions were fitted in R on FiveThirtyEight's published RAPTOR for 2014 to 2022,
using stats that are still public today. Each half of the rating has its own formula (the coefficients are in
[`updater/config.py`](updater/config.py)):

- **Offense** uses two-point attempts, effective field goal %, turnovers, points and assists per 100 possessions, plus
  offensive box plus-minus and offensive win shares.
- **Defense** uses charges drawn, contested shots, defensive box outs, steals, defensive rating, defensive win shares
  and defensive box plus-minus, plus how well opponents shot when this player was the one guarding them (each make
  is scaled by the league's shooting percentage for that type of shot).

Each half is then re-centred so the average player, weighted by minutes, is 0.

**Shrinkage.** Early in the season a player's stats are noisy, so each rating is a blend of this season's number and
last season's final rating:

> weight on this season = minutes / (minutes + k)

k is 850 minutes for offense and 1,090 for defense, fitted on the 2017 to 2026 seasons. A player with 850 minutes
is half this season, half last season on offense. Last season's rating is first adjusted for the player's age and
for a team change. Rookies and other new players start from a below-average prior (the 25th percentile) and move
faster toward their own numbers.

### 2. Team Elo

A standard Elo rating from game results: K = 30, 60 points of home-court advantage and FiveThirtyEight's
margin-of-victory multiplier. Ratings carry over from last season, pulled 25% back toward 1500.

### 3. Lineups

Before each game the model projects who will play: the team's starters from its last game, minus anyone ESPN
lists as out (the next most-used player fills in). The bench is every other player who played 5+ minutes in at least
3 of the team's last 5 games.

### 4. The game model

For each game the model compares the two teams on 7 numbers (home minus away):

| Feature | What it measures |
| --- | --- |
| Starters mean rating | Average rating of the projected starters |
| Bench mean rating | Average rating of the projected bench |
| Starters and bench spread | How uneven each group is (standard deviation) |
| Elo difference | Team strength from results |
| Back-to-back (home, away) | Whether each team played the day before |

A ridge regression predicts the home team's **point margin** from these, and a logistic curve turns that margin into
a **win probability**. It was trained on every game from 2017-18 to 2025-26, using each player's rating as it stood on
the morning of each game, so the model never sees information from the future.

### 5. Comparing with DraftKings

DraftKings' moneyline is converted to a probability for each team, and the bookmaker's margin is removed so the two
add up to 100%. Once a game starts, the model's pick is frozen and the site shows DraftKings' closing line.

## How it has done

In 2026-27 through December 31 (506 games), the model picked **337 winners (66.6%)** with a log loss of 0.602.
DraftKings' closing line picked 340 (67.2%) with a log loss of 0.600. Each game is scored with the ratings as they
stood that morning and that game's actual starting lineup. The site's header always has the current numbers.

## How the site stays up to date

A small Python backend on Railway runs the whole pipeline on a schedule (US Eastern time):

- **5 AM:** rebuild every player rating, Elo and the season record from the night's box scores.
- **From 10 AM until tip-off:** reprice the day's games every 15 minutes, with the latest injuries and DraftKings
  lines, plus once more about 5 minutes before each game.
- **During games:** update scores every minute.

The frontend is a plain HTML/CSS/JavaScript page on Render that reads the backend's data. NBA.com refuses requests
from cloud servers, so its hustle and matchup stats are collected through a browser and uploaded to the backend
from time to time. The site says how many games those stats cover.

## Data sources

- **ESPN:** schedule, live scores, box scores, injury report and DraftKings lines
- **Basketball-Reference:** per-100-possession stats, advanced stats (box plus-minus, win shares) and season totals
- **NBA.com:** hustle stats (charges, contested shots, box outs) and defensive matchup data
- **FiveThirtyEight:** historical RAPTOR (2014 to 2022), used to fit the rating formulas

## Repository layout

| Path | What's there |
| --- | --- |
| [`updater/`](updater) | The pipeline: fetch data, compute ratings and Elo, project lineups, price games, write JSON |
| [`updater/config.py`](updater/config.py) | Every model setting: RAPTOR formulas, shrinkage, Elo, lineup rules |
| [`server/`](server) | The hosted backend (FastAPI): serves the data and runs the schedule |
| [`site/`](site) | The website (no framework) |
| [`seeds/`](seeds) | Starting points: last season's ratings and Elo, the trained model |
| [`tools/`](tools) | Model training and diagnostics |
| [`data/`](data) | Saved predictions, daily ratings and cached source data |

## Running it yourself

```
pip install -r requirements.txt
python -m updater.main                  # builds site/data/*.json for today (or --date 2026-12-25)
python -m http.server -d site 8000      # open http://localhost:8000
```

Hosting, the update schedule, NBA.com uploads and every file the updater writes are covered in
[docs/OPERATIONS.md](docs/OPERATIONS.md).

*This is a personal project and not betting advice. It isn't affiliated with the NBA, ESPN, DraftKings or
FiveThirtyEight.*
