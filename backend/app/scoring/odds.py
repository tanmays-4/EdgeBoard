"""Odds conversion, bookmaker-margin removal (de-vig) and staking maths.

Formats
-------
decimal o (stake included in the return), American A, fractional n/d:
    o = 1 + A/100        (A > 0)        o = 1 + 100/|A|   (A < 0)
    o = 1 + n/d
    implied probability = 1 / o

A bookmaker's implied probabilities sum to more than 1. The excess is the margin
(overround): booksum B = sum_i 1/o_i, margin = B - 1. De-vig methods recover "fair"
probabilities that sum to 1:

* multiplicative (proportional):  p_i = (1/o_i) / B
  Spreads the margin evenly in proportion to each price.

* power:  p_i = (1/o_i)^k  with k chosen so that sum_i p_i = 1  (k > 1 when B > 1)
  Takes relatively more margin from longshots, matching the favourite-longshot bias.

* Shin (1993):  assumes a share z of money comes from insiders who know the result.
  With pi_i = 1/o_i,
      p_i = ( sqrt(z^2 + 4 (1 - z) pi_i^2 / B) - z ) / ( 2 (1 - z) )
  and z solved numerically so that sum_i p_i = 1. Also shifts margin onto longshots,
  and is the usual choice for sharp-book benchmarks.

Staking
-------
Expected value per unit staked at decimal odds o with win probability p:  EV = p*o - 1.
Kelly fraction (maximises long-run log growth) with b = o - 1, q = 1 - p:
    f* = (b*p - q) / b
Quarter Kelly f = 0.25 * f* trades some growth for much lower variance and robustness
to errors in p. Negative values mean "no bet" and are clipped to 0.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
from scipy.optimize import brentq


# --------------------------------------------------------------------------- formats
def american_to_decimal(a: float) -> float:
    if a == 0:
        raise ValueError("American odds cannot be 0")
    return 1 + a / 100 if a > 0 else 1 + 100 / abs(a)


def decimal_to_american(o: float) -> float:
    if o <= 1:
        raise ValueError("decimal odds must exceed 1")
    return (o - 1) * 100 if o >= 2 else -100 / (o - 1)


def fractional_to_decimal(num: float, den: float) -> float:
    return 1 + num / den


def implied(o: float) -> float:
    """Raw implied probability 1/o (still contains the margin)."""
    return 1.0 / o


def booksum(odds: Sequence[float]) -> float:
    """B = sum 1/o_i; the margin (overround) is B - 1."""
    return float(sum(1.0 / o for o in odds))


def margin(odds: Sequence[float]) -> float:
    return booksum(odds) - 1.0


# --------------------------------------------------------------------------- de-vig
def devig_multiplicative(odds: Sequence[float]) -> np.ndarray:
    """p_i = (1/o_i) / sum_j (1/o_j)."""
    inv = 1.0 / np.asarray(odds, float)
    return inv / inv.sum()


def devig_power(odds: Sequence[float]) -> np.ndarray:
    """p_i = (1/o_i)^k with k such that the p_i sum to 1."""
    inv = 1.0 / np.asarray(odds, float)
    if abs(inv.sum() - 1) < 1e-12:
        return inv
    k = brentq(lambda k: (inv ** k).sum() - 1.0, 0.2, 5.0, xtol=1e-12)
    return inv ** k


def _shin_probs(inv: np.ndarray, z: float) -> np.ndarray:
    b = inv.sum()
    return (np.sqrt(z * z + 4 * (1 - z) * inv * inv / b) - z) / (2 * (1 - z))


def shin_z(odds: Sequence[float]) -> float:
    """Shin's insider-trading share z (0 when the book has no margin)."""
    inv = 1.0 / np.asarray(odds, float)
    if inv.sum() <= 1 + 1e-12:
        return 0.0
    return float(brentq(lambda z: _shin_probs(inv, z).sum() - 1.0, 0.0, 0.4, xtol=1e-12))


def devig_shin(odds: Sequence[float]) -> np.ndarray:
    """Shin (1993) fair probabilities (see module docstring)."""
    inv = 1.0 / np.asarray(odds, float)
    if inv.sum() <= 1 + 1e-12:  # no margin (or an arbitrage): fall back to proportional
        return inv / inv.sum()
    p = _shin_probs(inv, shin_z(odds))
    return p / p.sum()


DEVIG = {"multiplicative": devig_multiplicative, "power": devig_power, "shin": devig_shin}


def devig(odds: Sequence[float], method: str = "shin") -> np.ndarray:
    return DEVIG[method](odds)


# --------------------------------------------------------------------------- value & staking
def ev(p: float, o: float) -> float:
    """Expected profit per unit stake: p*o - 1."""
    return p * o - 1.0


def kelly(p: float, o: float, fraction: float = 0.25) -> float:
    """Fractional Kelly stake as a share of bankroll: fraction * (b*p - q) / b, clipped at 0."""
    b = o - 1.0
    if b <= 0:
        return 0.0
    return max(0.0, fraction * (b * p - (1.0 - p)) / b)


def kelly_settlements(settle: dict[str, float], o: float, fraction: float = 0.25) -> float:
    """Fractional Kelly for bets with partial settlements (Asian lines).

    Returns per unit stake: win b = o - 1, half win b/2, push 0, half loss -1/2, loss -1.
    The full-Kelly stake maximises expected log growth  G(f) = sum_k p_k * ln(1 + f * r_k),
    found numerically on [0, 1); the result is scaled by `fraction` (0 when G'(0) <= 0, i.e. no edge).
    """
    b = o - 1.0
    r = {"win": b, "half_win": b / 2, "push": 0.0, "half_lose": -0.5, "lose": -1.0}
    if sum(settle[k] * r[k] for k in r) <= 0:
        return 0.0
    from scipy.optimize import minimize_scalar

    def neg_growth(f: float) -> float:
        return -sum(settle[k] * math.log(max(1e-12, 1 + f * r[k])) for k in r if settle.get(k, 0) > 0)

    res = minimize_scalar(neg_growth, bounds=(0.0, 0.999), method="bounded", options={"xatol": 1e-6})
    return max(0.0, fraction * float(res.x))


def fair_odds(p: float) -> float:
    return math.inf if p <= 0 else 1.0 / p
