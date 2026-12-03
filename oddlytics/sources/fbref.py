"""FBref (https://fbref.com) schedules: fixtures and results, plus xG where FBref has it.

FBref allows about 10 requests a minute, so we wait between requests. FBref's terms
restrict commercial scraping: check them before charging for this API.
"""
import re
import time
from io import StringIO

import pandas as pd
import requests

BASE = "https://fbref.com"
DELAY_SECONDS = 7
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; oddlytics-data/0.1)"}

_session = requests.Session()
_session.headers.update(HEADERS)
_last = 0.0


def _get(url: str) -> str:
    global _last
    wait = DELAY_SECONDS - (time.time() - _last)
    if wait > 0:
        time.sleep(wait)
    resp = _session.get(url, timeout=60)
    _last = time.time()
    resp.raise_for_status()
    return resp.text


def discover_ids(competitions) -> dict:
    """Find FBref competition ids by name from the competitions index page."""
    html = _get(f"{BASE}/en/comps/")
    # Links look like /en/comps/52/history/Premiership-Seasons
    links = re.findall(r'href="/en/comps/(\d+)/history/[^"]*"[^>]*>([^<]+)</a>', html)
    found = {}
    for comp in competitions:
        if comp.fbref_id:
            found[comp.code] = comp.fbref_id
            continue
        for cid, label in links:
            if label.strip() in comp.fbref_names:
                # Names like "Premier League" exist in many countries: check the country on the row.
                row = html[html.find(f"/en/comps/{cid}/history/"):][:1500]
                if comp.kind != "league" or comp.country in row:
                    found[comp.code] = int(cid)
                    break
    return found


def season_urls(fbref_id: int, limit: int) -> list[tuple[str, str]]:
    """Return [(season_label, schedule_url)] newest first."""
    html = _get(f"{BASE}/en/comps/{fbref_id}/history/")
    seasons = re.findall(rf'href="(/en/comps/{fbref_id}/(\d{{4}}(?:-\d{{4}})?)/[^"]*-Stats)"', html)
    out, seen = [], set()
    for path, label in seasons:
        if label in seen:
            continue
        seen.add(label)
        sched = path.replace(f"/{label}/", f"/{label}/schedule/").replace("-Stats", "-Scores-and-Fixtures")
        out.append((label, BASE + sched))
    if not out:  # some competitions only expose the current season
        out.append(("current", f"{BASE}/en/comps/{fbref_id}/schedule/"))
    return out[:limit]


def parse_schedule(html: str, competition, season: str) -> list[dict]:
    from ..teams import match_id
    # FBref hides some tables inside HTML comments.
    html = html.replace("<!--", "").replace("-->", "")
    tables = pd.read_html(StringIO(html), attrs={"class": re.compile("stats_table")}) if "stats_table" in html else []
    rows = []
    for df in tables:
        if not {"Home", "Away", "Date"}.issubset(df.columns):
            continue
        cols = list(df.columns)
        xg_cols = [i for i, c in enumerate(cols) if str(c).startswith("xG")]
        for rec in df.itertuples(index=False):
            r = dict(zip(cols, rec))
            if not isinstance(r.get("Home"), str) or not isinstance(r.get("Date"), str):
                continue
            home, away = r["Home"].strip(), r["Away"].strip()
            # International pages prefix/suffix country codes, e.g. "Nigeria ng" / "ng Nigeria"
            home = re.sub(r"\s+[a-z]{2,3}$", "", home)
            away = re.sub(r"^[a-z]{2,3}\s+", "", away)
            hg = ag = None
            score = r.get("Score")
            if isinstance(score, str):
                m = re.match(r"\s*(?:\(\d+\)\s*)?(\d+)\s*[–-]\s*(\d+)", score)
                if m:
                    hg, ag = int(m.group(1)), int(m.group(2))
            hxg = rec[xg_cols[0]] if len(xg_cols) >= 1 else None
            axg = rec[xg_cols[1]] if len(xg_cols) >= 2 else None
            rows.append({
                "match_id": match_id(competition.code, r["Date"], home, away),
                "competition": competition.code,
                "season": season,
                "date": r["Date"],
                "home_team": home,
                "away_team": away,
                "home_goals": hg,
                "away_goals": ag,
                "home_xg": float(hxg) if pd.notna(hxg) else None,
                "away_xg": float(axg) if pd.notna(axg) else None,
                "neutral": 1 if competition.kind == "international" else 0,
                "source": "fbref",
            })
    return rows


def fetch(competition, fbref_id: int, seasons: int) -> list[dict]:
    rows = []
    for label, url in season_urls(fbref_id, seasons):
        rows.extend(parse_schedule(_get(url), competition, label))
    return rows
