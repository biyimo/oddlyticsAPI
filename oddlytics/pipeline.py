"""Daily job: pull data, fit the model, store predictions for upcoming matches.

    python -m oddlytics.pipeline refresh      # fetch data from FBref + StatsBomb
    python -m oddlytics.pipeline predict      # fit model, write predictions
    python -m oddlytics.pipeline daily        # both
    python -m oddlytics.pipeline backtest     # how accurate were we on past matches?
"""
import argparse
import json
import logging
from datetime import date, datetime, timedelta, timezone

import numpy as np

from . import db, model
from .config import COMPETITIONS, HISTORY_SEASONS
from .markets import markets, top_scores
from .sources import fbref, statsbomb

log = logging.getLogger("oddlytics")


def refresh(seasons: int = HISTORY_SEASONS):
    with db.connect() as conn:
        for comp in COMPETITIONS:
            if comp.statsbomb:
                try:
                    rows = statsbomb.fetch(comp)
                    db.upsert_matches(conn, rows)
                    log.info("statsbomb %s: %d matches", comp.code, len(rows))
                except Exception as e:  # one source failing should not stop the rest
                    log.warning("statsbomb %s failed: %s", comp.code, e)
        try:
            ids = fbref.discover_ids(COMPETITIONS)
        except Exception as e:
            log.warning("FBref unreachable (%s); only pinned ids will be tried", e)
            ids = {c.code: c.fbref_id for c in COMPETITIONS if c.fbref_id}
        for comp in COMPETITIONS:
            if comp.code not in ids:
                log.warning("fbref: no competition id found for %s", comp.code)
                continue
            try:
                rows = fbref.fetch(comp, ids[comp.code], seasons)
                db.upsert_matches(conn, rows)
                conn.commit()
                log.info("fbref %s: %d matches", comp.code, len(rows))
            except Exception as e:
                log.warning("fbref %s failed: %s", comp.code, e)


def _rows(conn, before=None):
    q = "SELECT * FROM matches" + (" WHERE date < ?" if before else "")
    return [dict(r) for r in conn.execute(q, (before,) if before else ())]


def predict(days_ahead: int = 14, today: date | None = None):
    today = today or date.today()
    with db.connect() as conn:
        fitted = model.fit(_rows(conn), today)
        upcoming = conn.execute(
            "SELECT * FROM matches WHERE home_goals IS NULL AND date >= ? AND date <= ?",
            (today.isoformat(), (today + timedelta(days=days_ahead)).isoformat()),
        ).fetchall()
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for m in upcoming:
            lam, mu = fitted.expected_goals(m["competition"], m["home_team"], m["away_team"], bool(m["neutral"]))
            grid = fitted.score_matrix(lam, mu)
            conn.execute(
                "INSERT OR REPLACE INTO predictions VALUES (?,?,?,?,?,?,?)",
                (m["match_id"], now, round(lam, 3), round(mu, 3), json.dumps(markets(grid)),
                 json.dumps(top_scores(grid)), fitted.confidence(m["home_team"], m["away_team"])),
            )
        log.info("wrote %d predictions", len(upcoming))
        return len(upcoming)


def backtest(start: str, refit_every_days: int = 30):
    """Walk forward through played matches from `start`, refitting monthly, and score the 1X2 and O2.5 calls."""
    with db.connect() as conn:
        allrows = sorted(_rows(conn), key=lambda r: r["date"])
    test = [r for r in allrows if r["date"] >= start and r["home_goals"] is not None]
    if not test:
        print("No played matches after", start)
        return {}
    brier, logloss, hits, ou_hits, n = 0.0, 0.0, 0, 0, 0
    fitted, fitted_on = None, None
    for r in test:
        d = date.fromisoformat(r["date"])
        if fitted is None or (d - fitted_on).days >= refit_every_days:
            fitted, fitted_on = model.fit([x for x in allrows if x["date"] < r["date"]], d), d
        lam, mu = fitted.expected_goals(r["competition"], r["home_team"], r["away_team"], bool(r["neutral"]))
        mk = markets(fitted.score_matrix(lam, mu))
        probs = np.array([mk["1"], mk["X"], mk["2"]])
        outcome = 0 if r["home_goals"] > r["away_goals"] else 1 if r["home_goals"] == r["away_goals"] else 2
        actual = np.eye(3)[outcome]
        brier += ((probs - actual) ** 2).sum()
        logloss += -np.log(max(probs[outcome], 1e-9))
        hits += int(probs.argmax() == outcome)
        ou_hits += int((mk["O2.5"] >= 0.5) == (r["home_goals"] + r["away_goals"] >= 3))
        n += 1
    result = {"matches": n, "1x2_accuracy": round(hits / n, 3), "1x2_brier": round(brier / n, 4),
              "1x2_logloss": round(logloss / n, 4), "ou25_accuracy": round(ou_hits / n, 3)}
    print(json.dumps(result, indent=2))
    return result


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["refresh", "predict", "daily", "backtest"])
    ap.add_argument("--seasons", type=int, default=HISTORY_SEASONS)
    ap.add_argument("--start", default=(date.today() - timedelta(days=365)).isoformat())
    a = ap.parse_args()
    if a.command in ("refresh", "daily"):
        refresh(a.seasons)
    if a.command in ("predict", "daily"):
        predict()
    if a.command == "backtest":
        backtest(a.start)


if __name__ == "__main__":
    main()
