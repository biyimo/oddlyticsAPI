"""Turn a score grid into every tip the app shows."""
import numpy as np


def markets(m: np.ndarray) -> dict:
    n = m.shape[0]
    h, a = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
    total = h + a
    p = lambda mask: round(float(m[mask].sum()), 4)
    one, draw, two = p(h > a), p(h == a), p(h < a)
    return {
        "1": one, "X": draw, "2": two,
        "H1": p(h - a >= 2),          # home wins by at least 2
        "H2": p(a - h >= 2),          # away wins by at least 2
        "1X": round(one + draw, 4), "X2": round(draw + two, 4),
        "BTTS": p((h > 0) & (a > 0)), "No BTTS": p((h == 0) | (a == 0)),
        "O1.5": p(total >= 2), "O2.5": p(total >= 3), "O3.5": p(total >= 4),
        "U1.5": p(total <= 1), "U2.5": p(total <= 2), "U3.5": p(total <= 3),
        "HS": p(h >= 1), "AS": p(a >= 1),
        "HS2+": p(h >= 2), "AS2+": p(a >= 2),
    }


def top_scores(m: np.ndarray, k: int = 5) -> list:
    flat = np.argsort(m, axis=None)[::-1][:k]
    return [[f"{i // m.shape[1]}-{i % m.shape[1]}", round(float(m.flat[i]), 4)] for i in flat]


def best_tip(mk: dict) -> dict:
    """The single most likely tip, ignoring near-certain safe bets (over 0.5-type markets)."""
    candidates = {k: v for k, v in mk.items() if v < 0.9}
    k = max(candidates, key=candidates.get)
    return {"tip": k, "probability": mk[k]}
