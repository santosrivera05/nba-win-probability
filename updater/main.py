"""Daily update: fetch data, rebuild ratings and Elo, project lineups, price today's games, write the site's JSON.

    python -m updater.main                 # today's games (US Eastern date)
    python -m updater.main --date 2026-12-25
Env: ODDS_API_KEY (The Odds API).
"""
import argparse, datetime as dt, json, os, sys, time, traceback
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd
from . import config as C, fetch as F, model as M
from .names import norm

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# DATA_DIR (set on the hosted backend, e.g. a Railway volume) holds data/ and site/data; seeds stay in the repo.
DATA_ROOT = os.path.abspath(os.environ.get("DATA_DIR") or ROOT)
DATA = os.path.join(DATA_ROOT, "data")
CACHE = os.path.join(DATA, "cache")
SITE_DATA = os.path.join(DATA_ROOT, "site", "data")
# BBREF_MAX_AGE_H > 0 reuses a Basketball-Reference copy younger than that (the hosted backend's frequent pricing
# runs); 0 fetches every run. NBA_STALE_HOURS: age past which the NBA.com copy gets a warning.
BBREF_MAX_AGE_H = float(os.environ.get("BBREF_MAX_AGE_H", "0"))
NBA_STALE_HOURS = float(os.environ.get("NBA_STALE_HOURS", "36"))
# ODDS_SOURCE: "oddsapi" (The Odds API for every game) or "espn" (DraftKings line from ESPN, free; The Odds API only
# fills games ESPN has no line for).
ODDS_SOURCE = os.environ.get("ODDS_SOURCE", "oddsapi").lower()
ET = ZoneInfo("America/New_York")
WARN = []


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def cached(name, fn, *args, max_age_h=0):
    """Fetch and cache as CSV; on failure fall back to the last good copy so one flaky source doesn't stop the run.
    With max_age_h > 0, a cached copy younger than that is used without fetching."""
    path = os.path.join(CACHE, name + ".csv")
    if max_age_h > 0 and os.path.exists(path) and (time.time() - os.path.getmtime(path)) / 3600 < max_age_h:
        log(f"{name}: cached copy is fresh, not fetching")
        return pd.read_csv(path)
    try:
        df = fn(*args)
        df.to_csv(path, index=False)
        log(f"fetched {name}: {len(df)} rows")
        return df
    except Exception as e:
        if os.path.exists(path):
            WARN.append(f"{name}: using cached copy ({e})")
            log("WARN", WARN[-1])
            return pd.read_csv(path)
        raise


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    return [json.loads(l) for l in open(path) if l.strip()]


def season_results(day):
    """Finished games from SEASON_START to the day before `day`, one ESPN request per new date (cached)."""
    path = os.path.join(CACHE, f"results_{C.SEASON}.jsonl")
    done = {}
    for rec in load_jsonl(path):
        done[rec["date"]] = rec
    start = pd.Timestamp(C.SEASON_START)
    new = []
    for d in pd.date_range(start, day - pd.Timedelta(days=1)):
        ds = d.strftime("%Y-%m-%d")
        if ds in done:
            continue
        try:
            games = F.espn_day(ds)
        except Exception as e:
            WARN.append(f"results {ds}: {e}")
            continue
        if any(not g["completed"] for g in games):
            continue                     # come back for it next run
        rec = {"date": ds, "games": games}
        done[ds] = rec
        new.append(rec)
    with open(path, "a") as f:
        for rec in new:
            f.write(json.dumps(rec) + "\n")
    log(f"results: {len(done)} dates cached ({len(new)} new)")
    rows = [g for rec in done.values() for g in rec["games"] if g["completed"]]
    g = pd.DataFrame(rows)
    if g.empty:
        return pd.DataFrame(columns=["game_id", "date", "home", "away", "home_pts", "away_pts"])
    g["date"] = pd.to_datetime(g.date_et)
    return g.drop_duplicates("game_id").sort_values(["date", "game_id"]).reset_index(drop=True)


def update_box_cache(games, path):
    cache = load_jsonl(path)
    have = {b["game_id"] for b in cache}
    todo = games[~games.game_id.isin(have)]
    log(f"box scores: {len(have)} cached, {len(todo)} to fetch")
    with open(path, "a") as f:
        for i, r in enumerate(todo.itertuples()):
            try:
                b = F.espn_box(r.game_id, r.home)
            except Exception as e:
                WARN.append(f"box {r.game_id}: {e}")
                continue
            b.update(game_id=r.game_id, date=r.date.strftime("%Y-%m-%d"))
            f.write(json.dumps(b) + "\n")
            cache.append(b)
            if i % 50 == 49:
                log(f"  {i + 1} box scores fetched")
    return cache


LOCAL_NBA = os.path.expanduser(os.environ.get("NBA_LOCAL_DATA", "~/nba-data"))
NBA_AGE = {}


def local_nba(name):
    """NBA.com tables the runner can't fetch itself (scripted requests are refused). They are refreshed through a
    browser on the runner's computer into ~/nba-data/ (or NBA_LOCAL_DATA); the newest of that copy and the one in
    data/cache/ is used, and copied into data/cache/ so the repo keeps the last good version."""
    paths = [p for p in (os.path.join(LOCAL_NBA, name + ".csv"), os.path.join(CACHE, name + ".csv")) if os.path.exists(p)]
    if not paths:
        WARN.append(f"{name}: no copy found; its inputs use the league average")
        return None
    path = max(paths, key=os.path.getmtime)
    df = pd.read_csv(path, dtype={"GAME_ID": str})
    if path != os.path.join(CACHE, name + ".csv"):
        df.to_csv(os.path.join(CACHE, name + ".csv"), index=False)
        m = os.path.getmtime(path)          # keep the source's time, so the copy doesn't look fresher than it is
        os.utime(os.path.join(CACHE, name + ".csv"), (m, m))
    age_h = (time.time() - os.path.getmtime(path)) / 3600
    log(f"{name}: {len(df)} rows from {path} ({age_h:.0f} h old)")
    NBA_AGE[name] = round(age_h, 1)
    if age_h > NBA_STALE_HOURS:
        WARN.append(f"{name}: newest copy is {age_h / 24:.1f} days old")
    return df


def optional(name, fn, *args):
    """Like cached(), but a source that has never worked returns None instead of stopping the run."""
    try:
        return cached(name, fn, *args)
    except Exception as e:
        WARN.append(f"{name}: unavailable ({e}); its inputs use the league average")
        log("WARN", WARN[-1])
        return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="US Eastern date to price (default today)")
    args = ap.parse_args(argv)
    run(args.date)


def dk_lines(games_pre):
    """DraftKings no-vig home probability per pre-game game id from ESPN (None where ESPN has no line)."""
    out = {}
    for g in games_pre:
        try:
            out[g] = F.espn_dk_close(g)
        except Exception as e:
            out[g] = None
            WARN.append(f"ESPN DraftKings line {g}: {e}")
    return out


def run(date=None, bbref_max_age_h=None):
    """One full update. Returns the warnings. Safe to call repeatedly in one process (the hosted backend)."""
    WARN.clear()
    NBA_AGE.clear()
    bb_age = BBREF_MAX_AGE_H if bbref_max_age_h is None else bbref_max_age_h
    os.makedirs(CACHE, exist_ok=True)
    os.makedirs(SITE_DATA, exist_ok=True)
    now = dt.datetime.now(ET)
    day = pd.Timestamp(date) if date else pd.Timestamp(now.date())
    day_s = day.strftime("%Y-%m-%d")
    log("pricing", day_s)

    # ---------------- results, Elo, today's slate (ESPN)
    games = season_results(day)
    elo, elo_hist = M.run_elo(json.load(open(os.path.join(ROOT, C.ELO_SEED))), games)
    team_games = pd.concat([games.home, games.away]).value_counts().to_dict()
    today = pd.DataFrame(F.espn_day(day_s))
    log(f"{len(games)} finished games this season; {len(today)} games on {day_s}")

    # ---------------- box scores (starters / minutes) for lineup projection
    box = update_box_cache(games, os.path.join(CACHE, f"box_{C.SEASON}.jsonl"))
    box = [b for b in box if b["date"] < day_s]

    # ---------------- player ratings
    pp = cached("bbref_per_poss", F.bbref, C.BBREF_YEAR, "per_poss", max_age_h=bb_age)
    ab = cached("bbref_advanced", F.bbref, C.BBREF_YEAR, "advanced", max_age_h=bb_age)
    tb = cached("bbref_totals", F.bbref, C.BBREF_YEAR, "totals", max_age_h=bb_age)
    hustle = local_nba(f"nba_hustle_{C.SEASON}")
    if hustle is None:
        hustle = optional("nba_hustle", F.player_hustle, C.SEASON)
    matchup = local_nba(f"nba_matchup_{C.SEASON}")
    nba_behind = int(len(games) - matchup.GAME_ID.nunique()) if matchup is not None and "GAME_ID" in matchup else None
    inputs = M.build_inputs(pp, ab, tb, hustle, matchup, team_games)
    if hustle is not None and inputs.charges.isna().mean() > 0.3:
        WARN.append(f"{inputs.charges.isna().sum()} players without NBA hustle match")
    prior = pd.read_csv(os.path.join(ROOT, C.PRIOR_FILE))
    R = M.shrink(M.raptor_estimates(inputs), prior)
    rating = dict(zip(R.key, R.total))
    for r in prior.itertuples():               # players with no minutes yet this season keep last season's rating
        rating.setdefault(norm(r.name), r.off_shr + r.def_shr)
    fallback = float(np.percentile(R.total, 25))

    # ---------------- injuries
    try:
        inj = F.injuries()
    except Exception as e:
        inj = pd.DataFrame(columns=["team", "name", "status", "detail"])
        WARN.append(f"injuries: {e}")
    inj["key"] = inj.name.map(norm)

    # ---------------- odds
    pre_ids = [g.game_id for g in today.itertuples() if g.state in (None, "pre")] if len(today) else []
    espn_dk = dk_lines(pre_ids) if ODDS_SOURCE == "espn" else {}
    odds_json, remaining = [], None
    need_api = ODDS_SOURCE != "espn" or any(v is None for v in espn_dk.values())
    if need_api:
        try:
            odds_json, remaining = F.odds(os.environ.get("ODDS_API_KEY"), list(C.BOOKS))
            if not os.environ.get("ODDS_API_KEY") and ODDS_SOURCE != "espn":
                WARN.append("ODDS_API_KEY not set: no sportsbook odds")
        except Exception as e:
            WARN.append(f"odds: {e}")

    # ---------------- price today's games
    yesterday = (day - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    played_yday = set(games[games.date_et == yesterday].home) | set(games[games.date_et == yesterday].away) \
        if "date_et" in games else set()
    ens = M.MarginModel(ROOT)
    out_games = []
    for g in (today.sort_values(["time_utc", "game_id"]).itertuples() if len(today) else []):
        sides = {}
        for side, tri, city, nm in (("home", g.home, g.home_city, g.home_name), ("away", g.away, g.away_city, g.away_name)):
            team_inj = inj[inj.team.fillna("").str.endswith(nm)]
            out_rows, out_keys = [], set()
            for r in team_inj.itertuples():
                status = str(r.status or "")
                if status.lower().startswith("out"):
                    out_keys.add(r.key)
                out_rows.append({"name": r.name, "status": status, "detail": r.detail, "key": r.key,
                                 "rating": round(float(rating.get(r.key, fallback)), 2), "rated": r.key in rating})
            starters, bench, info = M.project_lineup(box, tri, out_keys)
            gtd = {o["key"] for o in out_rows if not o["status"].lower().startswith("out")}
            def pl(k):
                return {"name": info[k]["name"], "pos": info[k]["pos"], "rating": round(float(rating.get(k, fallback)), 2),
                        "rated": k in rating, "questionable": k in gtd}
            sides[side] = {"abbr": tri, "city": city, "name": nm, "b2b": int(tri in played_yday),
                           "info": M.team_summary(games, tri, elo),
                           "starters": [pl(k) for k in starters], "bench": [pl(k) for k in bench],
                           "injuries": [{k: v for k, v in o.items() if k != "key"} for o in out_rows]}
        h, a = sides["home"], sides["away"]
        f = M.features([p["rating"] for p in h["starters"]], [p["rating"] for p in a["starters"]],
                       [p["rating"] for p in h["bench"]], [p["rating"] for p in a["bench"]],
                       elo.get(g.home, 1500.0), elo.get(g.away, 1500.0), h["b2b"], a["b2b"])
        p_home, parts = ens.predict(f)
        books = M.book_probs(odds_json, g.home_name, g.away_name, C.BOOKS, g.time_utc)
        if espn_dk.get(g.game_id) is not None:
            q = espn_dk[g.game_id]
            books["draftkings"] = {"home": round(q, 4), "away": round(1 - q, 4), "source": "espn"}
        out_games.append({"game_id": g.game_id, "time_utc": g.time_utc, "arena": g.arena, "city": g.arena_city,
                          "label": "", "status": g.status, "state": g.state, "home": h, "away": a,
                          "model": {"home": round(p_home, 4), "away": round(1 - p_home, 4)},
                          "features": {k: round(float(f[k]), 3) for k in C.MODEL_FEATURES}, "parts": parts,
                          "books": books})

    # ---------------- games already under way: show the last pre-game numbers, not live odds
    pred_path = os.path.join(DATA, "predictions.csv")
    prev_p = pd.read_csv(pred_path, dtype={"game_id": str}).sort_values("run_at").drop_duplicates("game_id", keep="last") \
        .set_index("game_id") if os.path.exists(pred_path) else pd.DataFrame()
    for g in out_games:
        if g.get("state") in (None, "pre"):
            continue
        if g["game_id"] in prev_p.index:
            r = prev_p.loc[g["game_id"]]
            g["model"] = {"home": round(float(r.p_model), 4), "away": round(1 - float(r.p_model), 4)}
            g["books"] = {k: {"home": round(float(r["p_" + k]), 4), "away": round(1 - float(r["p_" + k]), 4)}
                          for k in C.BOOKS if "p_" + k in r and pd.notna(r["p_" + k])}
        else:   # no run before tip-off: use DraftKings' closing line from ESPN instead of the live in-game odds
            try:
                q = F.espn_dk_close(g["game_id"])
            except Exception as e:
                q = None
                WARN.append(f"dk close {g['game_id']}: {e}")
            g["books"] = {"draftkings": {"home": round(q, 4), "away": round(1 - q, 4)}} if q is not None else {}
        g["pregame"] = True

    # ---------------- history: predictions and daily ratings
    rows = [{"date": day_s, "run_at": now.strftime("%Y-%m-%d %H:%M"), "game_id": g["game_id"],
             "home": g["home"]["abbr"], "away": g["away"]["abbr"], "p_model": g["model"]["home"], "model": "ensemble",
             **{f"p_{k}": g["books"].get(k, {}).get("home") for k in C.BOOKS}} for g in out_games
            if g.get("state") in (None, "pre")]
    if rows:
        old = pd.read_csv(pred_path, dtype={"game_id": str}) if os.path.exists(pred_path) else pd.DataFrame()
        pd.concat([old, pd.DataFrame(rows)], ignore_index=True).to_csv(pred_path, index=False)
    record, picks = None, None
    try:
        dk = dk_close(games, pred_path, os.path.join(CACHE, f"dk_close_{C.SEASON}.csv"))
        record, picks = season_record(games, elo_hist, box, ens, dk, R)
    except Exception as e:
        WARN.append(f"season record: {e}")
    results = season_days(picks, games, names_by_tri(games, today)) if picks is not None \
        else recent_results(pred_path, games, names_by_tri(games, today))
    json.dump({"days": results}, open(os.path.join(SITE_DATA, "results.json"), "w"), default=_j)
    json.dump({"updated": now.strftime("%Y-%m-%d %H:%M %Z"), "season": C.SEASON,
               "teams": team_table(games, elo, elo_hist, names_by_tri(games, today))},
              open(os.path.join(SITE_DATA, "teams.json"), "w"), default=_j)

    rd_path = os.path.join(DATA, "ratings_daily.csv")
    rd_old = pd.read_csv(rd_path) if os.path.exists(rd_path) else pd.DataFrame(columns=["date", "key", "total"])
    rd_old = rd_old[rd_old.date != day_s]
    prev = rd_old[rd_old.date == rd_old.date.max()].drop_duplicates("key").set_index("key").total if len(rd_old) else pd.Series(dtype=float)
    today_r = R[R["min"] > 0][["key", "total"]].assign(date=day_s)[["date", "key", "total"]].round(3)
    pd.concat([rd_old, today_r], ignore_index=True).to_csv(rd_path, index=False)
    hist = pd.concat([rd_old, today_r]).sort_values("date")
    spark = hist.groupby("key").total.apply(lambda s: [round(x, 2) for x in s.tail(30)]).to_dict()

    players = []
    for r in R.sort_values("total", ascending=False).to_dict("records"):
        if not r["min"] or r["min"] <= 0:
            continue
        pid = r["key"]
        gp = int(r["gp"] or 0)
        per_g = lambda col: round(r[col] / gp, 1) if gp and pd.notna(r.get(col)) else None
        pct = lambda col: round(float(r[col]), 3) if pd.notna(r.get(col)) else None
        players.append({"name": r["name"], "team": r["team"], "gp": gp, "min": int(r["min"]),
                        "mpg": round(r["min"] / gp, 1) if gp else None,
                        "stats": {"pos": r.get("pos") if isinstance(r.get("pos"), str) else "",
                                  "age": int(r["age"]) if pd.notna(r.get("age")) else None,
                                  "gs": int(r["gs"]) if pd.notna(r.get("gs")) else None,
                                  "ppg": per_g("pts_tot"), "rpg": per_g("trb_tot"), "apg": per_g("ast_tot"),
                                  "spg": per_g("stl_tot"), "bpg": per_g("blk_tot"), "tpg": per_g("tov_tot"),
                                  "fg": pct("fg_pct"), "fg3": pct("fg3_pct"), "ft": pct("ft_pct"), "efg": pct("efg"),
                                  "bpm": pct("bpm")},
                        "off": round(r["off"], 2), "def": round(r["def"], 2), "total": round(r["total"], 2),
                        "off_est": round(r["off_c"], 2), "def_est": round(r["def_c"], 2),
                        "prior": round(r["prior_off"] + r["prior_def"], 2), "has_prior": bool(r["has_prior"]),
                        "change": round(r["total"] - prev[pid], 2) if pid in prev.index else None,
                        "spark": spark.get(pid, [])})

    meta = {"date": day_s, "updated": now.strftime("%Y-%m-%d %H:%M %Z"), "season": C.SEASON,
            "games_played": int(len(games)), "books": C.BOOKS,
            "sources": {"hustle": hustle is not None, "matchup": matchup is not None,
                        "nba_age_hours": dict(NBA_AGE), "nba_games_behind": nba_behind}, "odds_remaining": remaining,
            "record": record, "warnings": WARN}
    json.dump({**meta, "games": out_games}, open(os.path.join(SITE_DATA, "today.json"), "w"), indent=1, default=_j)
    json.dump({**meta, "players": players}, open(os.path.join(SITE_DATA, "ratings.json"), "w"), default=_j)
    log(f"wrote {len(out_games)} games, {len(players)} players; warnings: {len(WARN)}")
    for w in WARN:
        log("WARN", w)
    return list(WARN)


def _j(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if np.isnan(o) else float(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return str(o)


def names_by_tri(games, today):
    out = {}
    for df in (games, today):
        if df is None or not len(df):
            continue
        for side in ("home", "away"):
            for t, c, n in zip(df[side], df[side + "_city"], df[side + "_name"]):
                out[t] = {"city": c, "name": n}
    return out


def team_table(games, elo, elo_hist, names):
    h = pd.DataFrame(elo_hist, columns=["date", "team", "pre", "post"])
    rows = []
    for t, e in elo.items():
        th = h[h.team == t]
        s = M.team_summary(games, t, elo)
        last10 = th.tail(10)
        rows.append({"abbr": t, **names.get(t, {"city": t, "name": ""}), "elo": round(e, 1),
                     "change10": round(e - last10.pre.iloc[0], 1) if len(last10) else 0.0,
                     "spark": [round(x, 1) for x in th.post.tail(30)], "w": s["w"], "l": s["l"],
                     "l10": s["l10"], "streak": s["streak"], "ppg": s["ppg"], "oppg": s["oppg"]})
    rows.sort(key=lambda r: -r["elo"])
    for i, r in enumerate(rows):
        r["rank"] = i + 1
    return rows


def recent_results(pred_path, games, names, days=14):
    """Last pre-game prediction vs the final score, for the most recent days with finished games."""
    if not os.path.exists(pred_path):
        return []
    p = pd.read_csv(pred_path, dtype={"game_id": str}).sort_values("run_at").drop_duplicates("game_id", keep="last")
    m = p.merge(games[["game_id", "home_pts", "away_pts"]], on="game_id")
    out = []
    for d in sorted(m.date.unique())[-days:]:
        dd = m[m.date == d]
        gl = []
        for r in dd.itertuples():
            hw = r.home_pts > r.away_pts
            gl.append({"home": {"abbr": r.home, **names.get(r.home, {}), "pts": int(r.home_pts)},
                       "away": {"abbr": r.away, **names.get(r.away, {}), "pts": int(r.away_pts)},
                       "model": round(float(r.p_model), 4), "correct": bool((r.p_model > 0.5) == hw),
                       "model_name": getattr(r, "model", None) if isinstance(getattr(r, "model", None), str) else "formula",
                       "books": {k: round(float(getattr(r, "p_" + k)), 4) for k in C.BOOKS
                                 if hasattr(r, "p_" + k) and pd.notna(getattr(r, "p_" + k))}})
        out.append({"date": d, "games": gl, "correct": sum(g["correct"] for g in gl), "n": len(gl)})
    return out[::-1]


def dk_close(games, pred_path, path):
    """DraftKings no-vig closing home win probability for every finished game, cached per game.

    ESPN keeps DraftKings' closing moneyline for each game; if ESPN has none, the last line the site logged before
    tip-off is used instead."""
    have = pd.read_csv(path, dtype={"game_id": str}) if os.path.exists(path) else \
        pd.DataFrame(columns=["game_id", "date", "p_home", "source"])
    have = have[have.p_home.notna()]
    logged = {}
    if os.path.exists(pred_path):
        p = pd.read_csv(pred_path, dtype={"game_id": str}).sort_values("run_at").drop_duplicates("game_id", keep="last")
        if "p_draftkings" in p:
            logged = p.dropna(subset=["p_draftkings"]).set_index("game_id").p_draftkings.to_dict()
    new = []
    for r in games[~games.game_id.isin(set(have.game_id))].itertuples():
        q, src = None, "espn_close"
        try:
            q = F.espn_dk_close(r.game_id)
            time.sleep(0.2)
        except Exception as e:
            log("dk close", r.game_id, e)
        if q is None and r.game_id in logged:
            q, src = float(logged[r.game_id]), "logged_pregame"
        if q is not None:
            new.append({"game_id": r.game_id, "date": str(r.date)[:10], "p_home": round(q, 4), "source": src})
    if new:
        have = pd.concat([have, pd.DataFrame(new)], ignore_index=True)
        have.to_csv(path, index=False)
    log(f"DraftKings closing lines: {len(have)} games ({len(new)} new)")
    return have.set_index("game_id").p_home.to_dict()


def asof_ratings(R):
    """Player ratings as they stood on each date: {date: {key: total}} plus a fallback prior per player."""
    seed = pd.read_csv(os.path.join(ROOT, C.ROLLING_SEED))
    prior = seed[seed.date == "prior"].set_index("key").total.to_dict()
    snaps = {d: dict(zip(g.key, g.total)) for d, g in seed[seed.date != "prior"].groupby("date")}
    rd_path = os.path.join(DATA, "ratings_daily.csv")
    if os.path.exists(rd_path):
        rd = pd.read_csv(rd_path)
        for d, g in rd[rd.date >= C.RATINGS_LIVE_FROM].groupby("date"):
            snaps[d] = dict(zip(g.key, g.total))
    for k, v in zip(R.key, R.prior_off + R.prior_def):     # this season's newcomers to the prior list
        prior.setdefault(k, v)
    return snaps, prior


def season_record(games, elo_hist, box, model, dk, R):
    """Season record of the model against DraftKings' closing line, every finished game scored the same way:
    player ratings as they stood the morning of the game (rolling), that game's actual starters (announced before
    tip-off), bench = 5+ minutes in 3 of the team's previous 5 games among players who suited up, pre-game Elo and
    back-to-backs. This is how the model was trained and tested."""
    snaps, prior = asof_ratings(R)
    dates = sorted(snaps)
    new_p = C.NEW_PLAYER_PRIOR["off"] + C.NEW_PLAYER_PRIOR["def"]
    pre = {(str(d)[:10], t): e for d, t, e, _ in elo_hist}
    by_id = {b["game_id"]: b for b in box}
    blist = sorted(box, key=lambda b: (b["date"], b["game_id"]))
    g = games.sort_values(["date", "game_id"])
    last, rows = {}, []
    for r in g.itertuples():
        d = pd.Timestamp(r.date)
        ds = str(r.date)[:10]
        hb2b = int(r.home in last and (d - last[r.home]).days == 1)
        ab2b = int(r.away in last and (d - last[r.away]).days == 1)
        last[r.home] = last[r.away] = d
        b = by_id.get(r.game_id)
        if b is None:
            continue
        snap = {}
        for x in dates:                           # latest snapshot on or before the game date
            if x > ds:
                break
            snap = snaps[x]
        rt = lambda k: snap.get(k, prior.get(k, new_p))
        prev = [q for q in blist if q["date"] < ds]
        sides = []
        for tri, s in ((r.home, b["H"]), (r.away, b["A"])):
            st = [norm(x[0]) for x in s["players"] if x[1]]
            appeared = {norm(x[0]) for x in s["players"]}
            if any(tri in (q["H"]["tri"], q["A"]["tri"]) for q in prev):
                _, bn, _ = M.project_lineup(prev, tri, set(st))
                bn = [k for k in bn if k in appeared]
            else:                                  # first game of the season: that game's bench
                bn = [norm(x[0]) for x in s["players"] if not x[1] and x[2] >= C.BENCH_MIN_MINUTES * 60]
            sides.append(([rt(k) for k in st], [rt(k) for k in bn]))
        f = M.features(sides[0][0], sides[1][0], sides[0][1], sides[1][1],
                       pre.get((ds, r.home), 1500.0), pre.get((ds, r.away), 1500.0), hb2b, ab2b)
        p, _ = model.predict(f)
        rows.append((r.game_id, ds, int(r.home_pts > r.away_pts), p, dk.get(r.game_id)))
    if not rows:
        return {"games": 0}, None
    t = pd.DataFrame(rows, columns=["game_id", "date", "y", "p", "dk"])
    ll = lambda p, y: float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))
    both = t.dropna(subset=["dk"])
    out = {"games": int(len(t)), "through": t.date.max(),
           "model_correct": int(((t.p > 0.5) == t.y).sum()), "model_logloss": round(ll(t.p, t.y), 3),
           "dk_games": int(len(both)), "dk_correct": int(((both.dk > 0.5) == both.y).sum()),
           "dk_logloss": round(ll(both.dk, both.y), 3) if len(both) else None,
           "model_correct_same": int(((both.p > 0.5) == both.y).sum()),
           "model_logloss_same": round(ll(both.p, both.y), 3) if len(both) else None}
    t.round(4).to_csv(os.path.join(DATA, "season_picks.csv"), index=False)
    log(f"season record: model {out['model_correct']}/{out['games']}, DraftKings {out['dk_correct']}/{out['dk_games']}")
    return out, t


def season_days(picks, games, names):
    """Every finished day of the season, newest first: the rolling-ratings pick for each game, the final score and
    DraftKings' closing line. Same picks as the season record."""
    m = picks.merge(games[["game_id", "home", "away", "home_pts", "away_pts"]], on="game_id")
    out = []
    for d, dd in m.groupby("date"):
        gl = []
        for r in dd.sort_values("game_id").itertuples():
            gl.append({"home": {"abbr": r.home, **names.get(r.home, {}), "pts": int(r.home_pts)},
                       "away": {"abbr": r.away, **names.get(r.away, {}), "pts": int(r.away_pts)},
                       "model": round(float(r.p), 4), "correct": bool((r.p > 0.5) == r.y),
                       "books": {"draftkings": round(float(r.dk), 4)} if pd.notna(r.dk) else {}})
        out.append({"date": d, "games": gl, "correct": sum(g["correct"] for g in gl), "n": len(gl)})
    return out[::-1]


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
