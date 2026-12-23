# Tipline: daily NBA win probabilities

A static site that lists today's NBA games with the home/away win probability from Santos's RAPTOR + Elo
logistic model, next to the no-vig probability at DraftKings, FanDuel, BetMGM and Caesars, plus a
season-to-date player RAPTOR table.

## How it updates
NBA.com and cdn.nba.com refuse requests from GitHub's own servers (tested: HTTP 403 / timeouts), so the data job runs on a
**self-hosted runner** on your computer (Settings > Actions > Runners > New self-hosted runner). The computer must be on
and awake at the scheduled times; a missed run just means the site shows the last update.

`.github/workflows/update.yml` runs `python -m updater.main` three times a day (8:00 AM, 4:30 PM, 6:30 PM ET),
commits the new data and redeploys the site to GitHub Pages.

Each run:
1. Pulls the schedule, scores and new box scores from ESPN (cached in `data/cache/`).
2. Pulls season totals: Basketball-Reference per-100, totals (for possessions) and advanced; NBA.com hustle (charges, contests, defensive box outs), opponent shooting
   by zone while each player is on court (the only two NBA.com requests; if refused, the last copy or league averages are used).
3. Computes each player's offensive and defensive RAPTOR with the formulas in `updater/config.py`
   (`adj_fg_pct` = opponent makes by zone x 0.5 / league zone FG%, over opponent attempts; DWS scaled to an 82-game pace),
   re-centres each half to a minutes-weighted mean of 0, then shrinks toward last season's shrunk rating
   (k = 550 offense, 750 defense; a returning player's prior is moved for age and for changing teams;
   new players toward the 25th percentile).
4. Runs Elo (K 20, home advantage 60, no margin multiplier) from the end of 2025-26, regressed 25% to 1500.
5. Projects lineups: last game's starters minus players ESPN lists as Out (next-most-used player fills in); bench =
   non-starters with 5+ minutes in 3 of the last 5 games.
6. Builds the 7 model features (home - away) and the win probability: the average of a logistic regression and an
   XGBoost model (settings from Model_v3.ipynb, refit on all 2013-14..2025-26 games by `tools/train_model.py`); fetches h2h odds from The Odds API and removes the vig.
7. Writes `site/data/today.json`, `ratings.json`, `teams.json` (Elo) and `results.json` (last 14 days of picks vs results), and appends `data/predictions.csv` and `data/ratings_daily.csv`.

If a source fails, the last cached copy is used and a warning is written into `today.json`.

## Setup
- Repository secret `ODDS_API_KEY` (Settings > Secrets and variables > Actions).
- Settings > Pages > Source: GitHub Actions.
- Run it by hand from Actions > Daily update > Run workflow.

## Run locally
```
pip install -r requirements.txt
ODDS_API_KEY=... python -m updater.main            # or --date 2026-12-25
python -m http.server -d site 8000                  # open http://localhost:8000
```

## Files
- `seeds/elo_end_2025-26.json`: team Elo after the 2025-26 playoffs (from game_winner/tlogs.txt).
- `seeds/prior_ratings_2026.csv`: 2025-26 shrunk off/def RAPTOR by NBA player id (from raptor_shrunk.csv + match.csv).
- `updater/config.py`: model coefficients, RAPTOR formulas, shrinkage and lineup settings.
