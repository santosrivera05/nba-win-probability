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
CACHE = os.path.join(ROOT, "data", "cache")
SITE_DATA = os.path.join(ROOT, "site", "data")
ET = ZoneInfo("America/New_York")
WARN = []


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def cached(name, fn, *args):
    """Fetch and cache as CSV; on failure fall back to the last good copy so one flaky source doesn't stop the run."""
    path = os.path.join(CACHE, name + ".csv")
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
    age_h = (time.time() - os.path.getmtime(path)) / 3600
    log(f"{name}: {len(df)} rows from {path} ({age_h:.0f} h old)")
    if age_h > 36:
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="US Eastern date to price (default today)")
    args = ap.parse_args()
    os.makedirs(CACHE, exist_ok=True)
    os.makedirs(SITE_DATA, exist_ok=True)
    now = dt.datetime.now(ET)
    day = pd.Timestamp(args.date) if args.date else pd.Timestamp(now.date())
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
    pp = cached("bbref_per_poss", F.bbref, C.BBREF_YEAR, "per_poss")
    ab = cached("bbref_advanced", F.bbref, C.BBREF_YEAR, "advanced")
    tb = cached("bbref_totals", F.bbref, C.BBREF_YEAR, "totals")
    hustle = local_nba(f"nba_hustle_{C.SEASON}")
    if hustle is None:
        hustle = optional("nba_hustle", F.player_hustle, C.SEASON)
    matchup = local_nba(f"nba_matchup_{C.SEASON}")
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
    try:
        odds_json, remaining = F.odds(os.environ.get("ODDS_API_KEY"), list(C.BOOKS))
        if not os.environ.get("ODDS_API_KEY"):
            WARN.append("ODDS_API_KEY not set: no sportsbook odds")
    except Exception as e:
        odds_json, remaining = [], None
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
                out_rows.append({"name": r.name, "status": status, "detail": r.detail, "key": r.key})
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
        out_games.append({"game_id": g.game_id, "time_utc": g.time_utc, "arena": g.arena, "city": g.arena_city,
                          "label": "", "status": g.status, "state": g.state, "home": h, "away": a,
                          "model": {"home": round(p_home, 4), "away": round(1 - p_home, 4)},
                          "features": {k: round(float(f[k]), 3) for k in C.MODEL_FEATURES}, "parts": parts,
                          "books": books})

    # ---------------- games already under way: show the last pre-game numbers, not live odds
    pred_path = os.path.join(ROOT, "data", "predictions.csv")
    if os.path.exists(pred_path):
        prev_p = pd.read_csv(pred_path, dtype={"game_id": str}).sort_values("run_at").drop_duplicates("game_id", keep="last")
        prev_p = prev_p.set_index("game_id")
        for g in out_games:
            if g.get("state") not in (None, "pre") and g["game_id"] in prev_p.index:
                r = prev_p.loc[g["game_id"]]
                g["model"] = {"home": round(float(r.p_model), 4), "away": round(1 - float(r.p_model), 4)}
                g["books"] = {k: {"home": round(float(r["p_" + k]), 4), "away": round(1 - float(r["p_" + k]), 4)}
                              for k in C.BOOKS if "p_" + k in r and pd.notna(r["p_" + k])}
                g["pregame"] = True

    # ---------------- history: predictions and daily ratings
    rows = [{"date": day_s, "run_at": now.strftime("%Y-%m-%d %H:%M"), "game_id": g["game_id"],
             "home": g["home"]["abbr"], "away": g["away"]["abbr"], "p_model": g["model"]["home"], "model": "ensemble",
             **{f"p_{k}": g["books"].get(k, {}).get("home") for k in C.BOOKS}} for g in out_games
            if g.get("state") in (None, "pre")]
    if rows:
        old = pd.read_csv(pred_path, dtype={"game_id": str}) if os.path.exists(pred_path) else pd.DataFrame()
        pd.concat([old, pd.DataFrame(rows)], ignore_index=True).to_csv(pred_path, index=False)
    record = track_record(pred_path, games)
    try:
        record = season_record(record, pred_path, games, elo_hist, box, rating, fallback, ens)
    except Exception as e:
        WARN.append(f"season record: {e}")
    results = recent_results(pred_path, games, names_by_tri(games, today))
    json.dump({"days": results}, open(os.path.join(SITE_DATA, "results.json"), "w"), default=_j)
    json.dump({"updated": now.strftime("%Y-%m-%d %H:%M %Z"), "season": C.SEASON,
               "teams": team_table(games, elo, elo_hist, names_by_tri(games, today))},
              open(os.path.join(SITE_DATA, "teams.json"), "w"), default=_j)

    rd_path = os.path.join(ROOT, "data", "ratings_daily.csv")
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
            "sources": {"hustle": hustle is not None, "matchup": matchup is not None}, "odds_remaining": remaining,
            "record": record, "warnings": WARN}
    json.dump({**meta, "games": out_games}, open(os.path.join(SITE_DATA, "today.json"), "w"), indent=1, default=_j)
    json.dump({**meta, "players": players}, open(os.path.join(SITE_DATA, "ratings.json"), "w"), default=_j)
    log(f"wrote {len(out_games)} games, {len(players)} players; warnings: {len(WARN)}")
    for w in WARN:
        log("WARN", w)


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


def track_record(pred_path, games):
    """Season record of the last pre-game prediction for each finished game."""
    if not os.path.exists(pred_path):
        return None
    p = pd.read_csv(pred_path, dtype={"game_id": str}).sort_values("run_at").drop_duplicates("game_id", keep="last")
    res = games[["game_id", "home_pts", "away_pts"]]
    m = p.merge(res, on="game_id")
    if m.empty:
        return {"games": 0}
    win = (m.home_pts > m.away_pts).astype(int)
    out = {"games": int(len(m)), "since": str(m.date.min()),
           "model_correct": int(((m.p_model > 0.5).astype(int) == win).sum()),
           "model_logloss": round(float(-np.mean(win * np.log(m.p_model) + (1 - win) * np.log(1 - m.p_model))), 3)}
    if "p_draftkings" in m and m.p_draftkings.notna().any():
        d = m[m.p_draftkings.notna()]
        w2 = (d.home_pts > d.away_pts).astype(int)
        out.update(dk_games=int(len(d)), dk_correct=int(((d.p_draftkings > 0.5).astype(int) == w2).sum()),
                   model_correct_same=int(((d.p_model > 0.5).astype(int) == w2).sum()))
    return out


def season_record(live, pred_path, games, elo_hist, box, rating, fallback, ens):
    """Add a whole-season record: live picks where we logged one, plus a backtest for earlier finished games.

    Backtested games use today's player ratings with each game's actual starters and bench (5+ minutes)
    from the box score, pre-game Elo and back-to-backs, so they know things that weren't known on game day."""
    live = dict(live or {"games": 0})
    logged = set()
    if os.path.exists(pred_path):
        logged = set(pd.read_csv(pred_path, dtype={"game_id": str}).game_id)
    pre = {(str(d)[:10], t): e for d, t, e, _ in elo_hist}
    by_id = {b["game_id"]: b for b in box}
    g = games.sort_values(["date", "game_id"])
    last, n, correct, ll = {}, 0, 0, 0.0
    for r in g.itertuples():
        d = pd.Timestamp(r.date)
        hb2b = int(r.home in last and (d - last[r.home]).days == 1)
        ab2b = int(r.away in last and (d - last[r.away]).days == 1)
        last[r.home] = last[r.away] = d
        b = by_id.get(r.game_id)
        if r.game_id in logged or b is None:
            continue
        def side(s):
            pl = s["players"]
            return ([rating.get(norm(x[0]), fallback) for x in pl if x[1]],
                    [rating.get(norm(x[0]), fallback) for x in pl if not x[1] and x[2] >= 300])
        hs, hb = side(b["H"])
        as_, ab_ = side(b["A"])
        ds = str(r.date)[:10]
        f = M.features(hs, as_, hb, ab_, pre.get((ds, r.home), 1500.0), pre.get((ds, r.away), 1500.0), hb2b, ab2b)
        p, _ = ens.predict(f)
        w = int(r.home_pts > r.away_pts)
        n += 1
        correct += int((p > 0.5) == w)
        ll += -(w * np.log(p) + (1 - w) * np.log(1 - p))
    live["backtest"] = {"games": n, "correct": correct, "logloss": round(float(ll / n), 3) if n else None}
    live["season_games"] = n + live.get("games", 0)
    live["season_correct"] = correct + live.get("model_correct", 0)
    return live


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
