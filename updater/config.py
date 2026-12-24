"""Settings for the daily updater. Everything the model depends on lives here."""
SEASON = "2026-27"          # NBA season string
SEASON_END = 2027           # RAPTOR season label (2026-27 -> 2027)
SEASON_START = "2026-10-01" # first date scanned for results (preseason games are filtered out)
BBREF_YEAR = 2027           # basketball-reference season year
PRIOR_FILE = "seeds/prior_ratings_2027.csv"   # end-of-2025-26 rating per NBA player id, from the rolling training chain
ELO_SEED = "seeds/elo_end_2025-26.json"        # team Elo after the 2025-26 playoffs

# Elo (same as game_winner/build_dataset.py, noG variant)
ELO_K = 20
ELO_HOME_ADV = 60
ELO_REGRESS = 0.25          # share pulled back to 1500 at a new season

# In-season shrinkage toward last season's rating: w = minutes / (minutes + k). Fitted on rolling pre-game ratings
# 2017-26 (game_winner/rolling, 2026-12-23), the same settings the game model was trained with.
K_OFF = 850
K_DEF = 1200
K_NEW_OFF = 390             # players with no prior rating (rookies, newcomers)
K_NEW_DEF = 290
# Shift added to a returning player's prior before shrinking: expected change by age
# (upper bound of each age bucket -> shift) and for changing teams. Refit on the rolling data.
PRIOR_AGE_SHIFT = {"off": [(22, 0.85), (25, 0.45), (28, 0.19), (31, -0.24), (99, -0.34)],
                   "def": [(22, 0.38), (25, 0.15), (28, -0.09), (31, -0.03), (99, -0.25)]}
PRIOR_TEAM_CHANGE_SHIFT = {"off": -0.21, "def": 0.06}
NEW_PLAYER_PRIOR = {"off": -2.425, "def": -1.090}   # 25th percentile of the prior chain (as in training)
FULL_SEASON_GAMES = 82      # ows/dws are scaled to a full-season pace: x * 82 / team games played

# Lineup projection
BENCH_MIN_MINUTES = 5       # same cutoff as the training data
BENCH_LOOKBACK = 5          # bench = >= 5 minutes in >= BENCH_MIN_GAMES of the team's last 5 games
BENCH_MIN_GAMES = 3

# Game model (Santos's choice, 2026-12-23): point-margin ridge regression on 7 features, then a 1-variable
# logistic maps predicted margin to P(home win). Trained on game_winner_dataset_rolling.csv 2017-26 by tools/train_model.py.
MODEL_FEATURES = ["AB2B", "HB2B", "Elo Diff noG", "Starters Mean rtg Diff", "Bench Mean rtg Diff",
                  "Bench Std Diff", "Starters Std Diff"]
MARGIN_FILE = "seeds/margin_model.json"

# RAPTOR formulas (inputs per 100 possessions unless noted)
# ows and dws are season totals, scaled to an 82-game pace
OFF = {"const": -0.579, "2pa": -0.115, "efg": -1.676, "tov": -0.324, "pts": 0.102, "ast": 0.207,
       "obpm": 0.531, "ows": 0.223}
# Santos's defense formula (2026-12-22). adj_fg_pct_matchup = (2PM x 0.5 / league 2P% + 3PM x 0.5 / league 3P%) / FGA
# of the shots a player defended (NBA.com matchup data).
DEF = {"const": 0.869, "charges": 2.075, "contested": 0.116, "def_box_outs": -0.051, "drb": 0.047,
       "stl": 1.005, "drtg": 0.058, "dws": 0.287, "dbpm": 0.471, "adj_fg_pct_matchup": -22.007}

# Sportsbook shown on the site (The Odds API key -> display name). DraftKings only (Santos, 2026-12-24): it is the
# one book with a line for every game this season (ESPN keeps its open/close moneyline).
BOOKS = {"draftkings": "DraftKings"}

# Season record on the site: every finished game is re-scored with the ratings as they stood that morning.
# Ratings before 2026-12-23 come from the rolling rebuild (seed file, one snapshot per date, plus each player's
# prior); from RATINGS_LIVE_FROM on, the updater's own daily snapshots in data/ratings_daily.csv are used.
ROLLING_SEED = "seeds/rolling_ratings_2026-27.csv.gz"
RATINGS_LIVE_FROM = "2026-12-23"
