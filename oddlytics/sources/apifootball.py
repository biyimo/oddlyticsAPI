"""API-Football (https://www.api-football.com): fixtures and results for all 10 competitions.

Free plan: 100 requests a day. A daily run uses about 2 requests per competition
(1 to find the current season, 1 for that season's fixtures), so about 20 in total.
Set the key in the APIFOOTBALL_KEY environment variable.
"""
import os
import time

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
        "home_team": home,
        "away_team": away,
        "home_goals": hg,
        "away_goals": ag,
        "neutral": 1 if competition.kind == "international" else 0,
        "source": "api-football",
    }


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
