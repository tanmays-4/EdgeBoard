"""Cricket win probability by ball-by-ball Monte Carlo (10,000 simulations by default).

Ball model
----------
Each legal delivery ends in one of seven outcomes: 0, 1, 2, 3, 4, 6 runs or a wicket (W).
Base probabilities p[innings, phase, wicket bucket, outcome] come from Cricsheet ball-by-ball
counts (smoothed toward built-in T20 priors), where
    phase           powerplay (overs 1-6), middle (7-15), death (16-20)       [T20]
                    powerplay (1-10), middle (11-40), death (41-50)            [ODI]
    wicket bucket   0-2, 3-5, 6-9 wickets down (batters get more careful)
Extras (wides / no-balls) add one run with probability p_extra per legal ball.

Conditioning
------------
For the batting side B against bowling side F at venue V, the probabilities are tilted:
    run multiplier     r = bat_r(B) * bowl_r(F) * venue(V)
    wicket multiplier  k = bat_w(B) * bowl_w(F)
    p4, p6 *= r ;  p1, p2, p3 *= sqrt(r) ;  pW *= k ;  the dot-ball share absorbs the change.
In a chase, pressure changes behaviour: with a required rate RRR against the par rate for
the balls left, a = clip((RRR - par) / par, 0, 0.6) and r *= (1 + 0.15a), k *= (1 + 0.4a). Only falling
behind changes behaviour (a >= 0): a symmetric "play safe when ahead" term made every chase
track the target so closely that 4.4% of simulated matches tied, against 1.3% in the IPL
(16 of 1,234 Cricsheet results). These strengths give about 1.4% for mixed-strength matches.
The batting order follows the toss when known; otherwise half the simulations have each
team batting first. A tie counts half a win for each side (super over ~ coin flip).

Output: P(home wins), conditional win probabilities by batting order, and the
distribution of first-innings totals (mean, 10/50/90th percentiles, histogram).
Live: the same simulation starts from the current innings, score, wickets, balls and target.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

OUTCOMES = np.array([0, 1, 2, 3, 4, 6, -1])     # -1 = wicket
RUNS = np.array([0, 1, 2, 3, 4, 6, 0])
FORMATS = {"t20": {"balls": 120, "phases": (36, 90)}, "odi": {"balls": 300, "phases": (60, 240)}}

# Built-in T20 priors per phase (bucket 0-2 wickets): 0, 1, 2, 3, 4, 6, W. Each row sums to 1.
T20_PRIORS = np.array([
    [0.42, 0.32, 0.06, 0.004, 0.13, 0.04, 0.026],    # powerplay  (~7.3 rpo + extras)
    [0.34, 0.43, 0.07, 0.004, 0.095, 0.04, 0.021],   # middle     (~7.2 rpo)
    [0.30, 0.36, 0.08, 0.005, 0.12, 0.08, 0.055],    # death      (~9.0 rpo)
])
BUCKET_TILT = [(1.0, 1.0), (0.92, 1.05), (0.80, 1.10)]   # (boundary scale, wicket scale) by wickets down
P_EXTRA = 0.045


def default_tables(fmt: str = "t20") -> np.ndarray:
    """p[innings 2, phase 3, bucket 3, outcome 7] from the priors (ODI scales scoring down ~30%)."""
    base = T20_PRIORS.copy()
    if fmt == "odi":
        base[:, [4, 5]] *= 0.62
        base[:, [1, 2, 3]] *= 0.95
        base[:, 6] *= 0.75
        base[:, 0] = 0
        base[:, 0] = 1 - base.sum(axis=1)
    t = np.zeros((2, 3, 3, 7))
    for b, (bs, ws) in enumerate(BUCKET_TILT):
        for ph in range(3):
            row = base[ph].copy()
            row[[4, 5]] *= bs
            row[6] *= ws
            row[0] += 1 - row.sum()
            t[:, ph, b] = row
    return t


@dataclass
class CricketModel:
    fmt: str = "t20"
    tables: np.ndarray = field(default_factory=default_tables)
    p_extra: float = P_EXTRA
    teams: dict[str, dict[str, float]] = field(default_factory=dict)    # bat_r, bat_w, bowl_r, bowl_w, n
    venues: dict[str, float] = field(default_factory=dict)
    source: str = "default priors"
    matches: int = 0

    def team(self, name: str) -> dict[str, float]:
        return self.teams.get(name, {"bat_r": 1.0, "bat_w": 1.0, "bowl_r": 1.0, "bowl_w": 1.0, "n": 0})

    def to_json(self) -> dict:
        return {"fmt": self.fmt, "tables": self.tables.round(5).tolist(), "p_extra": self.p_extra,
                "teams": self.teams, "venues": self.venues, "source": self.source, "matches": self.matches}

    @classmethod
    def from_json(cls, j: dict) -> CricketModel:
        return cls(j["fmt"], np.asarray(j["tables"], float), j["p_extra"], j["teams"], j["venues"], j["source"],
                   j.get("matches", 0))


def _tilt(p: np.ndarray, r: np.ndarray, k: np.ndarray) -> np.ndarray:
    """Apply run multiplier r and wicket multiplier k (per simulation) to outcome probabilities."""
    q = np.broadcast_to(p, (len(r), 7)).copy()
    q[:, [4, 5]] *= r[:, None]
    q[:, [1, 2, 3]] *= np.sqrt(r)[:, None]
    q[:, 6] *= k
    q[:, 0] = np.clip(1 - q[:, 1:].sum(axis=1), 0.02, None)
    return q / q.sum(axis=1, keepdims=True)


def simulate_innings(model: CricketModel, rng: np.random.Generator, n: int, innings: int, r: np.ndarray,
                     k: np.ndarray, runs: np.ndarray | None = None, wkts: np.ndarray | None = None,
                     ball0: int = 0, target: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Simulate (the rest of) one innings for n simulations; returns runs, wickets, balls used."""
    fmt = FORMATS[model.fmt]
    total_balls, (pp_end, mid_end) = fmt["balls"], fmt["phases"]
    runs = np.zeros(n) if runs is None else runs.astype(float).copy()
    wkts = np.zeros(n, int) if wkts is None else wkts.astype(int).copy()
    balls = np.full(n, ball0)
    alive = wkts < 10
    if target is not None:
        alive &= runs < target
    for b in range(ball0, total_balls):
        if not alive.any():
            break
        idx = np.nonzero(alive)[0]
        phase = 0 if b < pp_end else 1 if b < mid_end else 2
        rr, kk = r[idx], k[idx]
        if target is not None:
            left = total_balls - b
            need = np.maximum(target[idx] - runs[idx], 0)
            par = model.tables[1, phase, 0] @ RUNS + model.p_extra
            a = np.clip((need / left - par) / par, 0.0, 0.6)
            rr, kk = rr * (1 + 0.15 * a), kk * (1 + 0.4 * a)
        bucket = np.minimum(wkts[idx] // 3, 2)
        for bk in range(3):
            sel = bucket == bk
            if not sel.any():
                continue
            ids = idx[sel]
            q = _tilt(model.tables[innings, phase, bk], rr[sel], kk[sel])
            u = rng.random(len(ids))[:, None]
            out = (u < np.cumsum(q, axis=1)).argmax(axis=1)
            runs[ids] += RUNS[out] + (rng.random(len(ids)) < model.p_extra)
            wkts[ids] += out == 6
        balls[idx] = b + 1
        alive = wkts < 10
        if target is not None:
            alive &= runs < target
    return runs, wkts, balls


def _mults(model: CricketModel, bat: str, bowl: str, venue: str | None, n: int, rng: np.random.Generator,
           noise: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    tb, tf = model.team(bat), model.team(bowl)
    v = model.venues.get(venue or "", 1.0)
    r = tb["bat_r"] * tf["bowl_r"] * v
    k = tb["bat_w"] * tf["bowl_w"]
    if noise:
        return r * np.exp(rng.normal(0, noise, n)), k * np.exp(rng.normal(0, noise, n))
    return np.full(n, r), np.full(n, k)


def simulate_match(model: CricketModel, home: str, away: str, *, venue: str | None = None,
                   first: str | None = None, n: int = 10_000, seed: int = 7, noise: float = 0.0,
                   state: dict | None = None) -> dict[str, Any]:
    """Monte Carlo of a limited-overs match. `first` = 'home' / 'away' if the batting order is known.

    `state` (live): {"innings": 1|2, "batting_first": "home"|"away", "runs", "wkts", "balls",
                     "first_innings_runs" (when innings == 2)}.
    """
    rng = np.random.default_rng(seed)
    total_balls = FORMATS[model.fmt]["balls"]
    if state:
        first = state["batting_first"]
    orders = np.array([first == "home"] * n) if first else rng.random(n) < 0.5   # True: home bats first
    names = {True: (home, away), False: (away, home)}
    r1 = np.empty(n)
    k1 = np.empty(n)
    r2 = np.empty(n)
    k2 = np.empty(n)
    for order in (True, False):
        sel = orders == order
        if not sel.any():
            continue
        bat1, bat2 = names[order]
        r1[sel], k1[sel] = _mults(model, bat1, bat2, venue, int(sel.sum()), rng, noise)
        r2[sel], k2[sel] = _mults(model, bat2, bat1, venue, int(sel.sum()), rng, noise)
    if state and state["innings"] == 2:
        first_runs = np.full(n, float(state["first_innings_runs"]))
        s_runs, s_w, s_b = state["runs"], state["wkts"], state["balls"]
        second, _, _ = simulate_innings(model, rng, n, 1, r2, k2, np.full(n, s_runs), np.full(n, s_w), s_b,
                                        target=first_runs + 1)
    else:
        if state:
            first_runs, _, _ = simulate_innings(model, rng, n, 0, r1, k1, np.full(n, state["runs"]),
                                                np.full(n, state["wkts"]), state["balls"])
        else:
            first_runs, _, _ = simulate_innings(model, rng, n, 0, r1, k1)
        second, _, _ = simulate_innings(model, rng, n, 1, r2, k2, target=first_runs + 1)
    first_wins = first_runs > second
    tie = first_runs == second
    home_wins = np.where(orders, first_wins, ~first_wins & ~tie) + 0.5 * tie
    out = {"p_home": float(home_wins.mean()), "sims": n, "tie_rate": float(tie.mean()),
           "mc_se": float(home_wins.std() / math.sqrt(n)), "balls": total_balls}
    for order, key in ((True, "home_batting_first"), (False, "away_batting_first")):
        sel = orders == order
        if sel.sum() >= 50:
            fr = first_runs[sel]
            hist, edges = np.histogram(fr, bins=12)
            out[key] = {"p_home": float(home_wins[sel].mean()), "mean": round(float(fr.mean()), 1),
                        "p10": float(np.percentile(fr, 10)), "p50": float(np.percentile(fr, 50)),
                        "p90": float(np.percentile(fr, 90)),
                        "hist": {"counts": hist.tolist(), "edges": edges.round(1).tolist()}}
    return out


def parse_score(text: str | None) -> tuple[int, int, int] | None:
    """'181/7 (19.3)' -> (runs 181, wickets 7, legal balls 117); '166 (20)' -> all out or full overs."""
    if not text:
        return None
    import re

    m = re.match(r"\s*(\d+)(?:/(\d+))?\s*(?:\((\d+)(?:\.(\d))?\))?", text)
    if not m:
        return None
    runs = int(m.group(1))
    wk = int(m.group(2)) if m.group(2) is not None else 10
    overs = int(m.group(3) or 0)
    balls = overs * 6 + int(m.group(4) or 0)
    return runs, wk, balls
