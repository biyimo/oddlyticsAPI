"""StatsBomb Open Data (https://github.com/statsbomb/open-data). Free, gives real xG.

Only AFCON 2023 is available among our competitions. Attribution to StatsBomb is
required by their licence when this data is shown publicly.
"""
import requests

BASE = "https://raw.githubusercontent.com/statsbomb/open-data/master/data"


def _team_xg(match_id: int, session) -> dict:
    events = session.get(f"{BASE}/events/{match_id}.json", timeout=60).json()
    xg = {}
    for e in events:
        if e.get("type", {}).get("name") == "Shot":
            team = e["team"]["name"]
            xg[team] = xg.get(team, 0.0) + (e["shot"].get("statsbomb_xg") or 0.0)
    return xg


def fetch(competition, with_xg: bool = True) -> list[dict]:
    from ..teams import match_id
    session = requests.Session()
    rows = []
    for comp_id, season_id in competition.statsbomb:
        for m in session.get(f"{BASE}/matches/{comp_id}/{season_id}.json", timeout=60).json():
            home, away = m["home_team"]["home_team_name"], m["away_team"]["away_team_name"]
            xg = _team_xg(m["match_id"], session) if with_xg else {}
            rows.append({
                "match_id": match_id(competition.code, m["match_date"], home, away),
                "competition": competition.code,
                "season": m["season"]["season_name"],
                "date": m["match_date"],
                "home_team": home,
                "away_team": away,
                "home_goals": m["home_score"],
                "away_goals": m["away_score"],
                "home_xg": xg.get(home),
                "away_xg": xg.get(away),
                "neutral": 1,   # tournament held in one host country; host gets no edge here (small effect)
                "source": "statsbomb",
            })
    return rows
