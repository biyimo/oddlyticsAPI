"""Daily job: pull data, fit the model, store predictions for upcoming matches.

    python -m oddlytics.pipeline refresh      # fetch data (API-Football, FBref for gaps, StatsBomb xG)
    python -m oddlytics.pipeline check-apifootball   # confirm league ids and seasons on your key
    python -m oddlytics.pipeline predict      # fit model, write predictions
    python -m oddlytics.pipeline odds         # pre-match odds for the next days (API-Football)
    python -m oddlytics.pipeline daily        # refresh + predict + odds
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
from .sources import apifootball, csvfiles, fbref, statsbomb, thesportsdb

log = logging.getLogger("oddlytics")


def _has_source(conn, comp_code, source):
    return conn.execute("SELECT 1 FROM matches WHERE competition = ? AND source = ? LIMIT 1",
                        (comp_code, source)).fetchone() is not None


def merge_xg(conn, rows):
    """Attach xG from another source to matches we already have (same competition, date and teams).
    Rows that match nothing are inserted as new matches."""
    from .teams import normalise
    new = []
    for r in rows:
        key = (normalise(r["home_team"]), normalise(r["away_team"]))
        hit = None
        for m in conn.execute("SELECT match_id, home_team, away_team FROM matches WHERE competition = ? AND date = ?",
                              (r["competition"], r["date"])):
            if (normalise(m["home_team"]), normalise(m["away_team"])) == key:
                hit = m["match_id"]
                break
        if hit:
            conn.execute("UPDATE matches SET home_xg = COALESCE(?, home_xg), away_xg = COALESCE(?, away_xg) WHERE match_id = ?",
                         (r.get("home_xg"), r.get("away_xg"), hit))
        else:
            new.append(r)
    db.upsert_matches(conn, new)
    return len(rows) - len(new)


def refresh(seasons: int = HISTORY_SEASONS, use_fbref: bool | None = None):
    """Pull data. API-Football is the main feed. FBref only fills competitions API-Football has no
    data for (so the same match is never counted twice). StatsBomb adds xG to matches we already have."""
    import os
    if use_fbref is None:
        use_fbref = os.environ.get("ODDLYTICS_USE_FBREF", "1") == "1"
    with db.connect() as conn:
        # 0. Your own CSV files in data/manual/ (always read first, never needs the internet)
        rows, problems = csvfiles.read()
        for p in problems:
            log.warning("manual csv: %s", p)
        db.upsert_matches(conn, rows)
        log.info("manual csv: %d matches", len(rows))

        # 1. API-Football
        try:
            client = apifootball.Client()
        except apifootball.ApiFootballError as e:
            client = None
            log.warning("API-Football skipped: %s", e)
        if client:
            for comp in COMPETITIONS:
                try:
                    rows = apifootball.fetch(client, comp, seasons)
                    db.upsert_matches(conn, rows)
                    conn.commit()
                    log.info("api-football %s: %d matches", comp.code, len(rows))
                except apifootball.QuotaExceeded as e:
                    log.warning("api-football daily limit reached (%s); skipping the rest until tomorrow", e)
                    break
                except Exception as e:  # one competition failing should not stop the rest
                    log.warning("api-football %s failed: %s", comp.code, e)
            log.info("api-football requests used this run: %d", client.calls)

        # 1b. TheSportsDB (paid key only), for competitions with no data from the sources above
        def gaps_now():
            return [c for c in COMPETITIONS
                    if not any(_has_source(conn, c.code, src) for src in ("api-football", "manual", "thesportsdb"))]
        try:
            tsdb = thesportsdb.Client()
        except thesportsdb.TheSportsDBError as e:
            tsdb = None
            log.info("TheSportsDB skipped: %s", e)
        if tsdb:
            for comp in gaps_now():
                try:
                    rows = thesportsdb.fetch(tsdb, comp, seasons)
                    db.upsert_matches(conn, rows)
                    conn.commit()
                    log.info("thesportsdb %s: %d matches", comp.code, len(rows))
                except Exception as e:
                    log.warning("thesportsdb %s failed: %s", comp.code, e)

        # 2. FBref, only for competitions still without data
        gaps = gaps_now()
        if use_fbref and gaps:
            try:
                ids = fbref.discover_ids(gaps)
            except Exception as e:
                log.warning("FBref unreachable (%s); only pinned ids will be tried", e)
                ids = {c.code: c.fbref_id for c in gaps if c.fbref_id}
            for comp in gaps:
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

        # 3. StatsBomb xG
        for comp in COMPETITIONS:
            if comp.statsbomb:
                try:
                    rows = statsbomb.fetch(comp)
                    merged = merge_xg(conn, rows)
                    log.info("statsbomb %s: %d matches (%d merged into existing)", comp.code, len(rows), merged)
                except Exception as e:
                    log.warning("statsbomb %s failed: %s", comp.code, e)


def refresh_odds(days: int | None = None, max_requests: int | None = None):
    """Pre-match odds from API-Football for upcoming matches we have. Capped so odds never use up the
    daily quota: ODDLYTICS_ODDS_DAYS (default 2) and ODDLYTICS_ODDS_MAX_REQUESTS (default 30).
    ODDLYTICS_ODDS_BOOKMAKER picks a bookmaker by name when it has prices (default Bet365)."""
    import os
    days = days if days is not None else int(os.environ.get("ODDLYTICS_ODDS_DAYS", "2"))
    budget = max_requests if max_requests is not None else int(os.environ.get("ODDLYTICS_ODDS_MAX_REQUESTS", "30"))
    preferred = os.environ.get("ODDLYTICS_ODDS_BOOKMAKER", "Bet365")
    if days <= 0 or budget <= 0:
        return 0
    try:
        client = apifootball.Client()
    except apifootball.ApiFootballError as e:
        log.warning("odds skipped: %s", e)
        return 0
    stored = 0
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db.connect() as conn:
        today = date.today().isoformat()
        for comp in COMPETITIONS:
            # Only leagues with upcoming API-Football matches in the window are worth a request.
            if not conn.execute(
                "SELECT 1 FROM matches WHERE competition = ? AND source = 'api-football' AND home_goals IS NULL "
                "AND date BETWEEN ? AND ? LIMIT 1",
                (comp.code, today, (date.today() + timedelta(days=days - 1)).isoformat()),
            ).fetchone():
                continue
            left = budget - client.calls
            if left <= 0:
                log.info("odds: request budget (%d) used", budget)
                break
            try:
                rows = apifootball.fetch_odds(client, comp, days, left, preferred)
            except apifootball.QuotaExceeded as e:
                log.warning("odds: daily limit reached (%s)", e)
                break
            except Exception as e:
                log.warning("odds %s failed: %s", comp.code, e)
                continue
            for o in rows:
                if conn.execute("SELECT 1 FROM matches WHERE match_id = ?", (o["match_id"],)).fetchone():
                    conn.execute("INSERT OR REPLACE INTO odds VALUES (?,?,?,?)",
                                 (o["match_id"], o["bookmaker"], now, json.dumps(o["prices"])))
                    stored += 1
            conn.commit()
            log.info("odds %s: %d matches", comp.code, len(rows))
    log.info("odds stored: %d (requests used: %d)", stored, client.calls)
    return stored


def check_apifootball():
    """Confirm each league id points at the right competition, and which seasons the key can read."""
    client = apifootball.Client()
    for comp in COMPETITIONS:
        lid = apifootball.LEAGUE_IDS[comp.code]
        try:
            info = client.league(lid)
            seasons = [s["year"] for s in info["seasons"]]
            current = [s["year"] for s in info["seasons"] if s.get("current")]
            print(f"{comp.code:6} id={lid:<4} {info['league']['name']} ({info['country']['name']})  "
                  f"seasons {min(seasons)}-{max(seasons)} current={current}")
        except Exception as e:
            print(f"{comp.code:6} id={lid:<4} ERROR {e}")
    print(f"requests used: {client.calls}")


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
    ap.add_argument("command", choices=["refresh", "predict", "odds", "daily", "backtest", "check-apifootball"])
    ap.add_argument("--seasons", type=int, default=HISTORY_SEASONS)
    ap.add_argument("--start", default=(date.today() - timedelta(days=365)).isoformat())
    a = ap.parse_args()
    if a.command in ("refresh", "daily"):
        refresh(a.seasons)
    if a.command in ("predict", "daily"):
        predict()
    if a.command in ("odds", "daily"):
        refresh_odds()
    if a.command == "check-apifootball":
        check_apifootball()
    if a.command == "backtest":
        backtest(a.start)


if __name__ == "__main__":
    main()
