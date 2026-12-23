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


def build_inputs(per_poss, advanced_bb, totals_bb, hustle, zones, team_games):
    """One row per player (keyed by normalised name) with every formula input.

    per_poss / advanced_bb / totals_bb: Basketball-Reference season tables
    hustle, zones: stats.nba.com hustle totals and opponent FGM/FGA by zone while on court (may be None)
    team_games: {tricode: games played so far}
    """
    from .teams import from_bbref
    pp = per_poss.copy()
    pp["key"] = pp.player.map(norm)
    tot = totals_bb.copy()
    tot["key"] = tot.player.map(norm)
    ad = advanced_bb.copy()
    ad["key"] = ad.player.map(norm)

    fga, fg, fg3, fg3a = (_pick(pp, "fga_per_poss"), _pick(pp, "fg_per_poss"), _pick(pp, "fg3_per_poss"),
                          _pick(pp, "fg3a_per_poss"))
    p = pd.DataFrame({"key": pp.key, "name": pp.player, "team": pp.current_team.map(from_bbref),
                      "gp": _pick(pp, "games", "g"), "min": _pick(pp, "mp"),
                      "2pa": _pick(pp, "fg2a_per_poss").fillna(fga - fg3a), "3pa": fg3a,
                      "efg": (fg + 0.5 * fg3) / fga.where(fga > 0),
                      "tov": _pick(pp, "tov_per_poss"), "pts100": _pick(pp, "pts_per_poss"), "pts": _pick(pp, "pts_per_poss"),
                      "fta": _pick(pp, "fta_per_poss"), "orb": _pick(pp, "orb_per_poss"),
                      "ast": _pick(pp, "ast_per_poss"), "drb": _pick(pp, "drb_per_poss"),
                      "stl": _pick(pp, "stl_per_poss"),
                      "ortg": _pick(pp, "off_rtg", "ortg"), "drtg": _pick(pp, "def_rtg", "drtg")}).drop_duplicates("key")
    p = p.merge(pd.DataFrame({"key": ad.key, "dws": _pick(ad, "dws"), "dbpm": _pick(ad, "dbpm"),
                              "ows": _pick(ad, "ows"), "obpm": _pick(ad, "obpm"), "bpm": _pick(ad, "bpm"),
                              "usg": _pick(ad, "usg_pct"), "ts": _pick(ad, "ts_pct"), "per": _pick(ad, "per")})
                .drop_duplicates("key"), on="key", how="left")
    p = p.merge(pd.DataFrame({"key": tot.key, "pts_tot": _pick(tot, "pts"), "min_tot": _pick(tot, "mp"),
                              "gs": _pick(tot, "games_started", "gs"), "trb_tot": _pick(tot, "trb"),
                              "ast_tot": _pick(tot, "ast"), "stl_tot": _pick(tot, "stl"), "blk_tot": _pick(tot, "blk"),
                              "tov_tot": _pick(tot, "tov"), "fg_pct": _pick(tot, "fg_pct"),
                              "fg3_pct": _pick(tot, "fg3_pct"), "ft_pct": _pick(tot, "ft_pct"),
                              "age": _pick(tot, "age"), "pos": tot.get("pos")})
                .drop_duplicates("key"), on="key", how="left")
    p["min"] = p["min"].fillna(p.min_tot)
    # possessions: season points / points per 100 possessions; fall back to minutes x league pace
    p["poss"] = (100 * p.pts_tot / p.pts100.where(p.pts100 > 0)).fillna(p["min"] * 2.07)

    if hustle is not None and len(hustle):
        h = hustle.rename(columns=str.upper)
        h = pd.DataFrame({"key": h["PLAYER_NAME"].map(norm), "charges_tot": _pick(h, "CHARGES_DRAWN"),
                          "contested_tot": _pick(h, "CONTESTED_SHOTS"), "dbox_tot": _pick(h, "DEF_BOXOUTS")})
        p = p.merge(h.drop_duplicates("key"), on="key", how="left")
    else:
        p[["charges_tot", "contested_tot", "dbox_tot"]] = np.nan
    per100 = 100 / p.poss.where(p.poss > 0)
    p["charges"] = p.charges_tot * per100
    p["contested"] = p.contested_tot * per100
    p["def_box_outs"] = p.dbox_tot * per100

    # adj_fg_pct: opponent makes in each zone weighted by 0.5 / league FG% in that zone, over opponent attempts
    if zones is not None and len(zones):
        z = zones.copy()
        num, den = 0, 0
        for zn in ZONES:
            zm, za = _num(z[zn + "|FGM"]).fillna(0), _num(z[zn + "|FGA"]).fillna(0)
            lg = zm.sum() / za.sum() if za.sum() else 0.5
            num = num + zm * (0.5 / lg)
            den = den + za
        z["adj_fg_pct"] = num / den.where(den > 0)
        z["key"] = z.PLAYER_NAME.map(norm)
        p = p.merge(z[["key", "adj_fg_pct"]].drop_duplicates("key"), on="key", how="left")
    else:
        p["adj_fg_pct"] = np.nan

    # dws is a season total: scale to a full-season pace
    tg = p.team.map(team_games).astype(float)
    tg = tg.fillna(float(np.median(list(team_games.values()))) if team_games else np.nan)
    for col in ("dws", "ows"):
        p[col + "_raw"] = p[col]
        p[col] = p[col] * C.FULL_SEASON_GAMES / tg.where(tg > 0)
    return p


# Typical 2017-22 values (minutes-weighted), used only if a source has never returned data
TYPICAL = {"charges": 0.11, "contested": 11.9, "def_box_outs": 3.0, "adj_fg_pct": 0.5}


def raptor_estimates(p):
    """Apply Santos's offense/defense formulas. Missing inputs get the minutes-weighted league mean."""
    p = p.copy()
    w = p["min"].fillna(0)
    for col in list(C.OFF)[1:] + list(C.DEF)[1:]:
        v = p[col]
        ok = v.notna() & (w > 0)
        fill = np.average(v[ok], weights=w[ok]) if ok.any() else TYPICAL.get(col, 0)
        p[col + "_filled"] = v.isna()
        p[col] = v.fillna(fill)
    p["off_raw"] = C.OFF["const"] + sum(C.OFF[k] * p[k] for k in list(C.OFF)[1:])
    p["def_raw"] = C.DEF["const"] + sum(C.DEF[k] * p[k] for k in list(C.DEF)[1:])
    # re-centre each half to a minutes-weighted league mean of 0 (raptor_shrinkage.R does this for estimated
    # seasons), then cap tiny-sample outliers
    for side in ("off", "def"):
        m = np.average(p[side + "_raw"], weights=w) if w.sum() else 0
        p[side + "_c"] = (p[side + "_raw"] - m).clip(-15, 15)
    return p


def _age_shift(age, side):
    """Expected change from last season for a player of this age (C.PRIOR_AGE_SHIFT); unknown age -> 0."""
    out = pd.Series(0.0, index=age.index)
    for upper, shift in reversed(C.PRIOR_AGE_SHIFT[side]):
        out[age <= upper] = shift
    return out.where(age.notna(), 0.0)


def shrink(p, prior):
    """In-season shrinkage toward last season's shrunk rating, moved for age and team changes (C.K_OFF / C.K_DEF)."""
    pr = prior.assign(key=prior.name.map(norm)).drop_duplicates("key")
    if "team" not in pr.columns:
        pr["team"] = np.nan
    p = p.merge(pr[["key", "off_shr", "def_shr", "team"]].rename(
        columns={"off_shr": "prior_off", "def_shr": "prior_def", "team": "prior_team"}), on="key", how="left")
    p["has_prior"] = p.prior_off.notna()
    changed = p.has_prior & p.prior_team.notna() & p.team.notna() & (p.team != p.prior_team)
    p["changed_team"] = changed
    for side in ("off", "def"):
        shift = _age_shift(p.age, side) + changed * C.PRIOR_TEAM_CHANGE_SHIFT[side]
        p["prior_" + side] = p["prior_" + side] + shift.where(p.has_prior, 0.0)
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


def run_elo(seed, games):
    """Start from last season's final Elo, regress 25% to 1500, then play this season's games."""
    from .teams import NBA_ID
    tri = {v: k for k, v in NBA_ID.items()}
    elo = {tri[int(k)]: round((1 - C.ELO_REGRESS) * v + C.ELO_REGRESS * 1500, 2) for k, v in seed["elo"].items()}
    hist = []
    for r in games.itertuples():
        rh, ra = elo.setdefault(r.home, 1500.0), elo.setdefault(r.away, 1500.0)
        wh = int(r.home_pts > r.away_pts)
        elo[r.home] = round(rh + C.ELO_K * (wh - _expected(rh, ra, True)), 2)
        elo[r.away] = round(ra + C.ELO_K * ((1 - wh) - _expected(ra, rh, False)), 2)
        hist.append((r.date, r.home, rh, elo[r.home]))
        hist.append((r.date, r.away, ra, elo[r.away]))
    return elo, hist


def team_summary(games, team, elo):
    g = games[(games.home == team) | (games.away == team)].sort_values("date")
    won = np.where(g.home == team, g.home_pts > g.away_pts, g.away_pts > g.home_pts)
    pf = np.where(g.home == team, g.home_pts, g.away_pts)
    pa = np.where(g.home == team, g.away_pts, g.home_pts)
    home = (g.home == team).values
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
            "elo": round(elo.get(team, 1500.0), 1),
            "last_date": g.date.iloc[-1].strftime("%Y-%m-%d") if len(g) else None}


# ------------------------------------------------------------------ lineups
def project_lineup(box_cache, team, out_keys):
    """Starters = last game's starters minus players ruled out (replaced by the next-most-used player);
    bench = non-starters with >= 5 min in >= 3 of the team's last 5 games, minus players ruled out."""
    games = [b for b in box_cache if b["H"]["tri"] == team or b["A"]["tri"] == team]
    games.sort(key=lambda b: (b["date"], b["game_id"]))
    games = games[-C.BENCH_LOOKBACK:]
    if not games:
        return [], [], {}
    sides = [b["H"] if b["H"]["tri"] == team else b["A"] for b in games]
    info, mins, played = {}, {}, {}
    for s in sides:
        for name, starter, sec, pos in s["players"]:
            k = norm(name)
            info[k] = {"name": name, "pos": pos or info.get(k, {}).get("pos", "")}
            mins[k] = mins.get(k, 0) + sec / 60
            if sec / 60 >= C.BENCH_MIN_MINUTES:
                played[k] = played.get(k, 0) + 1
    last = sides[-1]
    starters = [norm(n) for n, st, _, _ in last["players"] if st and norm(n) not in out_keys]
    pool = sorted([k for k in mins if k not in starters and k not in out_keys], key=lambda x: -mins[x])
    while len(starters) < 5 and pool:
        starters.append(pool.pop(0))
    bench = [k for k in pool if played.get(k, 0) >= C.BENCH_MIN_GAMES]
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
    for k in H:
        f[k + (" Diff" if "Std" in k else " rtg Diff")] = H[k] - A[k]
    return f


class Ensemble:
    """Average of the logistic regression and XGBoost home-win probabilities.

    The XGBoost model is evaluated straight from its saved JSON (same result as xgboost's predict to 1e-6),
    so the runner doesn't need the xgboost library or OpenMP installed.
    """

    def __init__(self, root):
        import json, os
        self.lr = json.load(open(os.path.join(root, C.LOGREG_FILE)))
        learner = json.load(open(os.path.join(root, C.XGB_FILE)))["learner"]
        bs = float(str(learner["learner_model_param"]["base_score"]).strip("[]"))
        self.base_margin = math.log(bs / (1 - bs))
        self.trees = [(t["left_children"], t["right_children"], t["split_indices"],
                       [np.float32(v) for v in t["split_conditions"]])
                      for t in learner["gradient_booster"]["model"]["trees"]]

    def _xgb(self, x):
        x = np.asarray(x, dtype=np.float32)
        margin = self.base_margin
        for lc, rc, si, sc in self.trees:
            i = 0
            while lc[i] != -1:
                i = lc[i] if x[si[i]] < sc[i] else rc[i]
            margin += float(sc[i])
        return 1 / (1 + math.exp(-margin))

    def predict(self, f):
        x = [float(f[k]) for k in C.MODEL_FEATURES]
        z = self.lr["intercept"] + sum(self.lr["coef"][k] * v for k, v in zip(C.MODEL_FEATURES, x))
        p_lr = 1 / (1 + math.exp(-z))
        p_xgb = self._xgb(x)
        return (p_lr + p_xgb) / 2, {"logreg": round(p_lr, 4), "xgb": round(p_xgb, 4)}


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
