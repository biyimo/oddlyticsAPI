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
