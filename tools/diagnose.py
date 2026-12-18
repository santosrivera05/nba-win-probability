"""Check which data sources answer from this machine (one request each, spaced out)."""
import time
import requests
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
STATS_H = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9",
           "Origin": "https://www.nba.com", "Referer": "https://www.nba.com/", "x-nba-stats-origin": "stats", "x-nba-stats-token": "true"}
PLAIN_H = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Referer": "https://www.nba.com/"}
URLS = {
 "cdn schedule": "https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json",
 "cdn scoreboard": "https://cdn.nba.com/static/json/liveData/scoreboard/todaysScoreboard_00.json",
 "stats gamelog": "https://stats.nba.com/stats/leaguegamelog?Counter=0&Direction=ASC&LeagueID=00&PlayerOrTeam=T&Season=2026-27&SeasonType=Regular%20Season&Sorter=DATE&DateFrom=&DateTo=",
 "bbref": "https://www.basketball-reference.com/leagues/NBA_2027_advanced.html",
 "espn injuries": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries",
}
for name, url in URLS.items():
    for label, h in (("full headers", STATS_H if "stats." in url else PLAIN_H), ("user-agent only", {"User-Agent": UA})):
        t = time.time()
        try:
            r = requests.get(url, headers=h, timeout=25)
            print(f"| {name:15s} {label:16s} {r.status_code} {len(r.content):>9} bytes {time.time()-t:5.1f}s", flush=True)
        except Exception as e:
            print(f"| {name:15s} {label:16s} ERR {type(e).__name__} {time.time()-t:5.1f}s", flush=True)
        time.sleep(4)
