"""Oddlytics prediction API.

Run locally:  uvicorn oddlytics.api.main:app --reload
Every /v1 endpoint needs the header  X-API-Key: odl_...
"""
import json
import os
from collections import defaultdict
from datetime import date, timedelta

from fastapi import Depends, FastAPI, HTTPException, Query, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import APIKeyHeader

from .. import db, standings as standings_mod
from ..config import BY_CODE, COMPETITIONS
from ..keys import hash_key
from ..markets import best_tip

app = FastAPI(
    title="Oddlytics Football Prediction API",
    version="0.1.0",
    description="Match predictions for 10 African competitions. Probabilities, not guarantees.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o for o in os.environ.get("ODDLYTICS_CORS_ORIGINS", "*").split(",") if o],
    allow_methods=["GET"],
    allow_headers=["X-API-Key"],
)

_header = APIKeyHeader(name="X-API-Key", auto_error=False)
_usage: dict = defaultdict(int)   # (key_hash, day) -> calls; fine for a single small server
DEFAULT_LIMIT = int(os.environ.get("ODDLYTICS_DAILY_LIMIT", "1000"))


def require_key(key: str | None = Security(_header)) -> str:
    if not key:
        raise HTTPException(401, "Missing X-API-Key header")
    h = hash_key(key)
    env_hashes = {x.strip() for x in os.environ.get("ODDLYTICS_KEY_HASHES", "").split(",") if x.strip()}
    limit = DEFAULT_LIMIT
    if h not in env_hashes:
        with db.connect() as conn:
            row = conn.execute("SELECT revoked, daily_limit FROM api_keys WHERE key_hash = ?", (h,)).fetchone()
        if not row or row["revoked"]:
            raise HTTPException(401, "Invalid or revoked API key")
        limit = row["daily_limit"]
    slot = (h, date.today().isoformat())
    _usage[slot] += 1
    if _usage[slot] > limit:
        raise HTTPException(429, "Daily request limit reached")
    return h


def _match_out(row) -> dict:
    out = {
        "match_id": row["match_id"],
        "competition": row["competition"],
        "competition_name": BY_CODE[row["competition"]].name if row["competition"] in BY_CODE else row["competition"],
        "date": row["date"],
        "kickoff": row["kickoff"] if "kickoff" in row.keys() else None,
        "home_team": row["home_team"],
        "away_team": row["away_team"],
        "status": "finished" if row["home_goals"] is not None else "scheduled",
    }
    if row["home_goals"] is not None:
        out["score"] = f'{row["home_goals"]}-{row["away_goals"]}'
    if "markets" in row.keys() and row["markets"]:
        mk = json.loads(row["markets"])
        out["prediction"] = {
            "expected_goals": {"home": row["p_home_xg"], "away": row["p_away_xg"]},
            "markets": mk,
            "best_tip": best_tip(mk),
            "likely_scores": json.loads(row["top_scores"]),
            "confidence": row["confidence"],
            "generated_at": row["generated_at"],
        }
    if "odds_prices" in row.keys() and row["odds_prices"]:
        out["odds"] = {
            "bookmaker": row["odds_bookmaker"],
            "updated_at": row["odds_updated_at"],
            "prices": json.loads(row["odds_prices"]),
        }
    return out


SELECT = """SELECT m.*, p.markets, p.top_scores, p.confidence, p.generated_at,
                   p.home_xg AS p_home_xg, p.away_xg AS p_away_xg,
                   o.bookmaker AS odds_bookmaker, o.updated_at AS odds_updated_at, o.prices AS odds_prices
            FROM matches m LEFT JOIN predictions p ON p.match_id = m.match_id
                           LEFT JOIN odds o ON o.match_id = m.match_id"""


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/v1/competitions")
def competitions(_: str = Depends(require_key)):
    return [{"code": c.code, "name": c.name, "country": c.country, "type": c.kind} for c in COMPETITIONS]


@app.get("/v1/predictions")
def predictions(
    competition: str | None = Query(None, description="Competition code, e.g. NGA1"),
    date_from: date | None = None,
    date_to: date | None = None,
    _: str = Depends(require_key),
):
    if competition and competition not in BY_CODE:
        raise HTTPException(404, f"Unknown competition {competition}")
    start = date_from or date.today()
    end = date_to or start + timedelta(days=7)
    q = SELECT + " WHERE m.date BETWEEN ? AND ? AND p.match_id IS NOT NULL"
    args = [start.isoformat(), end.isoformat()]
    if competition:
        q += " AND m.competition = ?"
        args.append(competition)
    with db.connect() as conn:
        rows = conn.execute(q + " ORDER BY m.date, m.kickoff, m.competition", args).fetchall()
    return [_match_out(r) for r in rows]


@app.get("/v1/predictions/{match_id}")
def prediction(match_id: str, _: str = Depends(require_key)):
    with db.connect() as conn:
        row = conn.execute(SELECT + " WHERE m.match_id = ?", (match_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Match not found")
    return _match_out(row)


@app.get("/v1/standings")
def standings(
    competition: str = Query(..., description="Competition code, e.g. NGA1"),
    season: str | None = Query(None, description="Season label as stored, e.g. 2026; default: the current season"),
    _: str = Depends(require_key),
):
    """League table worked out from the results we hold (leagues only; cups return an empty table)."""
    if competition not in BY_CODE:
        raise HTTPException(404, f"Unknown competition {competition}")
    if BY_CODE[competition].kind != "league":
        return {"competition": competition, "season": season, "matches_counted": 0, "rows": []}
    with db.connect() as conn:
        return standings_mod.table(conn, competition, season)


@app.get("/v1/results")
def results(competition: str | None = None, days: int = Query(7, le=60), _: str = Depends(require_key)):
    q = SELECT + " WHERE m.home_goals IS NOT NULL AND m.date >= ?"
    args = [(date.today() - timedelta(days=days)).isoformat()]
    if competition:
        q += " AND m.competition = ?"
        args.append(competition)
    with db.connect() as conn:
        rows = conn.execute(q + " ORDER BY m.date DESC", args).fetchall()
    return [_match_out(r) for r in rows]
