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

# In-season shrinkage (raptor_shrinkage.R, prior = last season's shrunk rating)
K_OFF = 980
K_DEF = 1450
NEW_PLAYER_PRIOR = {"off": -1.227, "def": -0.554}   # 25th percentile of 2026 shrunk off/def
FULL_SEASON_GAMES = 82      # dws is scaled to a full-season pace: dws * 82 / team games played

# Lineup projection
BENCH_MIN_MINUTES = 5       # same cutoff as the training data
BENCH_LOOKBACK = 5          # bench = >= 5 minutes in >= BENCH_MIN_GAMES of the team's last 5 games
BENCH_MIN_GAMES = 3

# Santos's final model: log-odds(home win)
INTERCEPT = 0.2922
COEF = {
    "AB2B": 0.2408, "HB2B": -0.1639, "Elo Diff noG": 0.0001,
    "Starters Mean rtg Diff": 0.4683, "Starters Max rtg Diff": 0.0253, "Starters Min rtg Diff": 0.0605,
    "Bench Mean rtg Diff": -0.0740, "Bench Max rtg Diff": -0.2059, "Bench Std Diff": 0.8637,
    "Starters Std Diff": -0.0964, "Starters Top2 rtg Diff": 0.0606, "Starters Bottom2 rtg Diff": -0.0860,
    "Bench Top2 rtg Diff": 0.0053, "Bench Bottom2 rtg Diff": 0.6063,
}

# RAPTOR formulas (inputs per 100 possessions unless noted)
OFF = {"const": -0.697, "2pa": -0.233, "3pa": -0.152, "efg": -7.789, "tov": -0.157, "pts": 0.203,
       "fta": -0.098, "orb": -0.078, "ast": 0.151, "ortg": 0.039, "bpm": 0.664}
DEF = {"const": 3.155, "charges": 1.967, "contested": 0.150, "def_box_outs": -0.039, "drb": 0.091,
       "stl": 1.070, "drtg": 0.121, "dws": 0.315, "dbpm": 0.503, "adj_fg_pct": -42.260}

# Sportsbooks shown on the site (The Odds API keys -> display names)
BOOKS = {"draftkings": "DraftKings", "fanduel": "FanDuel", "betmgm": "BetMGM", "williamhill_us": "Caesars"}
