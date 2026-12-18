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


def load_box_cache(path):
    if not os.path.exists(path):
        return []
    return [json.loads(l) for l in open(path) if l.strip()]


def update_box_cache(games, path, max_new=600):
    cache = load_box_cache(path)
    have = {b["game_id"] for b in cache}
    todo = games[~games.game_id.isin(have)]
    log(f"box scores: {len(have)} cached, {len(todo)} to fetch")
    with open(path, "a") as f:
        for i, r in enumerate(todo.head(max_new).itertuples()):
            try:
                b = F.box_score(r.game_id)
            except Exception as e:
                WARN.append(f"box {r.game_id}: {e}")
                continue
            b.update(game_id=r.game_id, date=r.date.strftime("%Y-%m-%d"))
            f.write(json.dumps(b) + "\n")
            cache.append(b)
            time.sleep(0.4)
            if i % 50 == 49:
                log(f"  {i + 1} box scores fetched")
    return cache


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

    # ---------------- schedule, results, Elo
    sched = cached("schedule", F.schedule, C.SEASON)
    sched["game_id"] = sched.game_id.astype(str).str.zfill(10)
    logs = [cached("gamelog_regular", F.game_log, C.SEASON, "Regular Season")]
    for st in ("PlayIn", "Playoffs"):
        if day.month in (4, 5, 6):
            try:
                logs.append(F.game_log(C.SEASON, st))
            except Exception as e:
                WARN.append(f"gamelog {st}: {e}")
    glog = pd.concat(logs, ignore_index=True)
    glog["GAME_ID"] = glog.GAME_ID.astype(str).str.zfill(10)
    games = M.games_from_log(glog)
    games = games[games.date < day]                       # only games before the day being priced
    elo, _ = M.run_elo(json.load(open(os.path.join(ROOT, C.ELO_SEED))), games)
    team_games = pd.concat([games.home_id, games.away_id]).value_counts().to_dict()

    # ---------------- box scores (starters / minutes) for lineup projection
    box = update_box_cache(games, os.path.join(CACHE, f"box_{C.SEASON}.jsonl"))
    box = [b for b in box if b["date"] < day_s]

    # ---------------- player ratings
    adv = cached("nba_advanced", F.player_advanced, C.SEASON)
    hustle = cached("nba_hustle", F.player_hustle, C.SEASON)
    zones = cached("nba_opp_zones", F.player_opp_zones, C.SEASON)
    pp = cached("bbref_per_poss", F.bbref_per_poss, C.BBREF_YEAR)
    ab = cached("bbref_advanced", F.bbref_advanced, C.BBREF_YEAR)
    inputs = M.build_inputs(adv, hustle, zones, pp, ab, team_games)
    unmatched = inputs[~inputs.bbref_matched & (inputs["min"] >= 100)]
    if len(unmatched):
        WARN.append("no Basketball-Reference match (100+ min): " + ", ".join(unmatched.name.head(15)))
    prior = pd.read_csv(os.path.join(ROOT, C.PRIOR_FILE))
    R = M.shrink(M.raptor_estimates(inputs), prior)
    rating = dict(zip(R.pid, R.total))
    for r in prior.itertuples():               # players with no minutes yet this season keep last season's rating
        rating.setdefault(r.pid, r.off_shr + r.def_shr)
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
    today = sched[sched.date_et == day_s].sort_values(["time_utc", "game_id"])
    played_dates = {}
    for r in sched.itertuples():
        for t in (r.home_id, r.away_id):
            played_dates.setdefault(t, set()).add(r.date_et)
    yesterday = (day - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    out_games = []
    for g in today.itertuples():
        sides = {}
        for side, tid, tri, city, nm in (("home", g.home_id, g.home, g.home_city, g.home_name),
                                         ("away", g.away_id, g.away, g.away_city, g.away_name)):
            team_inj = inj[inj.team.fillna("").str.endswith(nm)]
            st_, bn_, info = M.project_lineup(box, tid, set())
            known = {norm(v["name"]): pid for pid, v in info.items()}
            out_rows, out_pids = [], set()
            for r in team_inj.itertuples():
                status = str(r.status or "")
                pid = known.get(r.key)
                is_out = status.lower().startswith("out")
                if is_out and pid:
                    out_pids.add(pid)
                out_rows.append({"name": r.name, "status": status, "detail": r.detail, "pid": pid})
            starters, bench, info = M.project_lineup(box, tid, out_pids)
            rate = lambda pid: round(float(rating.get(pid, fallback)), 2)
            gtd = {o["pid"] for o in out_rows if o["pid"] and not o["status"].lower().startswith("out")}
            def pl(pid):
                return {"pid": int(pid), "name": info[pid]["name"], "pos": info[pid]["pos"], "rating": rate(pid),
                        "rated": pid in rating, "questionable": pid in gtd}
            sides[side] = {"id": int(tid), "abbr": tri, "city": city, "name": nm,
                           "b2b": int(yesterday in played_dates.get(tid, set())),
                           "info": M.team_summary(games, tid, elo),
                           "starters": [pl(p) for p in starters], "bench": [pl(p) for p in bench],
                           "injuries": [{k: v for k, v in o.items() if k != "pid"} for o in out_rows]}
        h, a = sides["home"], sides["away"]
        f = M.features([p["rating"] for p in h["starters"]], [p["rating"] for p in a["starters"]],
                       [p["rating"] for p in h["bench"]], [p["rating"] for p in a["bench"]],
                       elo.get(g.home_id, 1500.0), elo.get(g.away_id, 1500.0), h["b2b"], a["b2b"])
        p_home, contrib = M.win_prob(f)
        books = M.book_probs(odds_json, g.home_name, g.away_name, C.BOOKS, g.time_utc)
        out_games.append({"game_id": g.game_id, "time_utc": g.time_utc, "arena": g.arena, "city": g.arena_city,
                          "label": g.label, "status": g.status, "home": h, "away": a,
                          "model": {"home": round(p_home, 4), "away": round(1 - p_home, 4)},
                          "features": {k: round(float(v), 3) for k, v in f.items()},
                          "contrib": {k: round(float(v), 3) for k, v in contrib.items()},
                          "books": books})

    # ---------------- history: predictions and daily ratings
    pred_path = os.path.join(ROOT, "data", "predictions.csv")
    rows = [{"date": day_s, "run_at": now.strftime("%Y-%m-%d %H:%M"), "game_id": g["game_id"],
             "home": g["home"]["abbr"], "away": g["away"]["abbr"], "p_model": g["model"]["home"],
             **{f"p_{k}": g["books"].get(k, {}).get("home") for k in C.BOOKS}} for g in out_games]
    if rows:
        old = pd.read_csv(pred_path, dtype={"game_id": str}) if os.path.exists(pred_path) else pd.DataFrame()
        pd.concat([old, pd.DataFrame(rows)], ignore_index=True).to_csv(pred_path, index=False)
    record = track_record(pred_path, games)

    rd_path = os.path.join(ROOT, "data", "ratings_daily.csv")
    rd_old = pd.read_csv(rd_path) if os.path.exists(rd_path) else pd.DataFrame(columns=["date", "pid", "total"])
    rd_old = rd_old[rd_old.date != day_s]
    prev = rd_old[rd_old.date == rd_old.date.max()].set_index("pid").total if len(rd_old) else pd.Series(dtype=float)
    today_r = R[R["min"] > 0][["pid", "total"]].assign(date=day_s)[["date", "pid", "total"]].round(3)
    pd.concat([rd_old, today_r], ignore_index=True).to_csv(rd_path, index=False)
    hist = pd.concat([rd_old, today_r]).sort_values("date")
    spark = hist.groupby("pid").total.apply(lambda s: [round(x, 2) for x in s.tail(30)]).to_dict()

    players = []
    for r in R.sort_values("total", ascending=False).to_dict("records"):
        if not r["min"] or r["min"] <= 0:
            continue
        pid = r["pid"]
        players.append({"pid": int(pid), "name": r["name"], "team": r["team"], "gp": int(r["gp"]), "min": int(r["min"]),
                        "off": round(r["off"], 2), "def": round(r["def"], 2), "total": round(r["total"], 2),
                        "off_est": round(r["off_c"], 2), "def_est": round(r["def_c"], 2),
                        "prior": round(r["prior_off"] + r["prior_def"], 2), "has_prior": bool(r["has_prior"]),
                        "change": round(r["total"] - prev[pid], 2) if pid in prev.index else None,
                        "spark": spark.get(pid, [])})

    meta = {"date": day_s, "updated": now.strftime("%Y-%m-%d %H:%M %Z"), "season": C.SEASON,
            "games_played": int(len(games)), "books": C.BOOKS, "odds_remaining": remaining,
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
    out = {"games": int(len(m)), "model_correct": int(((m.p_model > 0.5).astype(int) == win).sum()),
           "model_logloss": round(float(-np.mean(win * np.log(m.p_model) + (1 - win) * np.log(1 - m.p_model))), 3)}
    if "p_draftkings" in m and m.p_draftkings.notna().any():
        d = m[m.p_draftkings.notna()]
        w2 = (d.home_pts > d.away_pts).astype(int)
        out.update(dk_games=int(len(d)), dk_correct=int(((d.p_draftkings > 0.5).astype(int) == w2).sum()),
                   model_correct_same=int(((d.p_model > 0.5).astype(int) == w2).sum()))
    return out


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
