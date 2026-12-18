"""Everything that touches the network. Each function returns plain pandas/dicts so the rest is testable offline."""
import json, os, re, time
import requests
import pandas as pd
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
NBA_HEADERS = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9",
               "Origin": "https://www.nba.com", "Referer": "https://www.nba.com/",
               "x-nba-stats-origin": "stats", "x-nba-stats-token": "true", "Connection": "keep-alive"}
S = requests.Session()


def _get(url, params=None, headers=None, timeout=40, tries=4, pause=2.0, as_json=True):
    last = None
    for i in range(tries):
        try:
            r = S.get(url, params=params, headers=headers or {"User-Agent": UA}, timeout=timeout)
            if r.status_code == 200:
                return r.json() if as_json else r.text
            last = f"HTTP {r.status_code}"
            if r.status_code in (403, 404) and i >= 1:
                break
        except Exception as e:      # timeouts, resets
            last = repr(e)
        time.sleep(pause * (i + 1) ** 2)
    raise RuntimeError(f"{url} failed: {last}")


# ------------------------------------------------------------------ stats.nba.com
STATS = "https://stats.nba.com/stats/"
COMMON = {"LeagueID": "00", "SeasonType": "Regular Season", "PerMode": "Totals"}
DASH = {"College": "", "Conference": "", "Country": "", "DateFrom": "", "DateTo": "", "Division": "",
        "DraftPick": "", "DraftYear": "", "GameScope": "", "GameSegment": "", "Height": "", "LastNGames": "0",
        "Location": "", "Month": "0", "OpponentTeamID": "0", "Outcome": "", "PORound": "0", "PaceAdjust": "N",
        "Period": "0", "PlayerExperience": "", "PlayerPosition": "", "PlusMinus": "N", "Rank": "N",
        "SeasonSegment": "", "ShotClockRange": "", "StarterBench": "", "TeamID": "0", "TwoWay": "0",
        "VsConference": "", "VsDivision": "", "Weight": "", "ISTRound": ""}


def _stats(endpoint, params):
    d = _get(STATS + endpoint, params=params, headers=NBA_HEADERS, timeout=60)
    time.sleep(1.5)            # stay well under stats.nba.com's rate limit
    return d


def _frame(rs):
    return pd.DataFrame(rs["rowSet"], columns=rs["headers"])


def player_advanced(season):
    """Season totals: player id, team, GP, MIN, POSS."""
    d = _stats("leaguedashplayerstats", {**DASH, **COMMON, "Season": season, "MeasureType": "Advanced"})
    return _frame(d["resultSets"][0])


def player_hustle(season):
    p = {k: DASH[k] for k in ("College", "Conference", "Country", "DateFrom", "DateTo", "Division", "DraftPick",
                              "DraftYear", "Height", "Location", "Month", "OpponentTeamID", "Outcome", "PORound",
                              "PlayerExperience", "PlayerPosition", "SeasonSegment", "TeamID", "VsConference",
                              "VsDivision", "Weight")}
    d = _stats("leaguehustlestatsplayer", {**p, **COMMON, "Season": season})
    return _frame(d["resultSets"][0])


ZONES = ["Restricted Area", "In The Paint (Non-RA)", "Mid-Range", "Left Corner 3", "Right Corner 3", "Above the Break 3"]


def player_opp_zones(season):
    """Opponent FGM/FGA by zone while each player is on the court (same data as player_def_stats.csv)."""
    d = _stats("leaguedashplayershotlocations", {**DASH, **COMMON, "Season": season, "MeasureType": "Opponent",
                                                 "DistanceRange": "By Zone"})
    rs = d["resultSets"]
    rs = rs[0] if isinstance(rs, list) else rs
    zone_hdr, col_hdr = rs["headers"][0], rs["headers"][1]
    skip, zones = zone_hdr.get("columnsToSkip", 5), zone_hdr["columnNames"]
    rows = []
    for r in rs["rowSet"]:
        rec = {"PLAYER_ID": r[0], "PLAYER_NAME": r[1]}
        for i, z in enumerate(zones):
            rec[z + "|FGM"] = r[skip + 3 * i]
            rec[z + "|FGA"] = r[skip + 3 * i + 1]
        rows.append(rec)
    return pd.DataFrame(rows)


def game_log(season, season_type="Regular Season"):
    d = _stats("leaguegamelog", {"Counter": "0", "Direction": "ASC", "LeagueID": "00", "PlayerOrTeam": "T",
                                 "Season": season, "SeasonType": season_type, "Sorter": "DATE",
                                 "DateFrom": "", "DateTo": ""})
    return _frame(d["resultSets"][0])


def schedule(season):
    """Full-season schedule. cdn.nba.com first, stats.nba.com as fallback."""
    try:
        d = _get("https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json", headers=NBA_HEADERS)
    except Exception:
        d = _stats("scheduleleaguev2", {"LeagueID": "00", "Season": season})
    out = []
    for day in d["leagueSchedule"]["gameDates"]:
        for g in day["games"]:
            out.append({"game_id": g["gameId"], "status": g.get("gameStatus"),
                        "date_et": (g.get("gameDateEst") or g.get("gameDateTimeEst") or "")[:10],
                        "time_utc": g.get("gameDateTimeUTC"), "arena": g.get("arenaName"),
                        "arena_city": g.get("arenaCity"), "label": g.get("gameLabel") or "",
                        "home_id": g["homeTeam"]["teamId"], "home": g["homeTeam"]["teamTricode"],
                        "home_city": g["homeTeam"]["teamCity"], "home_name": g["homeTeam"]["teamName"],
                        "away_id": g["awayTeam"]["teamId"], "away": g["awayTeam"]["teamTricode"],
                        "away_city": g["awayTeam"]["teamCity"], "away_name": g["awayTeam"]["teamName"]})
    return pd.DataFrame(out)


def _minutes(s):
    """'PT34M12.00S' or '34:12' -> seconds"""
    if not s:
        return 0
    m = re.match(r"PT(\d+)M([\d.]+)S", s)
    if m:
        return int(m.group(1)) * 60 + round(float(m.group(2)))
    if ":" in s:
        a, b = s.split(":")[:2]
        return int(float(a)) * 60 + int(float(b))
    return int(float(s) * 60)


def box_score(game_id):
    """{'H': {...}, 'A': {...}} with players [pid, name, starter, seconds, position]."""
    def side(t, starter_key):
        pl = []
        for p in t["players"]:
            st = p.get("statistics", {})
            sec = _minutes(st.get("minutes") or st.get("minutesCalculated"))
            if sec <= 0:
                continue
            starter = str(p.get(starter_key, "0")) in ("1", "True", "true") or bool(p.get("position")) and starter_key == "position"
            pl.append([p["personId"], p.get("name") or f'{p.get("firstName","")} {p.get("familyName","")}'.strip(),
                       int(starter), sec, p.get("position", "")])
        return {"team_id": t["teamId"], "tricode": t.get("teamTricode"), "players": pl}
    try:
        d = _get(f"https://cdn.nba.com/static/json/liveData/boxscore/boxscore_{game_id}.json", headers=NBA_HEADERS)
        g = d["game"]
        return {"H": side(g["homeTeam"], "starter"), "A": side(g["awayTeam"], "starter")}
    except Exception:
        d = _stats("boxscoretraditionalv3", {"GameID": game_id, "LeagueID": "00", "StartPeriod": "0", "EndPeriod": "0",
                                             "StartRange": "0", "EndRange": "0", "RangeType": "0"})
        b = d["boxScoreTraditional"]
        return {"H": side(b["homeTeam"], "position"), "A": side(b["awayTeam"], "position")}


# ------------------------------------------------------------------ basketball-reference
def _bbref_table(url, table_id):
    html = _get(url, as_json=False, pause=5.0)
    html = html.replace("<!--", "").replace("-->", "")
    soup = BeautifulSoup(html, "lxml")
    tab = soup.find("table", id=table_id)
    if tab is None:
        raise RuntimeError(f"table {table_id} not found at {url}")
    rows = []
    for tr in tab.find("tbody").find_all("tr"):
        if "thead" in (tr.get("class") or []):
            continue
        cells = {c.get("data-stat"): c.get_text(strip=True) for c in tr.find_all(["th", "td"])}
        name_cell = tr.find(attrs={"data-stat": re.compile("^(name_display|player)$")})
        if not name_cell:
            continue
        cells["bbref_id"] = name_cell.get("data-append-csv")
        cells["player"] = name_cell.get_text(strip=True)
        rows.append(cells)
    df = pd.DataFrame(rows)
    df = df[df.player.ne("") & df.player.ne("League Average")]
    df = df.drop_duplicates("bbref_id", keep="first")       # traded players: first row is the season total
    return df


def bbref_per_poss(year):
    time.sleep(4)
    return _bbref_table(f"https://www.basketball-reference.com/leagues/NBA_{year}_per_poss.html", "per_poss")


def bbref_advanced(year):
    time.sleep(4)
    return _bbref_table(f"https://www.basketball-reference.com/leagues/NBA_{year}_advanced.html", "advanced")


# ------------------------------------------------------------------ injuries (ESPN)
def injuries():
    d = _get("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries")
    out = []
    for team in d.get("injuries", []):
        for inj in team.get("injuries", []):
            a = inj.get("athlete", {})
            out.append({"team": team.get("displayName"), "name": a.get("displayName"),
                        "status": inj.get("status") or inj.get("type", {}).get("description"),
                        "detail": (inj.get("shortComment") or "")[:200]})
    return pd.DataFrame(out)


# ------------------------------------------------------------------ odds (The Odds API)
def odds(api_key, books):
    if not api_key:
        return [], None
    url = "https://api.the-odds-api.com/v4/sports/basketball_nba/odds"
    r = S.get(url, params={"apiKey": api_key, "markets": "h2h", "oddsFormat": "american",
                           "bookmakers": ",".join(books)}, timeout=30)
    r.raise_for_status()
    return r.json(), r.headers.get("x-requests-remaining")
