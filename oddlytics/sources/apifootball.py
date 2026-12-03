"""API-Football (https://www.api-football.com): fixtures and results for all 10 competitions.

Free plan: 100 requests a day. A daily run uses about 2 requests per competition
(1 to find the current season, 1 for that season's fixtures), so about 20 in total.
Set the key in the APIFOOTBALL_KEY environment variable.
"""
import os
import time
from datetime import date, datetime, timedelta, timezone

import requests

BASE = "https://v3.football.api-sports.io"
FINISHED = {"FT", "AET", "PEN"}
DROPPED = {"CANC", "ABD", "AWD", "WO"}

# API-Football league ids. Check them with:  python -m oddlytics.pipeline check-apifootball
LEAGUE_IDS = {
    "NGA1": 399,   # NPFL
    "RSA1": 288,   # Premier Soccer League
    "EGY1": 233,   # Egyptian Premier League
    "MAR1": 200,   # Botola Pro
    "ALG1": 186,   # Ligue 1 (Algeria)
    "GHA1": 570,   # Ghana Premier League
    "TUN1": 202,   # Ligue 1 (Tunisia)
    "CAFCL": 12,   # CAF Champions League
    "CAFCC": 20,   # CAF Confederation Cup
    "AFCON": 6,    # Africa Cup of Nations
}


class ApiFootballError(RuntimeError):
    pass


class QuotaExceeded(ApiFootballError):
    """Daily request limit reached; it resets around midnight UTC."""


class Client:
    def __init__(self, key: str | None = None):
        self.key = key or os.environ.get("APIFOOTBALL_KEY")
        if not self.key:
            raise ApiFootballError("APIFOOTBALL_KEY is not set")
        self.session = requests.Session()
        self.session.headers["x-apisports-key"] = self.key
        self.calls = 0

    def get(self, path: str, **params) -> list:
        for attempt in range(3):
            resp = self.session.get(f"{BASE}/{path}", params=params, timeout=60)
            self.calls += 1
            if resp.status_code == 429:
                time.sleep(10 * (attempt + 1))
                continue
            resp.raise_for_status()
            body = resp.json()
            errors = body.get("errors")
            if errors:
                # API-Football reports plan limits (e.g. seasons not on the free plan) here, with HTTP 200.
                if isinstance(errors, dict) and any("rate" in k.lower() for k in errors):
                    time.sleep(10 * (attempt + 1))
                    continue
                if isinstance(errors, dict) and "requests" in errors:
                    raise QuotaExceeded(str(errors["requests"]))
                raise ApiFootballError(f"{path} {params}: {errors}")
            return body.get("response", [])
        raise ApiFootballError(f"{path} {params}: rate limited")

    def league(self, league_id: int) -> dict:
        res = self.get("leagues", id=league_id)
        if not res:
            raise ApiFootballError(f"league {league_id} not found")
        return res[0]

    def seasons(self, league_id: int, limit: int) -> list[int]:
        """Newest first, starting from the current season."""
        info = self.league(league_id)
        years = sorted((s["year"] for s in info.get("seasons", [])), reverse=True)
        current = [s["year"] for s in info.get("seasons", []) if s.get("current")]
        if current:
            years = [y for y in years if y <= current[0]]
        return years[:limit]


def parse_fixture(f: dict, competition) -> dict | None:
    status = f["fixture"]["status"]["short"]
    if status in DROPPED:
        return None
    home, away = f["teams"]["home"]["name"], f["teams"]["away"]["name"]
    hg = ag = None
    if status in FINISHED:
        ft = (f.get("score") or {}).get("fulltime") or {}
        hg = ft.get("home") if ft.get("home") is not None else f["goals"]["home"]
        ag = ft.get("away") if ft.get("away") is not None else f["goals"]["away"]
    return {
        "match_id": f"af-{f['fixture']['id']}",
        "competition": competition.code,
        "season": str(f["league"]["season"]),
        "date": f["fixture"]["date"][:10],
        "kickoff": f["fixture"]["date"],      # e.g. 2026-12-07T15:00:00+00:00
        "home_team": home,
        "away_team": away,
        "home_goals": hg,
        "away_goals": ag,
        "neutral": 1 if competition.kind == "international" else 0,
        "source": "api-football",
    }


# Pre-match odds: API-Football bet ids and how their values map onto our tip codes.
ODDS_BETS = {
    "Match Winner": {"Home": "1", "Draw": "X", "Away": "2"},
    "Double Chance": {"Home/Draw": "1X", "Draw/Away": "X2", "Home/Away": "12"},
    "Both Teams Score": {"Yes": "BTTS", "No": "No BTTS"},
    "Goals Over/Under": {"Over 1.5": "O1.5", "Over 2.5": "O2.5", "Over 3.5": "O3.5",
                         "Under 1.5": "U1.5", "Under 2.5": "U2.5", "Under 3.5": "U3.5"},
}


def parse_odds(item: dict, preferred: str | None = None) -> dict | None:
    """One /odds response item -> {match_id, bookmaker, prices}. Uses the preferred bookmaker when it has
    prices, otherwise the bookmaker with the most of our markets."""
    best = None
    for bm in item.get("bookmakers", []):
        prices = {}
        for bet in bm.get("bets", []):
            codes = ODDS_BETS.get(bet.get("name"), {})
            for v in bet.get("values", []):
                code = codes.get(str(v.get("value")))
                try:
                    price = float(v.get("odd"))
                except (TypeError, ValueError):
                    continue
                if code and price > 1:
                    prices[code] = price
        if not prices:
            continue
        score = (preferred is not None and bm.get("name", "").lower() == preferred.lower(), len(prices))
        if best is None or score > best[0]:
            best = (score, bm.get("name", "unknown"), prices)
    if not best:
        return None
    return {"match_id": f"af-{item['fixture']['id']}", "bookmaker": best[1], "prices": best[2]}


def fetch_odds(client: Client, competition, days: int, max_requests: int, preferred: str | None = None) -> list[dict]:
    """Pre-match odds for the next `days` days (today included). Odds are paged 10 fixtures a page.
    Stops once `max_requests` calls have been spent, so the daily quota is never used up by odds."""
    league_id = LEAGUE_IDS[competition.code]
    out, start = [], client.calls
    season = client.seasons(league_id, 1)
    if not season:
        return []
    for d in range(days):
        day = (date.today() + timedelta(days=d)).isoformat()
        page, pages = 1, 1
        while page <= pages:
            if client.calls - start >= max_requests:
                return out
            resp = client.session.get(f"{BASE}/odds", params={"league": league_id, "season": season[0],
                                                              "date": day, "page": page}, timeout=60)
            client.calls += 1
            resp.raise_for_status()
            body = resp.json()
            errors = body.get("errors")
            if errors:
                if isinstance(errors, dict) and "requests" in errors:
                    raise QuotaExceeded(str(errors["requests"]))
                raise ApiFootballError(f"odds {competition.code} {day}: {errors}")
            pages = int((body.get("paging") or {}).get("total") or 1)
            out.extend(o for o in (parse_odds(i, preferred) for i in body.get("response", [])) if o)
            page += 1
    return out


def fetch(client: Client, competition, seasons: int) -> list[dict]:
    league_id = LEAGUE_IDS[competition.code]
    rows = []
    for year in client.seasons(league_id, seasons):
        try:
            fixtures = client.get("fixtures", league=league_id, season=year)
        except QuotaExceeded:
            raise
        except ApiFootballError:
            # Free plans may not include every season: keep what we can get.
            if rows:
                break
            raise
        rows.extend(r for r in (parse_fixture(f, competition) for f in fixtures) if r)
    return rows
