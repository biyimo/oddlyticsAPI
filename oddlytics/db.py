"""SQLite storage. One file keeps hosting free and simple."""
import sqlite3
from contextlib import contextmanager
from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    match_id     TEXT PRIMARY KEY,
    competition  TEXT NOT NULL,
    season       TEXT,
    date         TEXT NOT NULL,           -- ISO date, YYYY-MM-DD
    home_team    TEXT NOT NULL,
    away_team    TEXT NOT NULL,
    home_goals   INTEGER,                 -- NULL until played
    away_goals   INTEGER,
    home_xg      REAL,
    away_xg      REAL,
    neutral      INTEGER NOT NULL DEFAULT 0,
    source       TEXT NOT NULL,
    kickoff      TEXT                     -- ISO 8601 date-time with UTC offset, NULL when unknown
);
CREATE INDEX IF NOT EXISTS ix_matches_comp_date ON matches(competition, date);

CREATE TABLE IF NOT EXISTS predictions (
    match_id     TEXT PRIMARY KEY REFERENCES matches(match_id),
    generated_at TEXT NOT NULL,
    home_xg      REAL NOT NULL,
    away_xg      REAL NOT NULL,
    markets      TEXT NOT NULL,           -- JSON: {"1": 0.45, "X": 0.28, ...}
    top_scores   TEXT NOT NULL,           -- JSON list of [score, probability]
    confidence   TEXT NOT NULL            -- "low" / "medium" / "high" (data quality)
);

CREATE TABLE IF NOT EXISTS odds (
    match_id     TEXT PRIMARY KEY REFERENCES matches(match_id),
    bookmaker    TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    prices       TEXT NOT NULL            -- JSON: {"1": 1.85, "X": 3.4, "O2.5": 2.1, ...} decimal prices, same tip codes as markets
);

CREATE TABLE IF NOT EXISTS api_keys (
    key_hash     TEXT PRIMARY KEY,
    prefix       TEXT NOT NULL,
    label        TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    revoked      INTEGER NOT NULL DEFAULT 0,
    daily_limit  INTEGER NOT NULL DEFAULT 1000
);

CREATE TABLE IF NOT EXISTS api_usage (
    key_hash     TEXT NOT NULL,
    day          TEXT NOT NULL,
    calls        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (key_hash, day)
);
"""


@contextmanager
def connect(path=None):
    conn = sqlite3.connect(str(path or DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _migrate(conn):
    """Add columns that older database files don't have yet."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(matches)")}
    if "kickoff" not in cols:
        conn.execute("ALTER TABLE matches ADD COLUMN kickoff TEXT")


def upsert_matches(conn, rows):
    """rows: iterable of dicts with the matches columns. Played results never get overwritten by blanks."""
    conn.executemany(
        """INSERT INTO matches (match_id, competition, season, date, home_team, away_team,
                                home_goals, away_goals, home_xg, away_xg, neutral, source, kickoff)
           VALUES (:match_id, :competition, :season, :date, :home_team, :away_team,
                   :home_goals, :away_goals, :home_xg, :away_xg, :neutral, :source, :kickoff)
           ON CONFLICT(match_id) DO UPDATE SET
               date = excluded.date,
               kickoff = COALESCE(excluded.kickoff, matches.kickoff),
               home_goals = COALESCE(excluded.home_goals, matches.home_goals),
               away_goals = COALESCE(excluded.away_goals, matches.away_goals),
               home_xg = COALESCE(excluded.home_xg, matches.home_xg),
               away_xg = COALESCE(excluded.away_xg, matches.away_xg)""",
        [{"home_xg": None, "away_xg": None, "neutral": 0, "season": None, "kickoff": None, **r} for r in rows],
    )
