"""Everything that touches the network. Each function returns plain pandas/dicts so the rest is testable offline.

Sources: ESPN (schedule, scores, box scores, injuries), Basketball-Reference (season stats),
stats.nba.com (hustle stats and on-court opponent shooting only: two requests per run).
"""
import json, re, time
import requests
import pandas as pd
from bs4 import BeautifulSoup
from .teams import from_espn

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
NBA_HEADERS = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9",
               "Origin": "https://www.nba.com", "Referer": "https://www.nba.com/",
               "x-nba-stats-origin": "stats", "x-nba-stats-token": "true"}
S = requests.Session()


# Some hosts' firewalls refuse cloud servers for one header set or hostname but not another (ESPN answered 403 to
# Railway). On a 403 from ESPN, try the other header sets and ESPN's alternate API host; remember what worked.
ESPN_HOSTS = ("site.api.espn.com", "site.web.api.espn.com")
ESPN_PROFILES = {
    "chrome": {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9",
               "Origin": "https://www.espn.com", "Referer": "https://www.espn.com/"},
    "plain": {"User-Agent": "nba-win-probability/1.0", "Accept": "application/json"},
    "bare": {},
}
ESPN_OK = {}            # original host -> (host, profile) that last worked


def _espn_variants(url):
    host = url.split("/")[2]
    alts = [host] + ([h for h in ESPN_HOSTS if h != host] if host in ESPN_HOSTS else [])
    combos = [(h, p) for h in alts for p in ESPN_PROFILES]
    if host in ESPN_OK:
        combos.remove(ESPN_OK[host])
        combos.insert(0, ESPN_OK[host])
    return host, combos


def _get(url, params=None, headers=None, timeout=30, tries=3, pause=3.0, as_json=True):
    if "espn.com" in url.split("/")[2] and headers is None:
        host, combos = _espn_variants(url)
        errs = []
        for h, prof in combos:
            try:
                out = _get_once(url.replace(host, h, 1), params, ESPN_PROFILES[prof] or {"User-Agent": None},
                                timeout, tries if not errs else 1, pause, as_json)
                if ESPN_OK.get(host) != (h, prof):
                    if errs:
                        print(f"ESPN: {h} with {prof} headers works ({'; '.join(errs)})", flush=True)
                    ESPN_OK[host] = (h, prof)
                return out
            except RuntimeError as e:
                errs.append(f"{h}/{prof}: {str(e).split('failed: ')[-1]}")
                if "HTTP 403" not in str(e):
                    raise
        raise RuntimeError(f"{url.split('?')[0]} failed: " + "; ".join(errs))
    return _get_once(url, params, headers, timeout, tries, pause, as_json)


def _get_once(url, params=None, headers=None, timeout=30, tries=3, pause=3.0, as_json=True):
    last = None
    for i in range(tries):
        try:
            r = S.get(url, params=params, headers=headers or {"User-Agent": UA}, timeout=timeout)
            if r.status_code == 200:
                # decode as UTF-8 ourselves: requests guesses ISO-8859-1 for some pages, which turns
                # "Şengün" into "ÅengÃ¼n"
                return r.json() if as_json else r.content.decode("utf-8", errors="replace")
            last = f"HTTP {r.status_code}"
            if r.status_code in (403, 404):
                break
        except Exception as e:      # timeouts, resets
            last = type(e).__name__
        time.sleep(pause * (i + 1))
    raise RuntimeError(f"{url.split('?')[0]} failed: {last}")


# ------------------------------------------------------------------ ESPN: schedule, scores, box scores
ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/"


def espn_day(date):
    """All NBA games on a US date (YYYY-MM-DD). Regular season and playoffs only."""
    d = _get(ESPN + "scoreboard", params={"dates": date.replace("-", ""), "limit": 100})
    time.sleep(0.5)
    out = []
    for ev in d.get("events", []):
        stype = (ev.get("season") or {}).get("type")
        if stype not in (2, 3, 5):          # 1 preseason, 2 regular, 3 postseason, 5 play-in
            continue
        comp = ev["competitions"][0]
        sides = {}
        for c in comp["competitors"]:
            t = c["team"]
            tri = from_espn(t.get("abbreviation"))
            sides[c["homeAway"]] = {"tri": tri, "city": t.get("location"), "name": t.get("name") or t.get("shortDisplayName"),
                                    "score": int(c["score"]) if str(c.get("score", "")).isdigit() else None}
        if "home" not in sides or "away" not in sides or not sides["home"]["tri"] or not sides["away"]["tri"]:
            continue
        st = ev.get("status", {}).get("type", {})
        venue = comp.get("venue") or {}
        out.append({"game_id": ev["id"], "date_et": date, "time_utc": ev.get("date"), "season_type": stype,
                    "completed": bool(st.get("completed")), "state": st.get("state"),
                    "status": st.get("shortDetail") or st.get("description"),
                    "arena": venue.get("fullName"), "arena_city": (venue.get("address") or {}).get("city"),
                    "neutral": bool(comp.get("neutralSite")),
                    "home": sides["home"]["tri"], "home_city": sides["home"]["city"], "home_name": sides["home"]["name"],
                    "home_pts": sides["home"]["score"],
                    "away": sides["away"]["tri"], "away_city": sides["away"]["city"], "away_name": sides["away"]["name"],
                    "away_pts": sides["away"]["score"]})
    return out


def _min_to_sec(v):
    v = str(v or "").strip()
    if not v or v in ("--", "-"):
        return 0
    if ":" in v:
        a, b = v.split(":")[:2]
        return int(float(a)) * 60 + int(float(b))
    try:
        return int(round(float(v) * 60))
    except ValueError:
        return 0


def espn_box(game_id, home_tri):
    """{'H': {'tri', 'players': [[name, starter, seconds, pos]]}, 'A': {...}}"""
    d = _get(ESPN + "summary", params={"event": game_id})
    time.sleep(0.7)
    out = {}
    for team in d.get("boxscore", {}).get("players", []):
        tri = from_espn(team["team"].get("abbreviation"))
        stats = (team.get("statistics") or [{}])[0]
        labels = [l.upper() for l in stats.get("labels", [])]
        mi = labels.index("MIN") if "MIN" in labels else None
        pl = []
        for a in stats.get("athletes", []):
            if a.get("didNotPlay"):
                continue
            s = a.get("stats") or []
            sec = _min_to_sec(s[mi]) if mi is not None and mi < len(s) else 0
            if sec <= 0:
                continue
            ath = a.get("athlete", {})
            pl.append([ath.get("displayName"), int(bool(a.get("starter"))), sec,
                       (ath.get("position") or {}).get("abbreviation", "")])
        out["H" if tri == home_tri else "A"] = {"tri": tri, "players": pl}
    if set(out) != {"H", "A"}:
        raise RuntimeError(f"box {game_id}: missing a team")
    return out


def injuries():
    d = _get(ESPN + "injuries")
    out = []
    for team in d.get("injuries", []):
        for inj in team.get("injuries", []):
            a = inj.get("athlete", {})
            out.append({"team": team.get("displayName"), "name": a.get("displayName"),
                        "status": inj.get("status") or inj.get("type", {}).get("description"),
                        "detail": (inj.get("shortComment") or "")[:200]})
    return pd.DataFrame(out, columns=["team", "name", "status", "detail"])


# ------------------------------------------------------------------ Basketball-Reference
def _bbref_table(url, keyword):
    html = _get(url, as_json=False, pause=6.0)
    html = html.replace("<!--", "").replace("-->", "")
    soup = BeautifulSoup(html, "lxml")
    tabs = [t for t in soup.find_all("table") if keyword in (t.get("id") or "")]
    if not tabs:
        tabs = [t for t in soup.find_all("table") if t.find(attrs={"data-stat": re.compile("^(name_display|player)$")})]
    if not tabs:
        raise RuntimeError(f"no player table at {url}")
    rows, last_team = [], {}
    for tr in tabs[0].find("tbody").find_all("tr"):
        if "thead" in (tr.get("class") or []):
            continue
        name_cell = tr.find(attrs={"data-stat": re.compile("^(name_display|player)$")})
        if not name_cell:
            continue
        cells = {c.get("data-stat"): c.get_text(strip=True) for c in tr.find_all(["th", "td"])}
        cells["bbref_id"] = name_cell.get("data-append-csv") or cells.get(name_cell.get("data-stat"))
        cells["player"] = name_cell.get_text(strip=True)
        team = cells.get("team_name_abbr") or cells.get("team_id") or ""
        cells["team"] = team
        if team and not re.match(r"^\dTM$|^TOT$", team):
            last_team[cells["bbref_id"]] = team          # rows run in date order: the last is the current team
        rows.append(cells)
    df = pd.DataFrame(rows)
    df = df[df.player.ne("") & ~df.player.str.contains("League Average")]
    df = df.drop_duplicates("bbref_id", keep="first")       # traded players: first row is the season total
    df["current_team"] = df.bbref_id.map(last_team).fillna(df.team)
    return df


def bbref(year, page):
    """page: per_poss, advanced or totals"""
    time.sleep(4)                       # Basketball-Reference allows ~20 requests a minute
    return _bbref_table(f"https://www.basketball-reference.com/leagues/NBA_{year}_{page}.html", page)


# ------------------------------------------------------------------ stats.nba.com (two requests)
STATS = "https://stats.nba.com/stats/"
BASE = {"College": "", "Conference": "", "Country": "", "DateFrom": "", "DateTo": "", "Division": "",
        "DraftPick": "", "DraftYear": "", "Height": "", "LeagueID": "00", "Location": "", "Month": "0",
        "OpponentTeamID": "0", "Outcome": "", "PORound": "0", "PerMode": "Totals", "PlayerExperience": "",
        "PlayerPosition": "", "SeasonSegment": "", "SeasonType": "Regular Season", "TeamID": "0",
        "VsConference": "", "VsDivision": "", "Weight": ""}
DASH = {**BASE, "GameScope": "", "GameSegment": "", "LastNGames": "0", "PaceAdjust": "N", "Period": "0",
        "PlusMinus": "N", "Rank": "N", "ShotClockRange": "", "StarterBench": "", "ISTRound": ""}


def player_hustle(season):
    d = _get(STATS + "leaguehustlestatsplayer", params={**BASE, "Season": season}, headers=NBA_HEADERS, timeout=45, tries=2)
    rs = d["resultSets"][0]
    return pd.DataFrame(rs["rowSet"], columns=rs["headers"])


ZONES = ["Restricted Area", "In The Paint (Non-RA)", "Mid-Range", "Left Corner 3", "Right Corner 3", "Above the Break 3"]


def player_opp_zones(season):
    """Opponent FGM/FGA by zone while each player is on the court (same data as player_def_stats.csv)."""
    time.sleep(8)
    d = _get(STATS + "leaguedashplayershotlocations", params={**DASH, "Season": season, "MeasureType": "Opponent",
                                                              "DistanceRange": "By Zone"},
             headers=NBA_HEADERS, timeout=45, tries=2)
    rs = d["resultSets"]
    rs = rs[0] if isinstance(rs, list) else rs
    zone_hdr = rs["headers"][0]
    skip, zones = zone_hdr.get("columnsToSkip", 5), zone_hdr["columnNames"]
    rows = []
    for r in rs["rowSet"]:
        rec = {"PLAYER_ID": r[0], "PLAYER_NAME": r[1]}
        for i, z in enumerate(zones):
            rec[z + "|FGM"] = r[skip + 3 * i]
            rec[z + "|FGA"] = r[skip + 3 * i + 1]
        rows.append(rec)
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ odds (The Odds API)
def odds(api_key, books):
    if not api_key:
        return [], None
    r = S.get("https://api.the-odds-api.com/v4/sports/basketball_nba/odds",
              params={"apiKey": api_key, "markets": "h2h", "oddsFormat": "american", "bookmakers": ",".join(books)},
              timeout=30)
    r.raise_for_status()
    return r.json(), r.headers.get("x-requests-remaining")


ESPN_CORE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/{0}/competitions/{0}/odds"


def espn_dk_close(game_id):
    """DraftKings closing moneyline for a finished game from ESPN, as a no-vig home win probability (None if absent)."""
    from .model import american_to_prob
    j = _get(ESPN_CORE.format(game_id))
    for it in j.get("items", []):
        name = str(it.get("provider", {}).get("name", "")).replace(" ", "").lower()
        if name != "draftkings":          # ESPN writes "DraftKings" or "Draft Kings"; skip "... - Live Odds"
            continue
        def ml(t):
            v = (t.get("close") or {}).get("moneyLine", {}).get("american") or t.get("moneyLine")
            return None if v in (None, "", "OFF") else float(str(v).replace("+", ""))
        h, a = ml(it.get("homeTeamOdds", {})), ml(it.get("awayTeamOdds", {}))
        if h is None or a is None:
            print("espn_dk_close", game_id, "no moneyline:", json.dumps(it.get("homeTeamOdds", {}))[:300], flush=True)
            return None
        ph, pa = american_to_prob(h), american_to_prob(a)
        return ph / (ph + pa)
    print("espn_dk_close", game_id, "providers:", [it.get("provider", {}).get("name") for it in j.get("items", [])], flush=True)
    return None
