"""TheSportsDB (https://www.thesportsdb.com) fixtures and results.

The free test key ("123") only returns about 15 matches a season, so this source is
used only when THESPORTSDB_KEY holds a paid (Patreon) key. Without it, it is skipped.
"""
import os
import time

import requests

LEAGUE_IDS = {
    "NGA1": 4827, "RSA1": 4802, "EGY1": 4829, "MAR1": 4520, "ALG1": 4753,
    "GHA1": 4974, "TUN1": 4828, "CAFCL": 4720, "CAFCC": 5057, "AFCON": 4496,
}
DELAY_SECONDS = 2


class TheSportsDBError(RuntimeError):
    pass


class Client:
    def __init__(self, key: str | None = None):
        self.key = key or os.environ.get("THESPORTSDB_KEY")
        if not self.key or self.key in ("1", "3", "123"):
            raise TheSportsDBError("THESPORTSDB_KEY is not set to a paid key")
        self.base = f"https://www.thesportsdb.com/api/v1/json/{self.key}"
        self.session = requests.Session()

    def get(self, endpoint: str, **params) -> dict:
        for attempt in range(4):
            time.sleep(DELAY_SECONDS)
            resp = self.session.get(f"{self.base}/{endpoint}", params=params, timeout=60)
            if resp.status_code == 429:
                time.sleep(15 * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp.json() or {}
        raise TheSportsDBError(f"{endpoint}: rate limited")

    def seasons(self, league_id: int, limit: int) -> list[str]:
        data = self.get("search_all_seasons.php", id=league_id).get("seasons") or []
        return sorted((s["strSeason"] for s in data), reverse=True)[:limit]


def _kickoff(e: dict) -> str | None:
    """strTimestamp is UTC without an offset, e.g. 2025-11-25T17:00:00."""
    ts = (e.get("strTimestamp") or "").strip()
    if len(ts) >= 16 and ts[:10] == e.get("dateEvent"):
        return ts[:19] + "+00:00" if len(ts) >= 19 else ts[:16] + ":00+00:00"
    return None


def parse_event(e: dict, competition) -> dict | None:
    from ..teams import match_id
    if not e.get("dateEvent") or not e.get("strHomeTeam") or not e.get("strAwayTeam"):
        return None
    status = (e.get("strStatus") or "").lower()
    if any(w in status for w in ("cancel", "abandon", "postpon")):
        return None
    hs, as_ = e.get("intHomeScore"), e.get("intAwayScore")
    played = hs not in (None, "") and as_ not in (None, "") and status not in ("not started", "ns")
    return {
        "match_id": f"tsdb-{e['idEvent']}",
        "competition": competition.code,
        "season": e.get("strSeason"),
        "date": e["dateEvent"],
        "kickoff": _kickoff(e),
        "home_team": e["strHomeTeam"],
        "away_team": e["strAwayTeam"],
        "home_goals": int(hs) if played else None,
        "away_goals": int(as_) if played else None,
        "neutral": 1 if competition.kind == "international" else 0,
        "source": "thesportsdb",
    }


def fetch(client: Client, competition, seasons: int) -> list[dict]:
    lid = LEAGUE_IDS[competition.code]
    rows = []
    for season in client.seasons(lid, seasons):
        events = client.get("eventsseason.php", id=lid, s=season).get("events") or []
        rows.extend(r for r in (parse_event(e, competition) for e in events) if r)
    return rows
