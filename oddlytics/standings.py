"""League tables worked out from the results in the database.

No extra requests: every finished match we already store counts. A table is only as
complete as the results we hold, so the API also reports how many matches it used.
"""
from collections import defaultdict
from datetime import date, timedelta

from .teams import normalise


def current_season(conn, competition: str) -> tuple[str | None, str | None]:
    """(season, newest match date) for the competition's most recent match."""
    row = conn.execute(
        "SELECT season, date FROM matches WHERE competition = ? ORDER BY date DESC LIMIT 1", (competition,)
    ).fetchone()
    return (row["season"], row["date"]) if row else (None, None)


def table(conn, competition: str, season: str | None = None) -> dict:
    """Standings for one season (default: the current one). Sorted by points, goal difference, goals scored, name."""
    if season is None:
        season, newest = current_season(conn, competition)
    else:
        newest = None
    if season:
        rows = conn.execute(
            "SELECT * FROM matches WHERE competition = ? AND season = ? AND home_goals IS NOT NULL ORDER BY date",
            (competition, season),
        ).fetchall()
    elif newest:
        # Source without a season label: use the last 330 days of results.
        since = (date.fromisoformat(newest) - timedelta(days=330)).isoformat()
        rows = conn.execute(
            "SELECT * FROM matches WHERE competition = ? AND date >= ? AND home_goals IS NOT NULL ORDER BY date",
            (competition, since),
        ).fetchall()
    else:
        rows = []

    teams: dict = defaultdict(lambda: {"team": "", "played": 0, "won": 0, "drawn": 0, "lost": 0,
                                       "goals_for": 0, "goals_against": 0, "points": 0, "form": []})

    def add(name, gf, ga):
        t = teams[normalise(name)]
        t["team"] = name  # newest spelling wins
        t["played"] += 1
        t["goals_for"] += gf
        t["goals_against"] += ga
        r = "W" if gf > ga else "D" if gf == ga else "L"
        t["won" if r == "W" else "drawn" if r == "D" else "lost"] += 1
        t["points"] += 3 if r == "W" else 1 if r == "D" else 0
        t["form"] = (t["form"] + [r])[-5:]

    for m in rows:
        add(m["home_team"], m["home_goals"], m["away_goals"])
        add(m["away_team"], m["away_goals"], m["home_goals"])

    out = sorted(teams.values(), key=lambda t: (-t["points"], -(t["goals_for"] - t["goals_against"]),
                                                -t["goals_for"], t["team"]))
    for i, t in enumerate(out, start=1):
        t["position"] = i
        t["goal_difference"] = t["goals_for"] - t["goals_against"]
    return {"competition": competition, "season": season, "matches_counted": len(rows), "rows": out}
