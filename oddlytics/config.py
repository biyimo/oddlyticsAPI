"""Competitions covered by the Oddlytics API and where their data comes from."""
from dataclasses import dataclass, field
import os
from pathlib import Path

DB_PATH = Path(os.environ.get("ODDLYTICS_DB", Path(__file__).resolve().parent.parent / "data" / "oddlytics.db"))


@dataclass(frozen=True)
class Competition:
    code: str               # our own short code, used in the API
    name: str
    country: str
    kind: str               # "league", "club_cup" or "international"
    fbref_names: tuple      # names to look for on https://fbref.com/en/comps/
    fbref_id: int | None = None   # pinned FBref id when known; otherwise discovered by name
    statsbomb: tuple = field(default_factory=tuple)  # (competition_id, season_id) pairs


COMPETITIONS = [
    Competition("NGA1", "Nigeria Premier Football League", "Nigeria", "league", ("NPFL", "Nigeria Premier Football League", "Nigerian Professional Football League")),
    Competition("RSA1", "South African Premiership", "South Africa", "league", ("Premiership", "Premier Division", "Premier Soccer League"), fbref_id=52),
    Competition("EGY1", "Egyptian Premier League", "Egypt", "league", ("Egyptian Premier League", "Premier League")),
    Competition("MAR1", "Botola Pro", "Morocco", "league", ("Botola Pro", "Botola")),
    Competition("ALG1", "Algerian Ligue 1", "Algeria", "league", ("Ligue Professionnelle 1", "Algerian Ligue 1", "Ligue 1")),
    Competition("GHA1", "Ghana Premier League", "Ghana", "league", ("Ghana Premier League", "Premier League")),
    Competition("TUN1", "Tunisian Ligue 1", "Tunisia", "league", ("Ligue Professionnelle 1", "Tunisian Ligue 1", "Ligue 1")),
    Competition("CAFCL", "CAF Champions League", "Africa", "club_cup", ("CAF Champions League",)),
    Competition("CAFCC", "CAF Confederation Cup", "Africa", "club_cup", ("CAF Confederation Cup",)),
    Competition("AFCON", "Africa Cup of Nations", "Africa", "international", ("Africa Cup of Nations",), statsbomb=((1267, 107),)),
]

BY_CODE = {c.code: c for c in COMPETITIONS}

# How many past seasons to pull per competition when backfilling history.
HISTORY_SEASONS = int(os.environ.get("ODDLYTICS_HISTORY_SEASONS", "4"))
