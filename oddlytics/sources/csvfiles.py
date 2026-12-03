"""Results and fixtures you add yourself, as CSV files in data/manual/.

Columns (header row required):
    competition,date,home_team,away_team,home_goals,away_goals
- competition: one of NGA1, RSA1, EGY1, MAR1, ALG1, GHA1, TUN1, CAFCL, CAFCC, AFCON
- date: YYYY-MM-DD (DD/MM/YYYY also accepted)
- home_goals / away_goals: leave both empty for a match not played yet
Optional columns: season, neutral (1 for a neutral ground), home_xg, away_xg,
    time (kick-off as HH:MM, Lagos time, e.g. 16:00).
Use the same spelling for a team every time.
"""
import csv
from datetime import datetime
from pathlib import Path

from ..config import BY_CODE
from ..teams import match_id

MANUAL_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "manual"


def _date(s: str) -> str:
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    raise ValueError(f"unrecognised date {s!r}")


def _kickoff(day: str, s: str | None) -> str | None:
    s = (s or "").strip()
    if not s:
        return None
    t = datetime.strptime(s, "%H:%M")   # raises ValueError for a bad time
    return f"{day}T{t:%H:%M}:00+01:00"   # Lagos time (WAT, no daylight saving)


def _int(s):
    s = (s or "").strip()
    return int(s) if s else None


def _float(s):
    s = (s or "").strip()
    return float(s) if s else None


def read(folder: Path = MANUAL_DIR) -> tuple[list[dict], list[str]]:
    """Return (rows, problems). Bad lines are reported, not fatal."""
    rows, problems = [], []
    for path in sorted(Path(folder).glob("*.csv")):
        with open(path, newline="", encoding="utf-8-sig") as fh:
            for n, r in enumerate(csv.DictReader(fh), start=2):
                r = {(k or "").strip().lower(): (v or "") for k, v in r.items()}
                try:
                    comp = r["competition"].strip().upper()
                    if comp not in BY_CODE:
                        raise ValueError(f"unknown competition {comp!r}")
                    day = _date(r["date"])
                    home, away = r["home_team"].strip(), r["away_team"].strip()
                    if not home or not away:
                        raise ValueError("missing team name")
                    hg, ag = _int(r.get("home_goals")), _int(r.get("away_goals"))
                    if (hg is None) != (ag is None):
                        raise ValueError("fill in both scores or neither")
                    neutral = r.get("neutral", "").strip()
                    rows.append({
                        "match_id": match_id(comp, day, home, away),
                        "competition": comp,
                        "season": r.get("season", "").strip() or None,
                        "date": day,
                        "kickoff": _kickoff(day, r.get("time")),
                        "home_team": home,
                        "away_team": away,
                        "home_goals": hg,
                        "away_goals": ag,
                        "home_xg": _float(r.get("home_xg")),
                        "away_xg": _float(r.get("away_xg")),
                        "neutral": int(neutral) if neutral else (1 if BY_CODE[comp].kind == "international" else 0),
                        "source": "manual",
                    })
                except (KeyError, ValueError) as e:
                    problems.append(f"{path.name} line {n}: {e}")
    return rows, problems
