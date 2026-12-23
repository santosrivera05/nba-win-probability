"""Settings for the daily updater. Everything the model depends on lives here."""
SEASON = "2026-27"          # NBA season string
SEASON_END = 2027           # RAPTOR season label (2026-27 -> 2027)
SEASON_START = "2026-10-01" # first date scanned for results (preseason games are filtered out)
BBREF_YEAR = 2027           # basketball-reference season year
PRIOR_FILE = "seeds/prior_ratings_2026.csv"   # last season's shrunk RAPTOR by NBA player id
ELO_SEED = "seeds/elo_end_2025-26.json"        # team Elo after the 2025-26 playoffs

# Elo (same as game_winner/build_dataset.py, noG variant)
ELO_K = 20
ELO_HOME_ADV = 60
ELO_REGRESS = 0.25          # share pulled back to 1500 at a new season

# In-season shrinkage toward last season's shrunk rating. k = in-season noise / real year-to-year change,
# fitted on 2014-26 player-season pairs (2026-12-23; was 980 / 1450, which were fitted to predict NEXT season)
K_OFF = 550
K_DEF = 750
# Shift added to a returning player's prior before shrinking: expected change from last season by age
# (upper bound of each age bucket -> shift) and for changing teams. Minutes-weighted fit on 2014-26 pairs.
PRIOR_AGE_SHIFT = {"off": [(22, 0.37), (25, 0.21), (28, 0.21), (31, 0.04), (99, 0.0)],
                   "def": [(22, 0.12), (25, 0.08), (28, 0.04), (31, -0.03), (99, -0.08)]}
PRIOR_TEAM_CHANGE_SHIFT = {"off": -0.46, "def": -0.11}
NEW_PLAYER_PRIOR = {"off": -1.236, "def": -0.554}   # 25th percentile of 2026 shrunk off/def
FULL_SEASON_GAMES = 82      # ows/dws are scaled to a full-season pace: x * 82 / team games played

# Lineup projection
BENCH_MIN_MINUTES = 5       # same cutoff as the training data
BENCH_LOOKBACK = 5          # bench = >= 5 minutes in >= BENCH_MIN_GAMES of the team's last 5 games
BENCH_MIN_GAMES = 3

# Santos's final model: average of XGB v3 and logistic regression (game_winner/Model_v3.ipynb),
# refit on all 2013-14..2025-26 games. Both files are made by tools/train_model.py.
MODEL_FEATURES = ["AB2B", "HB2B", "Elo Diff noG", "Starters Mean rtg Diff", "Bench Mean rtg Diff",
                  "Bench Std Diff", "Starters Std Diff"]
LOGREG_FILE = "seeds/logreg.json"
XGB_FILE = "seeds/xgb_v3.json"

# RAPTOR formulas (inputs per 100 possessions unless noted)
# ows and dws are season totals, scaled to an 82-game pace
OFF = {"const": -0.579, "2pa": -0.115, "efg": -1.676, "tov": -0.324, "pts": 0.102, "ast": 0.207,
       "obpm": 0.531, "ows": 0.223}
DEF = {"const": 3.155, "charges": 1.967, "contested": 0.150, "def_box_outs": -0.039, "drb": 0.091,
       "stl": 1.070, "drtg": 0.121, "dws": 0.315, "dbpm": 0.503, "adj_fg_pct": -42.260}

# Sportsbooks shown on the site (The Odds API keys -> display names)
BOOKS = {"draftkings": "DraftKings", "fanduel": "FanDuel", "betmgm": "BetMGM", "williamhill_us": "Caesars"}
