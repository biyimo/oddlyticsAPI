"""Dixon-Coles goals model.

Every team gets an attack and a defence rating; each competition gets its own home
advantage. From those we get expected goals for both sides, then the probability of
every scoreline. All tips (1X2, BTTS, over/under, ...) are sums over that score grid.

Older matches count less (time decay), and xG is blended with real goals where a
source has it, because xG is a steadier signal of team strength.
"""
from dataclasses import dataclass
from datetime import date

import numpy as np
from scipy.optimize import minimize
from scipy.stats import poisson

from .teams import normalise

MAX_GOALS = 10
HALF_LIFE_DAYS = 240        # a match this old counts half as much as one played today
XG_WEIGHT = 0.4             # share of xG in the "goals" target when xG exists
RIDGE = 0.05                # pulls teams with few matches towards average


def _dc_tau(x, y, lam, mu, rho):
    """Dixon-Coles correction for the low-scoring results 0-0, 1-0, 0-1, 1-1."""
    t = np.ones_like(lam)
    t = np.where((x == 0) & (y == 0), 1 - lam * mu * rho, t)
    t = np.where((x == 0) & (y == 1), 1 + lam * rho, t)
    t = np.where((x == 1) & (y == 0), 1 + mu * rho, t)
    t = np.where((x == 1) & (y == 1), 1 - rho, t)
    return np.clip(t, 1e-6, None)


@dataclass
class FittedModel:
    teams: dict           # normalised name -> index
    comps: dict           # competition code -> index
    attack: np.ndarray
    defence: np.ndarray
    home_adv: np.ndarray
    base: float
    rho: float
    games_played: dict    # normalised name -> weighted match count

    def expected_goals(self, comp, home, away, neutral=False):
        h, a = normalise(home), normalise(away)
        ah = self.attack[self.teams[h]] if h in self.teams else 0.0
        dh = self.defence[self.teams[h]] if h in self.teams else 0.0
        aa = self.attack[self.teams[a]] if a in self.teams else 0.0
        da = self.defence[self.teams[a]] if a in self.teams else 0.0
        ha = 0.0 if neutral else self.home_adv[self.comps[comp]] if comp in self.comps else float(np.mean(self.home_adv))
        lam = np.exp(self.base + ha + ah + da)
        mu = np.exp(self.base + aa + dh)
        return float(lam), float(mu)

    def score_matrix(self, lam, mu):
        g = np.arange(MAX_GOALS + 1)
        m = np.outer(poisson.pmf(g, lam), poisson.pmf(g, mu))
        x, y = np.meshgrid(g, g, indexing="ij")
        m *= _dc_tau(x, y, np.full_like(m, lam), np.full_like(m, mu), self.rho)
        return m / m.sum()

    def confidence(self, home, away):
        n = min(self.games_played.get(normalise(home), 0), self.games_played.get(normalise(away), 0))
        return "high" if n >= 15 else "medium" if n >= 6 else "low"


def fit(matches, today: date | None = None) -> FittedModel:
    """matches: list of dicts/rows with competition, date, home_team, away_team, goals, optional xg, neutral."""
    played = [m for m in matches if m["home_goals"] is not None and m["away_goals"] is not None]
    if not played:
        raise ValueError("No played matches to fit on")
    today = today or date.today()
    teams, comps = {}, {}
    for m in played:
        for t in (normalise(m["home_team"]), normalise(m["away_team"])):
            teams.setdefault(t, len(teams))
        comps.setdefault(m["competition"], len(comps))

    hi = np.array([teams[normalise(m["home_team"])] for m in played])
    ai = np.array([teams[normalise(m["away_team"])] for m in played])
    ci = np.array([comps[m["competition"]] for m in played])
    neutral = np.array([1 if m["neutral"] else 0 for m in played])
    hg = np.array([m["home_goals"] for m in played], dtype=float)
    ag = np.array([m["away_goals"] for m in played], dtype=float)

    def blend(goals, xg):
        return goals if xg is None else (1 - XG_WEIGHT) * goals + XG_WEIGHT * xg
    hy = np.array([blend(m["home_goals"], m["home_xg"]) for m in played])
    ay = np.array([blend(m["away_goals"], m["away_xg"]) for m in played])
    age = np.array([(today - date.fromisoformat(m["date"])).days for m in played], dtype=float)
    w = 0.5 ** (np.clip(age, 0, None) / HALF_LIFE_DAYS)

    nt, nc = len(teams), len(comps)
    # Integer goals for the Dixon-Coles low-score correction only.
    hx, ax = hg.astype(int), ag.astype(int)

    def unpack(p):
        return p[:nt], p[nt:2 * nt], p[2 * nt:2 * nt + nc], p[-2], p[-1]

    def nll(p):
        att, dfn, hadv, base, rho = unpack(p)
        lam = np.exp(base + hadv[ci] * (1 - neutral) + att[hi] + dfn[ai])
        mu = np.exp(base + att[ai] + dfn[hi])
        # Poisson log-likelihood written for real-valued targets (blended goals/xG).
        ll = hy * np.log(lam) - lam + ay * np.log(mu) - mu
        ll += np.log(_dc_tau(hx, ax, lam, mu, rho))
        return -(w * ll).sum() + RIDGE * w.sum() / nt * ((att ** 2).sum() + (dfn ** 2).sum())

    p0 = np.zeros(2 * nt + nc + 2)
    p0[2 * nt:2 * nt + nc] = 0.25
    p0[-2] = 0.1
    bounds = [(-3, 3)] * (2 * nt) + [(-0.5, 1.0)] * nc + [(-2, 2), (-0.2, 0.2)]
    res = minimize(nll, p0, method="L-BFGS-B", bounds=bounds)
    att, dfn, hadv, base, rho = unpack(res.x)

    games = {}
    for m, wt in zip(played, w):
        for t in (normalise(m["home_team"]), normalise(m["away_team"])):
            games[t] = games.get(t, 0) + wt
    return FittedModel(teams, comps, att, dfn, hadv, float(base), float(rho), games)
