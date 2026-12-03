# Oddlytics Football Prediction API

Match predictions for 10 African competitions, served behind your own API keys.

| Code | Competition |
|---|---|
| NGA1 | Nigeria Premier Football League |
| RSA1 | South African Premiership |
| EGY1 | Egyptian Premier League |
| MAR1 | Botola Pro (Morocco) |
| ALG1 | Algerian Ligue 1 |
| GHA1 | Ghana Premier League |
| TUN1 | Tunisian Ligue 1 |
| CAFCL | CAF Champions League |
| CAFCC | CAF Confederation Cup |
| AFCON | Africa Cup of Nations |

## Tips returned for every match

`1`, `X`, `2`, `H1` (home wins by 2+), `H2` (away wins by 2+), `1X`, `X2`, `BTTS`, `No BTTS`,
`O1.5`, `O2.5`, `O3.5`, `U1.5`, `U2.5`, `U3.5`, `HS`, `AS`, `HS2+`, `AS2+`, plus expected goals,
the five most likely scores, a `best_tip` and a `confidence` level (how much data we had on both teams).

Values are probabilities between 0 and 1. No model predicts football perfectly; run
`python -m oddlytics.pipeline backtest` to see how accurate it has actually been.

## How it works

1. **Data** (`oddlytics/sources/`):
   - **Your own CSV files** in `data/manual/` (see below). Always read first; needs no website.
   - [API-Football](https://www.api-football.com) is the main feed: fixtures and results for all 10
     competitions. The free plan gives 100 requests a day; a daily run uses about 20.
   - [TheSportsDB](https://www.thesportsdb.com), only with a paid key in `THESPORTSDB_KEY` (the free
     key returns just 15 matches a season, too few to predict from).
   - [FBref](https://fbref.com) fills any competition API-Football returns nothing for.
   - [StatsBomb Open Data](https://github.com/statsbomb/open-data) adds xG to AFCON 2023 matches.
2. **Model** (`oddlytics/model.py`): a Dixon-Coles goals model with attack/defence ratings per team,
   home advantage per competition, time decay and an xG blend where xG exists. It produces a
   probability for every scoreline; `oddlytics/markets.py` turns that into the tips above.
3. **Daily job** (`.github/workflows/daily.yml`): GitHub Actions refreshes data and predictions every
   morning (06:00 Lagos) and commits `data/oddlytics.db`, which redeploys the API. Free.
4. **API** (`oddlytics/api/main.py`): FastAPI, read-only, protected by `X-API-Key`.

## Run it locally

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
export APIFOOTBALL_KEY=your_key                          # Windows: set APIFOOTBALL_KEY=your_key
python -m oddlytics.pipeline check-apifootball           # confirms league ids and seasons (10 requests)
python -m oddlytics.pipeline daily                       # pull data + predict
python -m oddlytics.keys create "my react app"           # prints your API key once
uvicorn oddlytics.api.main:app --reload                  # docs at http://localhost:8000/docs
```

```bash
curl -H "X-API-Key: odl_..." "http://localhost:8000/v1/predictions?competition=NGA1"
```

## Adding results yourself (CSV)

Put one or more `.csv` files in `data/manual/` (copy `TEMPLATE.csv.example`):

```
competition,date,home_team,away_team,home_goals,away_goals
NGA1,2026-11-30,Enyimba,Rangers International,2,1
NGA1,2026-12-07,Kano Pillars,Enyimba,,
```

- Leave both scores empty for upcoming matches: those get predictions.
- Optional `time` column: kick-off as `HH:MM` in Lagos time (e.g. `16:00`).
- Use the same spelling for a team every time.
- The model needs history: aim for at least one full past season per league for useful predictions.
- Competitions with CSV data are not fetched from FBref, so nothing is counted twice.

Then run `python -m oddlytics.pipeline daily`. Bad lines are listed as warnings and skipped.

## Endpoints

| Method | Path | What it returns |
|---|---|---|
| GET | `/health` | Up check (no key) |
| GET | `/v1/competitions` | The 10 competitions |
| GET | `/v1/predictions?competition=&date_from=&date_to=` | Upcoming matches with predictions (default: next 7 days) |
| GET | `/v1/predictions/{match_id}` | One match |
| GET | `/v1/results?competition=&days=7` | Recent results, with the prediction we made if any |
| GET | `/v1/standings?competition=NGA1&season=` | League table for the current (or given) season |

Every match carries `kickoff` (ISO date-time with UTC offset, or `null` when the source gave no time) and,
when we have them, `odds`: `{"bookmaker", "updated_at", "prices": {"1": 1.85, "X": 3.4, "O2.5": 2.1, ...}}`,
decimal prices keyed by the same tip codes as `markets` (`1`, `X`, `2`, `1X`, `X2`, `12`, `BTTS`, `No BTTS`,
`O1.5`-`O3.5`, `U1.5`-`U3.5`).

**Standings** are worked out from the results in the database, so they cost no extra requests but are only as
complete as the results we hold (`matches_counted` says how many were used). Cups return an empty table.

**Odds** come from API-Football's pre-match odds, refreshed by the daily job (`python -m oddlytics.pipeline odds`
runs it alone). To protect the 100-a-day free quota they are capped: `ODDLYTICS_ODDS_DAYS` (default 2: today and
tomorrow) and `ODDLYTICS_ODDS_MAX_REQUESTS` (default 30). `ODDLYTICS_ODDS_BOOKMAKER` (default `Bet365`) is used
when it has prices, otherwise the bookmaker covering the most markets. If your plan doesn't include odds for a
league, that league is logged and skipped.

## Deploy for free

1. Get a free key at [api-football.com](https://www.api-football.com) and add it to this GitHub repo as
   an Actions secret named `APIFOOTBALL_KEY` (Settings > Secrets and variables > Actions).
2. Create a free web service on [Render](https://render.com) from this repo (`render.yaml` is ready).
3. Run `python -m oddlytics.keys create "my react app"` locally, keep the key, and paste the printed
   hash into Render's `ODDLYTICS_KEY_HASHES` environment variable.
4. In the React app, set `VITE_ODDLYTICS_URL` and use `clients/oddlytics.js`.

Revoke a key by removing its hash from `ODDLYTICS_KEY_HASHES`.

## Known limits

- **API-Football free plan:** it may not include every season. If a season is refused, the pipeline
  logs it and keeps the seasons it can read. `check-apifootball` shows what your key sees. The paid
  Pro plan is the upgrade path if you need more.
- **xG:** only AFCON 2023 has real xG (StatsBomb). League predictions use goals only.
- **FBref blocking:** FBref sometimes blocks automated requests. Set `ODDLYTICS_USE_FBREF=0` to skip it.
- **Licences:** FBref's terms restrict commercial scraping, StatsBomb data needs attribution, and
  API-Football's terms apply to how you redistribute its data. Check them before charging for access.
