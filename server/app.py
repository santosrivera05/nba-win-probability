"""Hosted backend: serves the site's JSON and keeps it up to date on a schedule.

    uvicorn server.app:app --host 0.0.0.0 --port $PORT

Jobs (US Eastern), run one at a time by a single scheduler thread:
  - nightly rebuild at NIGHTLY_HOUR (default 5 AM): fresh Basketball-Reference stats, ratings, Elo, season record,
    and today's slate priced.
  - pricing every PRICING_EVERY_MIN (default 15) from PRICING_START_HOUR (default 10 AM) while any game is still
    to tip, plus one run about 5 minutes before each tip-off. Reuses that day's Basketball-Reference copy.
  - live scores every LIVE_EVERY_S (default 60 s) while a game is on: scores, clock, finals, and DraftKings'
    closing line from ESPN once a game starts. The model pick and line stay frozen at their pre-game values.
  - a rebuild after each NBA.com upload (hustle / matchup data, which NBA.com refuses to serve to cloud servers).

Env: DATA_DIR (persistent volume), UPLOAD_TOKEN (required for uploads and manual runs), ODDS_SOURCE (default espn),
ODDS_API_KEY (optional backup), ALLOWED_ORIGINS (comma list, default *), SCHEDULER=0 to turn the jobs off.
"""
import datetime as dt, io, json, os, shutil, threading, time, traceback
from zoneinfo import ZoneInfo

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.abspath(os.environ.setdefault("DATA_DIR", os.path.join(REPO, "var")))
NBA_DIR = os.path.join(DATA_DIR, "nba-upload")
os.environ.setdefault("NBA_LOCAL_DATA", NBA_DIR)
os.environ.setdefault("ODDS_SOURCE", "espn")
os.environ.setdefault("BBREF_MAX_AGE_H", "20")
os.environ.setdefault("NBA_STALE_HOURS", "72")

import pandas as pd                                          # noqa: E402
from fastapi import FastAPI, HTTPException, Request          # noqa: E402
from fastapi.middleware.cors import CORSMiddleware           # noqa: E402
from fastapi.responses import FileResponse, JSONResponse     # noqa: E402

from updater import config as C, fetch as F, main as U       # noqa: E402

ET = ZoneInfo("America/New_York")
SITE_DATA = os.path.join(DATA_DIR, "site", "data")
LIVE_PATH = os.path.join(DATA_DIR, "data", "live.json")
NIGHTLY_HOUR = int(os.environ.get("NIGHTLY_HOUR", "5"))
PRICING_START_HOUR = int(os.environ.get("PRICING_START_HOUR", "10"))
PRICING_EVERY_MIN = int(os.environ.get("PRICING_EVERY_MIN", "15"))
LIVE_EVERY_S = int(os.environ.get("LIVE_EVERY_S", "60"))
FILES = {"today", "results", "ratings", "teams"}
NBA_KINDS = {
    "hustle": ("nba_hustle_{}", ["PLAYER_ID", "PLAYER_NAME", "CONTESTED_SHOTS", "CHARGES_DRAWN"], None),
    "matchup": ("nba_matchup_{}", ["GAME_ID", "PLAYER_ID", "PLAYER_NAME", "MFGM", "MFGA", "MFG3M", "MFG3A"],
                ["GAME_ID", "PLAYER_ID"]),
}

STATUS = {"started": None, "jobs": {}, "last_error": None}
WAKE = threading.Event()          # set to run a rebuild now (after an upload or a manual request)
LOCK = threading.Lock()           # one writer at a time for today.json / live.json


def log(*a):
    print(dt.datetime.now(ET).strftime("%H:%M:%S"), *a, flush=True)


# ------------------------------------------------------------------ first start: seed the volume from the repo
def bootstrap():
    for sub in ("data", os.path.join("site", "data")):
        dst = os.path.join(DATA_DIR, sub)
        if not os.path.isdir(dst) or not os.listdir(dst):
            src = os.path.join(REPO, sub)
            log(f"seeding {dst} from {src}")
            shutil.copytree(src, dst, dirs_exist_ok=True)
    os.makedirs(NBA_DIR, exist_ok=True)


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, obj, **kw):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, default=U._j, **kw)
    os.replace(tmp, path)


# ------------------------------------------------------------------ live scores
def apply_live(today, live):
    """Overlay live scores, status and DraftKings' closing line onto today.json's games. Returns True if changed."""
    changed = False
    for g in today.get("games", []):
        lv = live.get(g["game_id"])
        if not lv:
            continue
        for k in ("state", "status"):
            if lv.get(k) and g.get(k) != lv[k]:
                g[k] = lv[k]
                changed = True
        for side in ("home", "away"):
            pts = lv.get(side + "_pts")
            if pts is not None and g[side].get("pts") != pts:
                g[side]["pts"] = pts
                changed = True
        if lv.get("state") and lv["state"] != "pre":
            g["pregame"] = True
            if lv.get("dk_close") is not None:
                q = lv["dk_close"]
                dk = {"home": round(q, 4), "away": round(1 - q, 4), "closing": True}
                if g.get("books", {}).get("draftkings") != dk:
                    g.setdefault("books", {})["draftkings"] = dk
                    changed = True
        if lv.get("state") == "post" and g["home"].get("pts") is not None and g["away"].get("pts") is not None:
            correct = (g["model"]["home"] >= 0.5) == (g["home"]["pts"] > g["away"]["pts"])
            if g.get("correct") != correct:
                g["correct"] = correct
                changed = True
    fin = [g for g in today.get("games", []) if g.get("correct") is not None]
    tally = {"final": len(fin), "correct": sum(g["correct"] for g in fin), "games": len(today.get("games", []))}
    if today.get("tonight") != tally:
        today["tonight"] = tally
        changed = True
    return changed


def live_tick():
    """Fetch ESPN's scoreboard for today's slate and update live.json + today.json. Returns True if a game is on."""
    path = os.path.join(SITE_DATA, "today.json")
    today = read_json(path)
    if not today or not today.get("games"):
        return False
    board = {g["game_id"]: g for g in F.espn_day(today["date"])}
    with LOCK:
        live = read_json(LIVE_PATH, {})
        live = {k: v for k, v in live.items() if k in board or v.get("date") == today["date"]}
        for gid, b in board.items():
            lv = live.setdefault(gid, {})
            started = b["state"] != "pre"
            lv.update(date=today["date"], state=b["state"], status=b["status"],
                      home_pts=b["home_pts"] if started else None, away_pts=b["away_pts"] if started else None)
            if b["state"] != "pre" and "dk_close" not in lv:
                try:
                    lv["dk_close"] = F.espn_dk_close(gid)
                except Exception as e:
                    log("dk close", gid, e)
        write_json(LIVE_PATH, live)
        today = read_json(path)
        if apply_live(today, live):
            today["live_updated"] = dt.datetime.now(ET).strftime("%Y-%m-%d %H:%M:%S %Z")
            write_json(path, today, indent=1)
    return any(b["state"] == "in" for b in board.values())


# ------------------------------------------------------------------ full runs
def full_run(kind, bbref_max_age_h=None):
    t0 = time.time()
    job = STATUS["jobs"].setdefault(kind, {})
    try:
        with LOCK:
            warns = U.run(bbref_max_age_h=bbref_max_age_h)
            path = os.path.join(SITE_DATA, "today.json")
            today = read_json(path)
            if today is not None:
                apply_live(today, read_json(LIVE_PATH, {}))
                write_json(path, today, indent=1)
        job.update(ok=True, warnings=warns)
    except Exception as e:
        traceback.print_exc()
        job.update(ok=False, error=repr(e))
        STATUS["last_error"] = {"job": kind, "error": repr(e), "at": dt.datetime.now(ET).isoformat()}
    job.update(at=dt.datetime.now(ET).isoformat(timespec="seconds"), seconds=round(time.time() - t0, 1))
    log(f"{kind} run done in {time.time() - t0:.0f}s")


def tips(today):
    out = []
    for g in (today or {}).get("games", []):
        try:
            out.append((g, dt.datetime.fromisoformat(g["time_utc"].replace("Z", "+00:00"))))
        except Exception:
            pass
    return out


def scheduler():
    last = {"nightly": None, "pricing": 0.0, "live": 0.0}
    tipped = set()
    while True:
        try:
            now = dt.datetime.now(ET)
            today = read_json(os.path.join(SITE_DATA, "today.json"), {})
            if WAKE.is_set():
                WAKE.clear()
                full_run("rebuild")
                last["pricing"] = time.time()
            elif now.hour == NIGHTLY_HOUR and last["nightly"] != now.date():
                full_run("nightly", bbref_max_age_h=0)
                last["nightly"] = now.date()
                last["pricing"] = time.time()
            else:
                t = tips(today)
                pre = [(g, tip) for g, tip in t if g.get("state") in (None, "pre")]
                stale_slate = today.get("date") != now.strftime("%Y-%m-%d") and now.hour >= PRICING_START_HOUR
                due = time.time() - last["pricing"] >= PRICING_EVERY_MIN * 60
                soon = [g["game_id"] for g, tip in pre
                        if g["game_id"] not in tipped and 0 <= (tip - now).total_seconds() <= 6 * 60]
                if stale_slate or (now.hour >= PRICING_START_HOUR and pre and due) or soon:
                    tipped.update(soon)
                    full_run("pricing")
                    last["pricing"] = time.time()
            # live scores: from 5 minutes before the first tip until every game is final
            t = tips(read_json(os.path.join(SITE_DATA, "today.json"), {}))
            on = any(tip <= now + dt.timedelta(minutes=5) and g.get("state") != "post" for g, tip in t)
            if on and time.time() - last["live"] >= LIVE_EVERY_S:
                last["live"] = time.time()
                live_tick()
                STATUS["jobs"]["live"] = {"at": dt.datetime.now(ET).isoformat(timespec="seconds"), "ok": True}
        except Exception as e:
            traceback.print_exc()
            STATUS["last_error"] = {"job": "scheduler", "error": repr(e), "at": dt.datetime.now(ET).isoformat()}
        WAKE.wait(timeout=20)


# ------------------------------------------------------------------ API
app = FastAPI(title="NBA win probabilities", docs_url=None, redoc_url=None)


def _origins():
    """ALLOWED_ORIGINS as a clean list: no blanks or trailing slashes (a browser's Origin never has one). NBA.com is
    always allowed, since the Mac browser uploads from an nba.com page. Empty or unset = any site may read."""
    got = [o.strip().rstrip("/") for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
    if not got or "*" in got:
        return ["*"]
    return sorted(set(got) | {"https://www.nba.com"})


app.add_middleware(CORSMiddleware, allow_origins=_origins(), allow_methods=["GET", "POST"], allow_headers=["*"])


@app.on_event("startup")
def _start():
    bootstrap()
    STATUS["started"] = dt.datetime.now(ET).isoformat(timespec="seconds")
    if os.environ.get("SCHEDULER", "1") != "0":
        threading.Thread(target=scheduler, daemon=True, name="scheduler").start()


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/data/{name}.json")
def data_file(name: str):
    if name not in FILES:
        raise HTTPException(404)
    path = os.path.join(SITE_DATA, name + ".json")
    if not os.path.exists(path):
        raise HTTPException(404, "not built yet")
    return FileResponse(path, media_type="application/json", headers={"Cache-Control": "no-cache"})


@app.get("/api/status")
def status():
    today = read_json(os.path.join(SITE_DATA, "today.json"), {})
    return {**STATUS, "date": today.get("date"), "updated": today.get("updated"),
            "live_updated": today.get("live_updated"), "sources": today.get("sources"),
            "warnings": today.get("warnings")}


def _auth(request: Request):
    token = os.environ.get("UPLOAD_TOKEN")
    if not token or request.headers.get("authorization") != f"Bearer {token}":
        raise HTTPException(401, "bad or missing token")


@app.get("/api/diag")
def diag(token: str = ""):
    """Which data sources answer this server (open in a browser with ?token=<UPLOAD_TOKEN>)."""
    if not os.environ.get("UPLOAD_TOKEN") or token != os.environ["UPLOAD_TOKEN"]:
        raise HTTPException(401, "bad or missing token")
    import requests
    day = dt.datetime.now(ET).strftime("%Y%m%d")
    checks = []
    for h in F.ESPN_HOSTS:
        for prof, hdr in F.ESPN_PROFILES.items():
            checks.append((f"ESPN scoreboard {h} ({prof})",
                           f"https://{h}/apis/site/v2/sports/basketball/nba/scoreboard?dates={day}", hdr))
    checks += [("ESPN odds (sports.core)", "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events",
                F.ESPN_PROFILES["chrome"]),
               ("ESPN cdn scoreboard", "https://cdn.espn.com/core/nba/scoreboard?xhr=1", F.ESPN_PROFILES["chrome"]),
               ("Basketball-Reference", f"https://www.basketball-reference.com/leagues/NBA_{C.BBREF_YEAR}_totals.html",
                {"User-Agent": F.UA}),
               ("NBA.com stats", "https://stats.nba.com/stats/scoreboardv3?GameDate=" + day[:4] + "-" + day[4:6] + "-"
                + day[6:] + "&LeagueID=00", F.NBA_HEADERS)]
    out = {}
    for name, url, hdr in checks:
        t0 = time.time()
        try:
            r = requests.get(url, headers=hdr or {"User-Agent": None}, timeout=10)
            out[name] = f"HTTP {r.status_code} ({time.time() - t0:.1f}s)"
        except Exception as e:
            out[name] = f"{type(e).__name__} ({time.time() - t0:.1f}s)"
    try:
        out["outbound IP"] = requests.get("https://api.ipify.org", timeout=5).text
    except Exception:
        pass
    out["ESPN working variant"] = {k: list(v) for k, v in F.ESPN_OK.items()}
    return out


@app.get("/api/nba/matchup/games")
def matchup_games(request: Request):
    """NBA game ids already in the matchup file, so the browser refresh fetches only new games."""
    _auth(request)
    name = NBA_KINDS["matchup"][0].format(C.SEASON)
    paths = [p for p in (os.path.join(NBA_DIR, name + ".csv"), os.path.join(U.CACHE, name + ".csv")) if os.path.exists(p)]
    if not paths:
        return {"season": C.SEASON, "game_ids": []}
    df = pd.read_csv(max(paths, key=os.path.getmtime), dtype={"GAME_ID": str}, usecols=["GAME_ID"])
    return {"season": C.SEASON, "game_ids": sorted(df.GAME_ID.unique().tolist())}


@app.post("/api/nba/{kind}")
async def upload_nba(kind: str, request: Request, mode: str = "replace"):
    """Body: CSV text. mode=replace swaps the whole file (hustle season totals); mode=append adds new rows to the
    matchup file (dedupe on game + player). Starts a rebuild."""
    _auth(request)
    if kind not in NBA_KINDS:
        raise HTTPException(404)
    name, cols, key = NBA_KINDS[kind]
    name = name.format(C.SEASON)
    body = (await request.body()).decode("utf-8")
    try:
        df = pd.read_csv(io.StringIO(body), dtype={"GAME_ID": str})
    except Exception as e:
        raise HTTPException(400, f"not CSV: {e}")
    miss = [c for c in cols if c not in df.columns]
    if miss or df.empty:
        raise HTTPException(400, f"missing columns {miss}" if miss else "no rows")
    path = os.path.join(NBA_DIR, name + ".csv")
    if mode == "append":
        if not key:
            raise HTTPException(400, "append works for matchup only")
        base = [p for p in (path, os.path.join(U.CACHE, name + ".csv")) if os.path.exists(p)]
        if base:
            old = pd.read_csv(max(base, key=os.path.getmtime), dtype={"GAME_ID": str})
            df = pd.concat([old, df], ignore_index=True).drop_duplicates(key, keep="last")
    tmp = path + ".tmp"
    df.to_csv(tmp, index=False)
    os.replace(tmp, path)
    WAKE.set()
    out = {"saved": name, "rows": int(len(df)), "rebuild": "started"}
    if "GAME_ID" in df:
        out["games"] = int(df.GAME_ID.nunique())
    return JSONResponse(out)


@app.post("/api/run")
def run_now(request: Request):
    _auth(request)
    WAKE.set()
    return {"rebuild": "started"}
