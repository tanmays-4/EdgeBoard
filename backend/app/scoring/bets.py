"""Bet scoring (0-100) for one market outcome at the best available price o.

    EV      = p * o - 1                       expected profit per unit staked
    EV_low  = (p - sigma) * o - 1             the edge if p is one standard deviation too high
    HARD GATE: EV_low <= 0  ->  not eligible, whatever else is true.

    Score = 45 * min(EV_low / 0.10, 1)        conservative edge, capped at a 10% edge
          + 25 * calibration_reliability(p)   how well-calibrated backtested forecasts near p were
          + 15 * data_quality                 lineups, news freshness, history depth, xG source (0-1)
          + 15 * market_quality               book coverage, agreement, sharp book present (0-1)

Asian handicaps have five settlements (win / half win / push / half loss / loss), so
EV uses the expected return  E = win*(o-1) + half_win*(o-1)/2 - half_lose/2 - lose,  and
EV_low moves one sigma of probability from each winning settlement to its losing twin.

Stake suggestion: quarter Kelly  f = 0.25 * (b*p - q) / b  with b = o - 1, q = 1 - p;
also reported on p - sigma (the paper wallet in step 5 stakes on the conservative p).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.models.markets import expected_return
from app.scoring.odds import kelly, kelly_settlements

EDGE_CAP = 0.10


@dataclass
class Inputs:
    market: str
    selection: str
    line: float | None
    label: str
    p_model: float
    sigma: float
    odds: float
    bookmaker: str
    p_market: float | None = None
    market_weight: float = 1.0          # w in p = w*model + (1-w)*market
    settle: dict[str, float] | None = None   # Asian handicap settlement probabilities (model)
    settle_sigma: dict[str, float] = field(default_factory=dict)


def final_probability(i: Inputs) -> float:
    """p = w * p_model + (1 - w) * p_market (model alone when no market price)."""
    if i.p_market is None:
        return i.p_model
    return i.market_weight * i.p_model + (1 - i.market_weight) * i.p_market


def _shift(settle: dict[str, float], sig: dict[str, float]) -> dict[str, float]:
    """Pessimistic settlement: move sigma of win -> lose and of half_win -> half_lose."""
    s = dict(settle)
    dw = min(s["win"], sig.get("win", 0.0))
    dh = min(s["half_win"], sig.get("half_win", 0.0))
    s["win"] -= dw
    s["lose"] += dw
    s["half_win"] -= dh
    s["half_lose"] += dh
    return s


def value(i: Inputs) -> dict:
    """p, sigma, EV, EV_low and Kelly stakes for one outcome."""
    if i.settle is not None:
        w = i.market_weight if i.p_market is not None else 1.0
        settle = i.settle
        ev = expected_return(settle, i.odds)
        ev_low = expected_return(_shift(settle, {k: v * w for k, v in i.settle_sigma.items()}), i.odds)
        # p shown = probability of a profit; Kelly maximises log growth over all five settlements.
        low = _shift(settle, {k: v * w for k, v in i.settle_sigma.items()})
        p = settle["win"] + settle["half_win"]
        sigma = i.settle_sigma.get("win", 0.0) * w
        return {"p": p, "sigma": sigma, "ev": ev, "ev_low": ev_low,
                "kelly": kelly_settlements(settle, i.odds), "kelly_low": kelly_settlements(low, i.odds)}
    p = final_probability(i)
    # Market blending shrinks model uncertainty by the model weight.
    sigma = i.sigma * (i.market_weight if i.p_market is not None else 1.0)
    return {"p": p, "sigma": sigma, "ev": p * i.odds - 1, "ev_low": (p - sigma) * i.odds - 1,
            "kelly": kelly(p, i.odds), "kelly_low": kelly(max(0.0, p - sigma), i.odds)}


def score(ev_low: float, reliability: float, data_quality: float, market_quality: float) -> dict:
    """The 0-100 bet score and its parts (edge part is 0 when EV_low <= 0)."""
    edge = 45 * min(max(ev_low, 0.0) / EDGE_CAP, 1.0)
    parts = {"edge": edge, "calibration": 25 * reliability, "data": 15 * data_quality,
             "market": 15 * market_quality}
    return {"score": round(sum(parts.values()), 2), "parts": {k: round(v, 2) for k, v in parts.items()},
            "eligible": ev_low > 0}


def data_quality(*, lineups: bool | None, news_fresh: bool | None, teams_known: bool,
                 trained_matches: int, xg_share: float, proxy: bool) -> dict:
    """Mean of four 0-1 signals; None means 'not knowable yet' and scores 0.5.

    lineups      1 confirmed, 0 missing within 2 h of kick-off, 0.5 earlier (not expected yet)
    news         1 if either team has articles in the last 48 h, 0.5 unknown, 0.3 none
    history      1 both teams known with >= 500 training matches, scaled down otherwise; 0.3 if a team is new
    xG source    1 Understat xG, 0.7 shot-based proxy, 0.4 goals only
    """
    parts = {
        "lineups": 0.5 if lineups is None else (1.0 if lineups else 0.0),
        "news": 0.5 if news_fresh is None else (1.0 if news_fresh else 0.3),
        "history": (min(1.0, trained_matches / 500) if teams_known else 0.3),
        "xg": 1.0 if xg_share >= 0.5 else 0.7 if proxy else 0.4,
    }
    return {"value": sum(parts.values()) / len(parts), "parts": parts}


def market_quality(*, n_books: int, spread: float | None, sharp: bool) -> dict:
    """0.4 * coverage (books / 8, capped) + 0.4 * agreement (1 - spread / 3 points) + 0.2 * sharp book present."""
    coverage = min(1.0, n_books / 8)
    agreement = 0.5 if spread is None else max(0.0, 1 - spread / 0.03)
    parts = {"coverage": coverage, "agreement": agreement, "sharp": 1.0 if sharp else 0.0}
    return {"value": 0.4 * coverage + 0.4 * agreement + 0.2 * parts["sharp"], "parts": parts}
