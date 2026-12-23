"""Pre-match feature engineering for the LightGBM 1X2 model.

Every feature for a match is computed from matches strictly *before* it (the rows are
processed in date order and team state is updated only after the match's features are
taken), so there is no leakage:

  elo_diff, elo_home, elo_away      ratings before kick-off (home advantage in elo_diff), /400
  {h,a}_xgf6, {h,a}_xga6            mean xG for / against over each team's last 6 matches
                                    (Understat xG, else the shot-based proxy, else goals)
  {h,a}_gf6, {h,a}_ga6              same for goals
  h_home_pts5, a_away_pts5          points per game in the home side's last 5 *home* games
                                    and the away side's last 5 *away* games (venue form)
  {h,a}_rest                        days since each team's previous match (capped at 14)
  move_home, move_away              change in de-vigged market probability from opening to
                                    the latest price before kick-off (odds movement)

Injuries are not a feature: the historical data has no injury records, so the model
could not learn from them. Confirmed absences enter through the Dixon-Coles strength
adjustment instead. Missing values are NaN (LightGBM handles them natively).
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass, field

import numpy as np

from app.models.elo import EloModel

FEATURES = [
    "elo_diff", "elo_home", "elo_away",
    "h_xgf6", "h_xga6", "a_xgf6", "a_xga6",
    "h_gf6", "h_ga6", "a_gf6", "a_ga6",
    "h_home_pts5", "a_away_pts5", "h_rest", "a_rest",
    "move_home", "move_away",
]


def _xg(r, side: str, proxy) -> float:
    v = r.home_xg if side == "h" else r.away_xg
    if v is not None:
        return float(v)
    on, tot = (r.hst, r.hs) if side == "h" else (r.ast, r.as_)
    if proxy and on is not None and tot is not None:
        return proxy[0] * on + proxy[1] * max(0, tot - on)
    return float(r.hg if side == "h" else r.ag)


def _devig3(odds) -> np.ndarray | None:
    if not odds:
        return None
    inv = 1 / np.asarray(odds, float)
    return inv / inv.sum()


def odds_movement(odds: dict | None) -> tuple[float, float]:
    """(home, away) change in de-vigged probability from opening to closing (Pinnacle, else average)."""
    if not odds:
        return math.nan, math.nan
    o, c = odds.get("open") or {}, odds.get("close") or {}
    po = _devig3(o.get("pinnacle") or o.get("avg"))
    pc = _devig3(c.get("pinnacle") or c.get("avg"))
    if po is None or pc is None:
        return math.nan, math.nan
    return float(pc[0] - po[0]), float(pc[2] - po[2])


@dataclass
class TeamState:
    recent: deque = field(default_factory=lambda: deque(maxlen=6))      # (xgf, xga, gf, ga)
    home_pts: deque = field(default_factory=lambda: deque(maxlen=5))
    away_pts: deque = field(default_factory=lambda: deque(maxlen=5))
    last_date: object = None


class FeatureBuilder:
    """Streams matches in date order; `features(row)` before `update(row)` for each match."""

    def __init__(self, elo: EloModel, proxy=None) -> None:
        self.elo = elo
        self.proxy = proxy
        self.teams: dict[str, TeamState] = defaultdict(TeamState)

    def features(self, r, movement: tuple[float, float] | None = None) -> np.ndarray:
        h, a = self.teams[r.home], self.teams[r.away]

        def mean(dq, i):
            return float(np.mean([x[i] for x in dq])) if dq else math.nan

        def rest(t):
            return math.nan if t.last_date is None else float(min(14, (r.date - t.last_date).days))

        mv = movement if movement is not None else odds_movement(getattr(r, "odds", None))
        return np.array([
            self.elo.diff(r.home, r.away) / 400.0,
            (self.elo.rating(r.home) - 1500) / 400.0, (self.elo.rating(r.away) - 1500) / 400.0,
            mean(h.recent, 0), mean(h.recent, 1), mean(a.recent, 0), mean(a.recent, 1),
            mean(h.recent, 2), mean(h.recent, 3), mean(a.recent, 2), mean(a.recent, 3),
            float(np.mean(h.home_pts)) if h.home_pts else math.nan,
            float(np.mean(a.away_pts)) if a.away_pts else math.nan,
            rest(h), rest(a), mv[0], mv[1],
        ])

    def update(self, r) -> None:
        """Record the result in both teams' state (call after taking the features)."""
        hx, ax = _xg(r, "h", self.proxy), _xg(r, "a", self.proxy)
        h, a = self.teams[r.home], self.teams[r.away]
        h.recent.append((hx, ax, r.hg, r.ag))
        a.recent.append((ax, hx, r.ag, r.hg))
        hp = 3 if r.hg > r.ag else 1 if r.hg == r.ag else 0
        ap = 3 if r.ag > r.hg else 1 if r.hg == r.ag else 0
        h.home_pts.append(hp)
        a.away_pts.append(ap)
        h.last_date = a.last_date = r.date
