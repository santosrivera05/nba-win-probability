"""Pure computation: RAPTOR estimates, shrinkage, Elo, lineups, game features and win probability."""
import math
import numpy as np
import pandas as pd
from . import config as C
from .names import norm
from .fetch import ZONES


# ------------------------------------------------------------------ RAPTOR
def _num(s):
    return pd.to_numeric(s, errors="coerce")


def _pick(df, *names):
    for n in names:
        if n in df.columns:
            return _num(df[n])
    return pd.Series(np.nan, index=df.index)


def build_inputs(adv, hustle, zones, per_poss, advanced_bb, team_games):
    """One row per NBA player id with every formula input.

    adv: stats.nba.com advanced totals (PLAYER_ID, PLAYER_NAME, TEAM_ID, TEAM_ABBREVIATION, GP, MIN, POSS)
    hustle: stats.nba.com hustle totals; zones: opponent FGM/FGA by zone while on court
    per_poss / advanced_bb: basketball-reference per-100 and advanced tables
    team_games: {team_id: games played so far}
    """
    p = adv[["PLAYER_ID", "PLAYER_NAME", "TEAM_ID", "TEAM_ABBREVIATION", "GP", "MIN", "POSS"]].copy()
    p.columns = ["pid", "name", "team_id", "team", "gp", "min", "poss"]
    p[["min", "poss", "gp"]] = p[["min", "poss", "gp"]].apply(_num)

    h = hustle.rename(columns=str.upper)
    h = pd.DataFrame({"pid": h["PLAYER_ID"], "charges_tot": _pick(h, "CHARGES_DRAWN"),
                      "contested_tot": _pick(h, "CONTESTED_SHOTS"), "dbox_tot": _pick(h, "DEF_BOXOUTS")})
    p = p.merge(h, on="pid", how="left")
    per100 = 100 / p.poss.where(p.poss > 0)
    p["charges"] = p.charges_tot * per100
    p["contested"] = p.contested_tot * per100
    p["def_box_outs"] = p.dbox_tot * per100

    # adj_fg_pct: opponent makes in each zone weighted by 0.5 / league FG% in that zone, over opponent attempts
    z = zones.copy()
    num, den = 0, 0
    for zn in ZONES:
        fgm, fga = _num(z[zn + "|FGM"]).fillna(0), _num(z[zn + "|FGA"]).fillna(0)
        lg = fgm.sum() / fga.sum() if fga.sum() else 0.5
        num = num + fgm * (0.5 / lg)
        den = den + fga
    z["adj_fg_pct"] = (num / den.where(den > 0))
    p = p.merge(z[["PLAYER_ID", "adj_fg_pct"]].rename(columns={"PLAYER_ID": "pid"}), on="pid", how="left")

    # basketball-reference, joined on normalised name
    bb = per_poss.copy()
    bb["key"] = bb.player.map(norm)
    fga, fg, fg3, fg3a = (_pick(bb, "fga_per_poss"), _pick(bb, "fg_per_poss"), _pick(bb, "fg3_per_poss"),
                          _pick(bb, "fg3a_per_poss"))
    bbx = pd.DataFrame({"key": bb.key,
                        "2pa": _pick(bb, "fg2a_per_poss").fillna(fga - fg3a), "3pa": fg3a,
                        "efg": (fg + 0.5 * fg3) / fga.where(fga > 0),
                        "tov": _pick(bb, "tov_per_poss"), "pts": _pick(bb, "pts_per_poss"),
                        "fta": _pick(bb, "fta_per_poss"), "orb": _pick(bb, "orb_per_poss"),
                        "ast": _pick(bb, "ast_per_poss"), "drb": _pick(bb, "drb_per_poss"),
                        "stl": _pick(bb, "stl_per_poss"),
                        "ortg": _pick(bb, "off_rtg", "ortg"), "drtg": _pick(bb, "def_rtg", "drtg")})
    ad = advanced_bb.copy()
    ad["key"] = ad.player.map(norm)
    adx = pd.DataFrame({"key": ad.key, "dws": _pick(ad, "dws"), "dbpm": _pick(ad, "dbpm"), "bpm": _pick(ad, "bpm")})
    bbx = bbx.drop_duplicates("key").merge(adx.drop_duplicates("key"), on="key", how="outer")
    p["key"] = p.name.map(norm)
    p = p.merge(bbx, on="key", how="left")

    # dws is a season total: scale to a full-season pace
    tg = p.team_id.map(team_games).astype(float)
    p["dws_raw"] = p.dws
    p["dws"] = p.dws * C.FULL_SEASON_GAMES / tg.where(tg > 0)
    p["bbref_matched"] = p.bpm.notna()
    return p


def raptor_estimates(p):
    """Apply Santos's offense/defense formulas. Missing inputs get the minutes-weighted league mean."""
    p = p.copy()
    w = p["min"].fillna(0)
    for col in list(C.OFF)[1:] + list(C.DEF)[1:]:
        v = p[col]
        ok = v.notna() & (w > 0)
        fill = np.average(v[ok], weights=w[ok]) if ok.any() else 0
        p[col + "_filled"] = v.isna()
        p[col] = v.fillna(fill)
    p["off_raw"] = C.OFF["const"] + sum(C.OFF[k] * p[k] for k in list(C.OFF)[1:])
    p["def_raw"] = C.DEF["const"] + sum(C.DEF[k] * p[k] for k in list(C.DEF)[1:])
    p[["off_raw", "def_raw"]] = p[["off_raw", "def_raw"]].clip(-15, 15)
    # re-centre each half to a minutes-weighted league mean of 0 (raptor_shrinkage.R does this for estimated seasons)
    for side in ("off", "def"):
        m = np.average(p[side + "_raw"], weights=w) if w.sum() else 0
        p[side + "_c"] = p[side + "_raw"] - m
    return p


def shrink(p, prior):
    """In-season shrinkage toward last season's shrunk rating (k 980 / 1450)."""
    p = p.merge(prior[["pid", "off_shr", "def_shr"]].rename(columns={"off_shr": "prior_off", "def_shr": "prior_def"}),
                on="pid", how="left")
    p["has_prior"] = p.prior_off.notna()
    p["prior_off"] = p.prior_off.fillna(C.NEW_PLAYER_PRIOR["off"])
    p["prior_def"] = p.prior_def.fillna(C.NEW_PLAYER_PRIOR["def"])
    m = p["min"].fillna(0)
    p["w_off"] = m / (m + C.K_OFF)
    p["w_def"] = m / (m + C.K_DEF)
    p["off"] = p.w_off * p.off_c + (1 - p.w_off) * p.prior_off
    p["def"] = p.w_def * p.def_c + (1 - p.w_def) * p.prior_def
    p["total"] = p["off"] + p["def"]
    return p


# ------------------------------------------------------------------ Elo (noG)
def _expected(r0, ropp, home):
    if home:
        return round(1 / (1 + 10 ** ((ropp - (r0 + C.ELO_HOME_ADV)) / 400)), 2)
    return round(1 / (1 + 10 ** (((ropp + C.ELO_HOME_ADV) - r0) / 400)), 2)


def games_from_log(log):
    """Team game log (two rows per game) -> one row per finished game."""
    t = log.copy()
    t["home"] = t.MATCHUP.str.contains(" vs. ")
    h = t[t.home].set_index("GAME_ID")
    a = t[~t.home].set_index("GAME_ID")
    g = h[["GAME_DATE", "TEAM_ID", "TEAM_ABBREVIATION", "PTS"]].rename(
        columns={"GAME_DATE": "date", "TEAM_ID": "home_id", "TEAM_ABBREVIATION": "home", "PTS": "home_pts"}).join(
        a[["TEAM_ID", "TEAM_ABBREVIATION", "PTS"]].rename(
            columns={"TEAM_ID": "away_id", "TEAM_ABBREVIATION": "away", "PTS": "away_pts"}), how="inner")
    g = g.reset_index().rename(columns={"GAME_ID": "game_id"})
    g["date"] = pd.to_datetime(g.date)
    return g.sort_values(["date", "game_id"]).reset_index(drop=True)


def run_elo(seed, games):
    """Start from last season's final Elo, regress 25% to 1500, then play this season's games."""
    elo = {int(k): round((1 - C.ELO_REGRESS) * v + C.ELO_REGRESS * 1500, 2) for k, v in seed["elo"].items()}
    hist = []
    for r in games.itertuples():
        rh, ra = elo.setdefault(r.home_id, 1500.0), elo.setdefault(r.away_id, 1500.0)
        wh = int(r.home_pts > r.away_pts)
        elo[r.home_id] = round(rh + C.ELO_K * (wh - _expected(rh, ra, True)), 2)
        elo[r.away_id] = round(ra + C.ELO_K * ((1 - wh) - _expected(ra, rh, False)), 2)
        hist.append((r.game_id, rh, ra))
    return elo, hist


def team_summary(games, team_id, elo):
    g = games[(games.home_id == team_id) | (games.away_id == team_id)].sort_values("date")
    won = np.where(g.home_id == team_id, g.home_pts > g.away_pts, g.away_pts > g.home_pts)
    pf = np.where(g.home_id == team_id, g.home_pts, g.away_pts)
    pa = np.where(g.home_id == team_id, g.away_pts, g.home_pts)
    home = (g.home_id == team_id).values
    streak = ""
    if len(won):
        last, n = won[-1], 0
        for x in won[::-1]:
            if x != last:
                break
            n += 1
        streak = ("W" if last else "L") + str(n)
    l10 = won[-10:]
    return {"w": int(won.sum()), "l": int(len(won) - won.sum()),
            "l10": f"{int(l10.sum())}-{int(len(l10) - l10.sum())}", "streak": streak,
            "home_rec": f"{int(won[home].sum())}-{int((~won[home]).sum())}",
            "away_rec": f"{int(won[~home].sum())}-{int((~won[~home]).sum())}",
            "ppg": round(float(pf.mean()), 1) if len(pf) else None,
            "oppg": round(float(pa.mean()), 1) if len(pa) else None,
            "elo": round(elo.get(team_id, 1500.0), 1),
            "last_date": g.date.iloc[-1].strftime("%Y-%m-%d") if len(g) else None}


# ------------------------------------------------------------------ lineups
def project_lineup(box_cache, team_id, out_pids):
    """Starters = last game's starters minus players ruled out (replaced by the next-most-used player);
    bench = non-starters with >= 5 min in >= 3 of the team's last 5 games, minus players ruled out."""
    games = [b for b in box_cache if b["H"]["team_id"] == team_id or b["A"]["team_id"] == team_id]
    games.sort(key=lambda b: (b["date"], b["game_id"]))
    games = games[-C.BENCH_LOOKBACK:]
    if not games:
        return [], [], {}
    sides = [b["H"] if b["H"]["team_id"] == team_id else b["A"] for b in games]
    info, mins, played = {}, {}, {}
    for s in sides:
        for pid, name, starter, sec, pos in s["players"]:
            info[pid] = {"name": name, "pos": pos or info.get(pid, {}).get("pos", "")}
            mins[pid] = mins.get(pid, 0) + sec / 60
            if sec / 60 >= C.BENCH_MIN_MINUTES:
                played[pid] = played.get(pid, 0) + 1
    last = sides[-1]
    starters = [pid for pid, _, st, _, _ in last["players"] if st and pid not in out_pids]
    pool = sorted([pid for pid in mins if pid not in starters and pid not in out_pids], key=lambda x: -mins[x])
    while len(starters) < 5 and pool:
        starters.append(pool.pop(0))
    bench = [pid for pid in pool if played.get(pid, 0) >= C.BENCH_MIN_GAMES]
    return starters, bench, info


def _agg(vals, prefix):
    v = np.sort(np.array(vals, dtype=float))[::-1]
    if len(v) == 0:
        return {f"{prefix} {k}": 0.0 for k in ["Mean", "Max", "Min", "Std", "Top2", "Bottom2"]}
    return {f"{prefix} Mean": v.mean(), f"{prefix} Max": v[0], f"{prefix} Min": v[-1], f"{prefix} Std": v.std(ddof=0),
            f"{prefix} Top2": v[:2].mean(), f"{prefix} Bottom2": v[-2:].mean()}


def features(home_r, away_r, home_bench_r, away_bench_r, elo_h, elo_a, hb2b, ab2b):
    H = {**_agg(home_r, "Starters"), **_agg(home_bench_r, "Bench")}
    A = {**_agg(away_r, "Starters"), **_agg(away_bench_r, "Bench")}
    f = {"AB2B": ab2b, "HB2B": hb2b, "Elo Diff noG": elo_h - elo_a}
    for k in C.COEF:
        if k.startswith(("Starters", "Bench")):
            base = k.replace(" rtg Diff", "").replace(" Diff", "")
            f[k] = H[base] - A[base]
    return f


def win_prob(f):
    z = C.INTERCEPT + sum(C.COEF[k] * f[k] for k in C.COEF)
    return 1 / (1 + math.exp(-z)), {k: C.COEF[k] * f[k] for k in C.COEF}


# ------------------------------------------------------------------ odds
def american_to_prob(o):
    o = float(o)
    return 100 / (o + 100) if o > 0 else -o / (-o + 100)


def book_probs(odds_json, home_name, away_name, books, date_utc=None):
    """No-vig home/away probability per book for one game. Teams are matched on nickname ("Celtics")."""
    out = {}
    for ev in odds_json:
        if not (str(ev.get("home_team", "")).endswith(home_name) and str(ev.get("away_team", "")).endswith(away_name)):
            continue
        if date_utc and ev.get("commence_time") and abs(
                (pd.Timestamp(ev["commence_time"]) - pd.Timestamp(date_utc)).total_seconds()) > 18 * 3600:
            continue
        home_full, away_full = ev["home_team"], ev["away_team"]
        for bk in ev.get("bookmakers", []):
            if bk["key"] not in books:
                continue
            for m in bk.get("markets", []):
                if m["key"] != "h2h":
                    continue
                price = {o["name"]: o["price"] for o in m["outcomes"]}
                if home_full in price and away_full in price:
                    ph, pa = american_to_prob(price[home_full]), american_to_prob(price[away_full])
                    out[bk["key"]] = {"home": round(ph / (ph + pa), 4), "away": round(pa / (ph + pa), 4),
                                      "ml_home": price[home_full], "ml_away": price[away_full],
                                      "updated": bk.get("last_update")}
    return out
