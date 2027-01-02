# Operations guide

How the site is updated, hosted and run. For what the project is and how the model works, see the
[README](../README.md).

Two setups exist side by side: the **hosted** one (Railway backend + Render frontend, updates by itself) and the
original **GitHub Pages + Mac runner** one. Both run the same updater (`updater/`).

## How the Mac runner updates (GitHub Pages setup)
NBA.com and cdn.nba.com refuse requests from GitHub's own servers (tested: HTTP 403 / timeouts), so the data job runs on a
**self-hosted runner** on your computer (Settings > Actions > Runners > New self-hosted runner). The computer must be on
and awake at the scheduled times; a missed run just means the site shows the last update.

`.github/workflows/update.yml` runs `python -m updater.main` three times a day (8:00 AM, 4:30 PM, 6:30 PM ET),
commits the new data and redeploys the site to GitHub Pages.

Each run:
1. Pulls the schedule, scores and new box scores from ESPN (cached in `data/cache/`).
2. Pulls season totals: Basketball-Reference per-100, totals (for possessions) and advanced; NBA.com hustle totals and per-game matchup lines
   (charges, contests, defensive box outs; shots defended). NBA.com refuses the runner's scripted requests, so these are
   refreshed through a browser on the runner's computer into `~/nba-data/` (`nba_hustle_<season>.csv`,
   `nba_matchup_<season>.csv`); the newest of that copy and `data/cache/` is used, with a warning past 36 hours.
3. Computes each player's offensive and defensive RAPTOR with the formulas in `updater/config.py`
   (DWS/OWS scaled to an 82-game pace; `adj_fg_pct_matchup` = (2PM x 0.5 / league 2P% + 3PM x 0.5 / league 3P%) / FGA
   of shots defended, 20+ FGA defended, else league average), re-centres each half to a minutes-weighted mean of 0, then
   shrinks toward last season's rating (`seeds/prior_ratings_2027.csv`, the end-of-2025-26 ratings from the rolling
   training chain): w = minutes / (minutes + k), k = 850 offense, 1090 defense for returning players (prior moved for
   age and team changes), 390 / 250 for new players (prior = 25th percentile). Same settings the game model was trained with.
4. Runs Elo (K 30, home advantage 60, FiveThirtyEight margin-of-victory multiplier G) from the end of 2025-26, regressed 25% to 1500.
5. Projects lineups: last game's starters minus players ESPN lists as Out (next-most-used player fills in); bench =
   non-starters with 5+ minutes in 3 of the last 5 games.
6. Builds the 7 model features (home - away) and the win probability: ridge regression predicts the home point margin,
   then a 1-variable logistic turns it into P(home win) (`seeds/margin_model.json`, fit on all 2017-18..2025-26 games of
   game_winner_dataset_rolling.csv, pre-game ratings, by `tools/train_model.py`); gets DraftKings' moneyline (ESPN on the hosted backend, The Odds API on the Mac runner)
   and removes the vig.
7. Writes `site/data/today.json`, `ratings.json`, `teams.json` (Elo) and `results.json` (every past day this season: picks vs results), and appends `data/predictions.csv` and `data/ratings_daily.csv`.

If a source fails, the last cached copy is used and a warning is written into `today.json`.

## Live hosting (Railway backend + Render frontend)
Replaces the Mac runner and GitHub Pages. The backend (`server/app.py`) runs the same updater on a schedule and serves
the JSON; the frontend is the same `site/` folder, reading from the backend.

**Backend, Railway (Hobby plan)**
1. New project > Deploy from GitHub repo > this repo. Railway builds the `Dockerfile` (`railway.json` keeps one replica
   and a `/health` check).
2. Add a volume to the service, mounted at `/data`. The first start copies `data/` and `site/data/` onto it.
3. Variables: `UPLOAD_TOKEN` (a long random string of letters and numbers; needed to upload NBA.com data), optionally
   `ODDS_API_KEY` (backup line source). Leave `ALLOWED_ORIGINS` unset unless you need to limit which sites can read the
   data; `https://www.nba.com` is always allowed so browser uploads work.
4. Settings > Networking > Generate domain. Check `https://<domain>/api/status`, and
   `https://<domain>/api/diag?token=<UPLOAD_TOKEN>` to see which data sources answer the server. ESPN refuses
   `site.api.espn.com` from Railway, so the updater falls back to `site.web.api.espn.com` by itself.

Jobs (US Eastern): 5 AM nightly rebuild with fresh Basketball-Reference stats; from 10 AM a pricing run every 15 minutes
while games are still to tip, plus one about 5 minutes before each tip-off; live scores every 60 s while games are
on. Once a game starts, its pick is frozen and the DraftKings line switches to ESPN's closing line. DraftKings lines
come from ESPN (`ODDS_SOURCE=espn`); The Odds API only fills games ESPN has no line for.

**NBA.com data** (NBA.com refuses cloud servers, so it is still pulled through the browser on your Mac):
- `GET /api/nba/matchup/games` lists the NBA game ids already loaded.
- `POST /api/nba/matchup?mode=append` with the new games' `boxscoredefensivev2` rows as CSV
  (GAME_ID, PLAYER_ID, PLAYER_NAME, TEAM_ID, MFGM, MFGA, MFG3M, MFG3A).
- `POST /api/nba/hustle` with the full `leaguehustlestatsplayer` season totals as CSV.
- Both need the header `Authorization: Bearer <UPLOAD_TOKEN>` and start a rebuild. The site says how many games the
  NBA.com stats cover; until the next upload the ratings use the latest copy.
- `POST /api/run` (same header) starts a rebuild by hand.

**Frontend, Render (free static site)**: New > Static Site > this repo (or Blueprint with `render.yaml`). Publish
directory `site`, build command `echo "window.API_BASE = '$API_BASE';" > site/config.js`, and one variable, `API_BASE`, set
to the Railway address. The build writes it into `site/config.js`. With `API_BASE` empty (GitHub Pages) the page reads the
JSON files next to it, as before.

Run the backend locally: `pip install -r requirements.txt -r requirements-server.txt`, then
`DATA_DIR=var UPLOAD_TOKEN=test uvicorn server.app:app --port 8000` and set `window.API_BASE = 'http://localhost:8000'`.

## Setup (GitHub Pages + Mac runner)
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
- `seeds/elo_end_2025-26.json`: team Elo (K 30 with G) after the 2025-26 playoffs (from game_winner/tlogs.txt).
- `seeds/prior_ratings_2027.csv`: end-of-2025-26 off/def RAPTOR by NBA player id, from the rolling training chain (the prior used this season).
- `seeds/prior_ratings_2026.csv`: older 2025-26 shrunk ratings (from raptor_shrunk.csv + match.csv); no longer read by the updater.
- `seeds/margin_model.json`: the point-margin model (ridge coefficients and the margin-to-probability logistic).
- `seeds/rolling_ratings_2026-27.csv.gz`: each player's rating as of every morning up to Dec 28, used to re-score the season record.
- `updater/config.py`: model coefficients, RAPTOR formulas, shrinkage and lineup settings.
