"""Live (in-play) win probability for football from the pre-match model.

Goals in the time left are modelled as Poisson with the pre-match rates scaled by
the share of scoring intensity still to come:

    cumulative intensity  I(t) = t + a * t^2 / 180      (a = 0.25: late goals ~25% likelier)
    remaining share       s(t) = (I(T) - I(t)) / I(90),   T = 90 + expected stoppage (~5 min)
    lambda_rem = lambda_pre * s(t) * red_card_factor,   mu_rem likewise

Each red card multiplies the short-handed side's remaining rate by 0.7 and the
opponent's by 1.15. The final score distribution is the current score plus the
remaining-goals matrix, from which 1X2, next goal and totals follow.
"""

from __future__ import annotations

import numpy as np
from scipy.stats import poisson

LATE_FACTOR = 0.25
STOPPAGE = 5.0
RED_SELF, RED_OPP = 0.70, 1.15


def _intensity(t: float) -> float:
    return t + LATE_FACTOR * t * t / 180.0


def remaining_share(minute: float) -> float:
    """Share of a full match's scoring intensity still to come after `minute`."""
    t = min(max(minute, 0.0), 90.0 + STOPPAGE)
    return max(0.0, (_intensity(90.0 + STOPPAGE) - _intensity(t)) / _intensity(90.0))


def live_probabilities(lam: float, mu: float, minute: float, home_goals: int, away_goals: int,
                       home_reds: int = 0, away_reds: int = 0, max_extra: int = 8) -> dict:
    """1X2, next goal and over/under (on the final total) given the live state."""
    share = remaining_share(minute)
    lam_r = lam * share * (RED_SELF ** home_reds) * (RED_OPP ** away_reds)
    mu_r = mu * share * (RED_SELF ** away_reds) * (RED_OPP ** home_reds)
    g = np.arange(max_extra + 1)
    extra = np.outer(poisson.pmf(g, lam_r), poisson.pmf(g, mu_r))
    extra /= extra.sum()
    i, j = np.indices(extra.shape)
    fh, fa = i + home_goals, j + away_goals
    p_none = float(np.exp(-(lam_r + mu_r)))
    total = fh + fa
    out = {
        "minute": minute,
        "remaining_share": round(share, 4),
        "rates_remaining": {"home": round(lam_r, 4), "away": round(mu_r, 4)},
        "1x2": {"home": float(extra[fh > fa].sum()), "draw": float(extra[fh == fa].sum()),
                "away": float(extra[fh < fa].sum())},
        "next_goal": {
            "home": (1 - p_none) * lam_r / (lam_r + mu_r) if lam_r + mu_r > 0 else 0.0,
            "none": p_none,
            "away": (1 - p_none) * mu_r / (lam_r + mu_r) if lam_r + mu_r > 0 else 0.0,
        },
        "totals": {f"{line:g}": float(extra[total > line].sum()) for line in (0.5, 1.5, 2.5, 3.5, 4.5)},
    }
    return out
