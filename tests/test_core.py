import random
from datetime import date, timedelta

import numpy as np
import pytest
from fastapi.testclient import TestClient

from oddlytics import db, keys, model, pipeline
from oddlytics.markets import markets
from oddlytics.teams import match_id, normalise


def synthetic(n_days=400, seed=1):
    """Fake league where team strength is known, so the model should recover it."""
    rng = np.random.default_rng(seed)
    teams = [f"Team {i}" for i in range(10)]
    strength = {t: s for t, s in zip(teams, np.linspace(-0.5, 0.5, 10))}
    start = date(2026, 12, 3) - timedelta(days=n_days)
    rows = []
    for d in range(0, n_days, 2):
        h, a = random.Random(d + seed).sample(teams, 2)
        lam = np.exp(0.1 + 0.3 + strength[h] - strength[a] / 2)
        mu = np.exp(0.1 + strength[a] - strength[h] / 2)
        day = (start + timedelta(days=d)).isoformat()
        rows.append(dict(match_id=match_id("NGA1", day, h, a), competition="NGA1", season="x", date=day,
                         home_team=h, away_team=a, home_goals=int(rng.poisson(lam)), away_goals=int(rng.poisson(mu)),
                         home_xg=None, away_xg=None, neutral=0, source="test"))
    return rows


def test_normalise():
    assert normalise("Côte d'Ivoire") == normalise("Cote dIvoire") == "ivory coast"
    assert normalise("Kaizer Chiefs FC") == "kaizer chiefs"


def test_markets_are_consistent():
    m = np.outer(np.full(11, 1 / 11), np.full(11, 1 / 11))
    mk = markets(m)
    assert abs(mk["1"] + mk["X"] + mk["2"] - 1) < 1e-3
    assert abs(mk["BTTS"] + mk["No BTTS"] - 1) < 1e-3
    assert abs(mk["O2.5"] + mk["U2.5"] - 1) < 1e-3
    assert mk["H1"] <= mk["1"] and mk["HS2+"] <= mk["HS"]


def test_model_recovers_strength():
    fitted = model.fit(synthetic(), date(2026, 12, 3))
    lam, mu = fitted.expected_goals("NGA1", "Team 9", "Team 0")
    assert lam > mu * 1.5
    assert fitted.home_adv[fitted.comps["NGA1"]] > 0.05
    grid = fitted.score_matrix(lam, mu)
    assert abs(grid.sum() - 1) < 1e-9


@pytest.fixture
def tmpdb(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    rows = synthetic()
    future = (date.today() + timedelta(days=2)).isoformat()
    rows.append(dict(match_id=match_id("NGA1", future, "Team 9", "Team 0"), competition="NGA1", season="x",
                     date=future, home_team="Team 9", away_team="Team 0", home_goals=None, away_goals=None,
                     neutral=0, source="test"))
    with db.connect() as conn:
        db.upsert_matches(conn, rows)
    return path


def test_pipeline_and_api(tmpdb):
    assert pipeline.predict() == 1
    from oddlytics.api.main import app
    client = TestClient(app)
    assert client.get("/v1/predictions").status_code == 401
    assert client.get("/v1/predictions", headers={"X-API-Key": "odl_wrong"}).status_code == 401
    key = keys.create("test")
    r = client.get("/v1/predictions", headers={"X-API-Key": key})
    assert r.status_code == 200
    [p] = r.json()
    assert p["home_team"] == "Team 9"
    mk = p["prediction"]["markets"]
    assert set(mk) >= {"1", "X", "2", "H1", "H2", "1X", "X2", "BTTS", "No BTTS", "O1.5", "O2.5", "O3.5",
                       "U1.5", "U2.5", "U3.5", "HS", "AS", "HS2+", "AS2+"}
    assert mk["1"] > mk["2"]
    one = client.get(f"/v1/predictions/{p['match_id']}", headers={"X-API-Key": key})
    assert one.json()["prediction"]["best_tip"]["tip"] in mk


def test_backtest_runs(tmpdb):
    res = pipeline.backtest((date(2026, 12, 3) - timedelta(days=120)).isoformat())
    assert res["matches"] > 20 and 0 < res["1x2_brier"] < 0.75


def test_apifootball_parse_and_xg_merge(tmp_path, monkeypatch):
    from oddlytics.config import BY_CODE
    from oddlytics.sources.apifootball import parse_fixture
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "m.db")
    fx = {"fixture": {"id": 99, "date": "2024-01-13T20:00:00+00:00", "status": {"short": "AET"}},
          "league": {"season": 2023},
          "teams": {"home": {"name": "Ivory Coast"}, "away": {"name": "Guinea-Bissau"}},
          "goals": {"home": 3, "away": 1}, "score": {"fulltime": {"home": 2, "away": 0}}}
    row = parse_fixture(fx, BY_CODE["AFCON"])
    assert row["match_id"] == "af-99" and (row["home_goals"], row["away_goals"]) == (2, 0) and row["neutral"] == 1
    cancelled = {**fx, "fixture": {**fx["fixture"], "status": {"short": "CANC"}}}
    assert parse_fixture(cancelled, BY_CODE["AFCON"]) is None
    sb = {**row, "match_id": "sb", "home_team": "Côte d'Ivoire", "home_xg": 0.7, "away_xg": 0.5, "source": "statsbomb"}
    with db.connect() as conn:
        db.upsert_matches(conn, [row])
        assert pipeline.merge_xg(conn, [sb]) == 1
        got = conn.execute("SELECT COUNT(*) n, MAX(home_xg) x FROM matches").fetchone()
    assert got["n"] == 1 and got["x"] == 0.7


def test_manual_csv(tmp_path):
    from oddlytics.sources import csvfiles
    (tmp_path / "nga.csv").write_text(
        "competition,date,home_team,away_team,home_goals,away_goals\n"
        "NGA1,30/11/2026,Enyimba,Rangers International,2,1\n"
        "nga1,2026-12-07,Kano Pillars,Enyimba,,\n"
        "XXX,2026-12-07,A,B,,\n"
        "NGA1,2026-12-07,A,B,1,\n", encoding="utf-8")
    rows, problems = csvfiles.read(tmp_path)
    assert len(rows) == 2 and len(problems) == 2
    assert rows[0]["date"] == "2026-11-30" and rows[0]["home_goals"] == 2
    assert rows[1]["home_goals"] is None and rows[1]["competition"] == "NGA1"


def test_thesportsdb_parse():
    from oddlytics.config import BY_CODE
    from oddlytics.sources.thesportsdb import parse_event, Client, TheSportsDBError
    done = {"idEvent": "1", "dateEvent": "2025-11-25", "strHomeTeam": "Ghazl El Mahalla", "strAwayTeam": "Petrojet",
            "intHomeScore": "2", "intAwayScore": "0", "strStatus": "Match Finished", "strSeason": "2025-2026"}
    nxt = {**done, "idEvent": "2", "intHomeScore": None, "intAwayScore": None, "strStatus": "Not Started"}
    a, b = parse_event(done, BY_CODE["EGY1"]), parse_event(nxt, BY_CODE["EGY1"])
    assert (a["home_goals"], a["away_goals"]) == (2, 0) and b["home_goals"] is None
    with pytest.raises(TheSportsDBError):
        Client("123")


def test_kickoff_from_sources(tmp_path):
    from oddlytics.config import BY_CODE
    from oddlytics.sources import csvfiles
    from oddlytics.sources.apifootball import parse_fixture
    from oddlytics.sources.thesportsdb import parse_event
    fx = {"fixture": {"id": 7, "date": "2026-12-07T15:00:00+00:00", "status": {"short": "NS"}},
          "league": {"season": 2026}, "teams": {"home": {"name": "A"}, "away": {"name": "B"}},
          "goals": {"home": None, "away": None}}
    assert parse_fixture(fx, BY_CODE["NGA1"])["kickoff"] == "2026-12-07T15:00:00+00:00"
    ev = {"idEvent": "3", "dateEvent": "2026-12-07", "strTimestamp": "2026-12-07T17:00:00", "strHomeTeam": "A",
          "strAwayTeam": "B", "intHomeScore": None, "intAwayScore": None, "strSeason": "2026-2027"}
    assert parse_event(ev, BY_CODE["EGY1"])["kickoff"] == "2026-12-07T17:00:00+00:00"
    (tmp_path / "k.csv").write_text("competition,date,time,home_team,away_team,home_goals,away_goals\n"
                                    "NGA1,2026-12-07,16:00,A,B,,\nNGA1,2026-12-08,,A,C,,\nNGA1,2026-12-09,4pm,A,D,,\n")
    rows, problems = csvfiles.read(tmp_path)
    assert [r["kickoff"] for r in rows] == ["2026-12-07T16:00:00+01:00", None] and len(problems) == 1


def test_old_database_gets_kickoff_column(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE matches (match_id TEXT PRIMARY KEY, competition TEXT NOT NULL, season TEXT, date TEXT NOT NULL,"
                " home_team TEXT NOT NULL, away_team TEXT NOT NULL, home_goals INTEGER, away_goals INTEGER, home_xg REAL,"
                " away_xg REAL, neutral INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL)")
    old.commit()
    old.close()
    monkeypatch.setattr(db, "DB_PATH", path)
    with db.connect() as conn:
        db.upsert_matches(conn, [dict(match_id="x", competition="NGA1", date="2026-12-07", home_team="A",
                                      away_team="B", home_goals=None, away_goals=None, source="t",
                                      kickoff="2026-12-07T15:00:00+00:00")])
        db.upsert_matches(conn, [dict(match_id="x", competition="NGA1", date="2026-12-07", home_team="A",
                                      away_team="B", home_goals=1, away_goals=0, source="t")])
        row = conn.execute("SELECT kickoff, home_goals FROM matches").fetchone()
    assert row["kickoff"] == "2026-12-07T15:00:00+00:00" and row["home_goals"] == 1  # a blank never wipes it


def test_standings_from_results(tmp_path, monkeypatch):
    from oddlytics import standings
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "s.db")
    m = lambda i, d, h, a, hg, ag, season="2026": dict(match_id=str(i), competition="NGA1", season=season, date=d,
                                                        home_team=h, away_team=a, home_goals=hg, away_goals=ag, source="t")
    with db.connect() as conn:
        db.upsert_matches(conn, [
            m(1, "2025-03-01", "Old", "Enyimba", 5, 0, season="2025"),   # last season: not counted
            m(2, "2026-09-01", "Enyimba", "Rangers", 2, 0),
            m(3, "2026-09-08", "Rangers", "Remo", 1, 1),
            m(4, "2026-09-15", "Remo", "Enyimba", 0, 0),
            m(5, "2026-12-20", "Enyimba", "Remo", None, None),          # not played yet
        ])
        t = standings.table(conn, "NGA1")
    assert t["season"] == "2026" and t["matches_counted"] == 3
    top = t["rows"][0]
    assert (top["team"], top["position"], top["points"], top["played"], top["goal_difference"], top["form"]) == \
        ("Enyimba", 1, 4, 2, 2, ["W", "D"])
    assert [r["team"] for r in t["rows"]] == ["Enyimba", "Remo", "Rangers"]


def test_parse_odds_maps_markets():
    from oddlytics.sources.apifootball import parse_odds
    item = {"fixture": {"id": 5}, "bookmakers": [
        {"name": "Small", "bets": [{"name": "Match Winner", "values": [{"value": "Home", "odd": "1.9"}]}]},
        {"name": "Bet365", "bets": [
            {"name": "Match Winner", "values": [{"value": "Home", "odd": "1.85"}, {"value": "Draw", "odd": "3.40"},
                                                 {"value": "Away", "odd": "4.20"}]},
            {"name": "Goals Over/Under", "values": [{"value": "Over 2.5", "odd": "2.10"}, {"value": "Over 4.5", "odd": "9"}]},
            {"name": "Both Teams Score", "values": [{"value": "Yes", "odd": "1.95"}, {"value": "No", "odd": "bad"}]},
            {"name": "Double Chance", "values": [{"value": "Home/Draw", "odd": "1.20"}]},
        ]},
    ]}
    o = parse_odds(item, "bet365")
    assert o["match_id"] == "af-5" and o["bookmaker"] == "Bet365"
    assert o["prices"] == {"1": 1.85, "X": 3.4, "2": 4.2, "O2.5": 2.1, "BTTS": 1.95, "1X": 1.2}
    assert parse_odds({"fixture": {"id": 6}, "bookmakers": []}) is None


def test_api_standings_kickoff_and_odds(tmpdb):
    import json
    pipeline.predict()
    from oddlytics.api.main import app
    client = TestClient(app)
    key = keys.create("test")
    h = {"X-API-Key": key}
    with db.connect() as conn:
        mid = conn.execute("SELECT match_id FROM predictions").fetchone()["match_id"]
        conn.execute("UPDATE matches SET kickoff = '2026-12-07T15:00:00+00:00' WHERE match_id = ?", (mid,))
        conn.execute("INSERT INTO odds VALUES (?,?,?,?)", (mid, "Bet365", "2026-12-03T06:00:00+00:00",
                                                           json.dumps({"1": 1.5, "O2.5": 1.9})))
    [p] = client.get("/v1/predictions", headers=h).json()
    assert p["kickoff"] == "2026-12-07T15:00:00+00:00"
    assert p["odds"] == {"bookmaker": "Bet365", "updated_at": "2026-12-03T06:00:00+00:00", "prices": {"1": 1.5, "O2.5": 1.9}}
    t = client.get("/v1/standings?competition=NGA1", headers=h).json()
    assert len(t["rows"]) == 10 and t["rows"][0]["position"] == 1 and t["matches_counted"] > 100
    assert client.get("/v1/standings?competition=CAFCL", headers=h).json()["rows"] == []
    assert client.get("/v1/standings?competition=XXX", headers=h).status_code == 404
    assert client.get("/v1/standings?competition=NGA1").status_code == 401
