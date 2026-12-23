"""Elo ratings for football with home advantage, margin-of-victory multiplier and
season regression, plus an ordered-logit mapping from rating difference to 1X2.

Rating update after a match (home h, away a):

    d      = R_h + H - R_a                          rating difference incl. home advantage H
    E_h    = 1 / (1 + 10^(-d / 400))                expected score of the home side
    S_h    = 1, 0.5, 0                              actual score (win, draw, loss)
    G      = ln(|goal_diff| + 1) * 2.2 / (0.001 * d_w + 2.2)    margin-of-victory multiplier
    R_h   += K * G * (S_h - E_h)                    and R_a -= the same amount

G grows with the margin but shrinks when the favourite wins (d_w = rating difference
from the winner's side), so strong teams don't inflate by beating weak ones heavily
(autocorrelation correction from FiveThirtyEight's NFL Elo). Draws use G = 1.

Elo yields an expected score, not three outcome probabilities. Those come from an
ordered logit on x = d / 400:

    P(away)          = sigma(c1 - b*x)
    P(away or draw)  = sigma(c2 - b*x),   c1 < c2
    P(home)          = 1 - sigma(c2 - b*x)

with b, c1, c2 fitted by maximum likelihood on past matches.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit


@dataclass
class EloModel:
    k: float = 20.0
    home_advantage: float = 65.0
    season_regression: float = 0.8
    initial: float = 1500.0
    promoted_rating: float = 1420.0
    ratings: dict[str, float] = field(default_factory=dict)
    season: str | None = None
    # ordered-logit parameters (b, c1, c2); sensible defaults until fitted
    logit: tuple[float, float, float] = (1.8, -0.9, 0.35)

    # ------------------------------------------------------------- ratings
    def rating(self, team: str) -> float:
        """Current rating; unseen teams start at the promoted-team value once ratings exist."""
        if team in self.ratings:
            return self.ratings[team]
        return self.promoted_rating if self.ratings else self.initial

    def diff(self, home: str, away: str) -> float:
        """d = R_home + H - R_away."""
        return self.rating(home) + self.home_advantage - self.rating(away)

    @staticmethod
    def expected(d: float) -> float:
        """E_home = 1 / (1 + 10^(-d/400))."""
        return 1.0 / (1.0 + 10 ** (-d / 400.0))

    @staticmethod
    def mov_multiplier(goal_diff: int, winner_diff: float) -> float:
        """G = ln(|gd| + 1) * 2.2 / (0.001 * d_winner + 2.2); 1 for a draw."""
        if goal_diff == 0:
            return 1.0
        return math.log(abs(goal_diff) + 1) * 2.2 / (0.001 * winner_diff + 2.2)

    def new_season(self, season: str) -> None:
        """Pull every rating part of the way back to the mean: R <- mean + r * (R - mean)."""
        if self.season is not None and season != self.season and self.ratings:
            for t, r in self.ratings.items():
                self.ratings[t] = self.initial + self.season_regression * (r - self.initial)
        self.season = season

    def update(self, home: str, away: str, hg: int, ag: int, season: str | None = None) -> float:
        """Apply one result; returns the rating points moved to the home side."""
        if season is not None:
            self.new_season(season)
        rh, ra = self.rating(home), self.rating(away)
        d = rh + self.home_advantage - ra
        e = self.expected(d)
        s = 1.0 if hg > ag else 0.5 if hg == ag else 0.0
        winner_diff = d if hg > ag else -d
        delta = self.k * self.mov_multiplier(hg - ag, winner_diff) * (s - e)
        self.ratings[home] = rh + delta
        self.ratings[away] = ra - delta
        return delta

    # ----------------------------------------------------------- 1X2 mapping
    def probs(self, home: str, away: str) -> np.ndarray:
        """[P(home), P(draw), P(away)] from the ordered logit on d/400."""
        return ordered_logit_probs(self.diff(home, away) / 400.0, *self.logit)

    def fit_logit(self, x: Iterable[float], outcomes: Iterable[int]) -> None:
        """MLE of (b, c1, c2) given x = d/400 and outcomes (0 home, 1 draw, 2 away)."""
        self.logit = fit_ordered_logit(np.asarray(list(x)), np.asarray(list(outcomes)))


def ordered_logit_probs(x: float | np.ndarray, b: float, c1: float, c2: float) -> np.ndarray:
    """Ordered logit: P(away)=sigma(c1-bx), P(draw)=sigma(c2-bx)-sigma(c1-bx), P(home)=1-sigma(c2-bx)."""
    x = np.asarray(x, dtype=float)
    p_away = expit(c1 - b * x)
    p_away_draw = expit(c2 - b * x)
    out = np.stack([1 - p_away_draw, p_away_draw - p_away, p_away], axis=-1)
    return np.clip(out, 1e-9, 1.0)


def fit_ordered_logit(x: np.ndarray, y: np.ndarray) -> tuple[float, float, float]:
    """Maximise sum log P(y_i | x_i). c2 = c1 + exp(g) keeps the cut points ordered."""
    if len(x) < 30:
        return (1.8, -0.9, 0.35)

    def nll(theta):
        b, c1, g = theta
        p = ordered_logit_probs(x, b, c1, c1 + math.exp(g))
        return -np.log(p[np.arange(len(y)), y]).sum()

    res = minimize(nll, x0=[1.8, -0.9, math.log(1.25)], method="Nelder-Mead",
                   options={"xatol": 1e-4, "fatol": 1e-4, "maxiter": 2000})
    b, c1, g = res.x
    return (float(b), float(c1), float(c1 + math.exp(g)))


def outcome(hg: int, ag: int) -> int:
    """0 home win, 1 draw, 2 away win."""
    return 0 if hg > ag else 1 if hg == ag else 2
