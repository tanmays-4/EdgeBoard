"""Basketball model: team ratings (net rating + scoring/pace) -> margin ~ Normal(mu, sigma).

Ratings
-------
Each team has an offensive rating o_i and a defensive rating d_i (points above / below
league average); there is a league scoring level m and a home advantage h. For a game,

    home points = m + h/2 + o_home - d_away
    away points = m - h/2 + o_away - d_home

fitted by weighted ridge least squares (weights w = exp(-xi * days_ago), ridge lambda on
o and d, which also identifies the model). From these:

    net rating_i = o_i + d_i                     (expected margin vs an average team)
    scoring_i    = o_i - d_i                     (tendency to play high-scoring, i.e. pace)
    mu_margin    = h + (o_h - d_a) - (o_a - d_h)
    mu_total     = 2m + (o_h - d_a) + (o_a - d_h)

Markets
-------
margin ~ Normal(mu_margin, sigma_m), total ~ Normal(mu_total, sigma_t), with sigma_m
(about 12.5 in the NBA) and sigma_t the weighted residual standard deviations. Scores are
integers, so the normal is discretised to integer values (each value v gets the mass of
[v - 0.5, v + 0.5)), which makes whole-number lines push properly:

    moneyline  P(home) = P(margin > 0) + P(margin = 0)/2   (a tie goes to overtime ~ coin flip)
    spread     settlement of v + L on the discretised margin (app.models.markets.asian)
    totals     settlement of total - L likewise

Uncertainty: the ridge fit is repeated on bootstrap resamples of the games; the standard
deviation of each probability across them is sigma for the bet score.

In-play: with a fraction f of regulation left and current margin c,
    margin_final ~ Normal(c + mu_margin * f, sigma_m^2 * f), total likewise.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import numpy as np
from scipy.stats import norm
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.data.schema import BasketballGame
from app.models.markets import asian

SIGMA_MARGIN_PRIOR = 12.5
GRID = np.arange(-80, 81)          # integer margins
TOTAL_GRID = np.arange(120, 321)   # integer totals


@dataclass
class BBParams:
    teams: list[str]
    o: np.ndarray
    d: np.ndarray
    m: float
    h: float
    sigma_m: float
    sigma_t: float

    @property
    def index(self) -> dict[str, int]:
        return {t: i for i, t in enumerate(self.teams)}

    def team(self, name: str) -> tuple[float, float, bool]:
        """(o, d, known). Unknown teams get the average of the three weakest net ratings."""
        i = self.index.get(name)
        if i is not None:
            return float(self.o[i]), float(self.d[i]), True
        net = self.o + self.d
        weak = np.argsort(net)[: min(3, len(net))]
        return float(self.o[weak].mean()), float(self.d[weak].mean()), False

    def expect(self, home: str, away: str) -> tuple[float, float]:
        """(mu_margin, mu_total) for home vs away."""
        oh, dh, _ = self.team(home)
        oa, da, _ = self.team(away)
        hs, as_ = (oh - da), (oa - dh)
        return self.h + hs - as_, 2 * self.m + hs + as_

    def to_json(self) -> dict:
        return {"teams": self.teams, "o": self.o.round(4).tolist(), "d": self.d.round(4).tolist(),
                "m": round(self.m, 4), "h": round(self.h, 4), "sigma_m": round(self.sigma_m, 4),
                "sigma_t": round(self.sigma_t, 4)}

    @classmethod
    def from_json(cls, j: dict) -> BBParams:
        return cls(list(j["teams"]), np.asarray(j["o"], float), np.asarray(j["d"], float), float(j["m"]),
                   float(j["h"]), float(j["sigma_m"]), float(j["sigma_t"]))


def fit(games: list, ref: date, *, xi: float = 0.004, ridge: float = 3.0,
        teams: list[str] | None = None, weights: np.ndarray | None = None) -> BBParams:
    """Weighted ridge least squares for (m, h, o, d) from games with home/away/home_pts/away_pts/date."""
    teams = teams or sorted({g.home for g in games} | {g.away for g in games})
    idx = {t: i for i, t in enumerate(teams)}
    n, G = len(teams), len(games)
    X = np.zeros((2 * G, 2 + 2 * n))
    y = np.zeros(2 * G)
    w = np.exp(-xi * np.array([max(0, (ref - g.date).days) for g in games], float)) if weights is None else weights
    for k, g in enumerate(games):
        hi, ai = idx[g.home], idx[g.away]
        X[2 * k, 0], X[2 * k, 1], X[2 * k, 2 + hi], X[2 * k, 2 + n + ai] = 1, 0.5, 1, -1
        X[2 * k + 1, 0], X[2 * k + 1, 1], X[2 * k + 1, 2 + ai], X[2 * k + 1, 2 + n + hi] = 1, -0.5, 1, -1
        y[2 * k], y[2 * k + 1] = g.home_pts, g.away_pts
    sw = np.sqrt(np.repeat(w, 2))
    A = X * sw[:, None]
    b = y * sw
    reg = np.sqrt(ridge) * np.eye(2 + 2 * n)[2:]          # penalise o and d only
    sol, *_ = np.linalg.lstsq(np.vstack([A, reg]), np.concatenate([b, np.zeros(2 * n)]), rcond=None)
    m, h, o, d = sol[0], sol[1], sol[2:2 + n], sol[2 + n:]
    pred = X @ sol
    hm = pred[0::2] - pred[1::2]
    am = y[0::2] - y[1::2]
    ht = pred[0::2] + pred[1::2]
    at = y[0::2] + y[1::2]
    sm = math.sqrt(np.average((am - hm) ** 2, weights=w)) if G > 30 else SIGMA_MARGIN_PRIOR
    st = math.sqrt(np.average((at - ht) ** 2, weights=w)) if G > 30 else 18.0
    return BBParams(teams, o, d, float(m), float(h), sm, st)


def bootstrap(games: list, ref: date, base: BBParams, n: int, *, xi: float = 0.004, ridge: float = 3.0,
              seed: int = 11) -> list[tuple[np.ndarray, np.ndarray, float, float]]:
    """Refits on resampled games (same team list): [(o, d, m, h), ...]."""
    rng = np.random.default_rng(seed)
    G = len(games)
    out = []
    for _ in range(n):
        sample = [games[i] for i in rng.integers(0, G, G)]
        p = fit(sample, ref, xi=xi, ridge=ridge, teams=base.teams)
        out.append((p.o, p.d, p.m, p.h))
    return out


def discrete(mu: float, sigma: float, grid: np.ndarray) -> np.ndarray:
    """Mass of Normal(mu, sigma) on each integer of `grid` (interval [v - 0.5, v + 0.5)), renormalised."""
    cdf = norm.cdf((np.append(grid, grid[-1] + 1) - 0.5 - mu) / sigma)
    p = np.diff(cdf)
    return p / p.sum()


def win_prob(mu: float, sigma: float) -> float:
    """P(home wins) with a tie after regulation treated as a coin flip in overtime."""
    p = discrete(mu, sigma, GRID)
    return float(p[GRID > 0].sum() + 0.5 * p[GRID == 0].sum())


def spread_settle(mu: float, sigma: float, side: str, line: float) -> dict[str, float]:
    """Settlement probabilities for a spread bet on `side` at handicap `line`."""
    p = discrete(mu, sigma, GRID)
    vals = GRID if side == "home" else -GRID
    return asian(vals, p, line)


def total_settle(mu_t: float, sigma_t: float, selection: str, line: float) -> dict[str, float]:
    """Settlement probabilities for over/under `line` points."""
    grid = np.arange(int(mu_t - 6 * sigma_t), int(mu_t + 6 * sigma_t) + 1)
    p = discrete(mu_t, sigma_t, grid)
    if selection == "over":
        return asian(grid, p, -line)
    return asian(-grid, p, line)


def markets(mu: float, mu_t: float, sm: float, st: float) -> dict[str, Any]:
    """Moneyline, main spreads and totals around the expected values (for display)."""
    base_line = round(-mu * 2) / 2
    spreads = {}
    for k in range(-4, 5):
        L = base_line + k
        spreads[f"{L:+g}"] = {"home": spread_settle(mu, sm, "home", L), "away": spread_settle(mu, sm, "away", -L)}
    base_t = round(mu_t * 2) / 2
    totals = {}
    for k in range(-4, 5):
        L = base_t + 2 * k
        o = total_settle(mu_t, st, "over", L)
        totals[f"{L:g}"] = {"over": o["win"] + o["half_win"], "under": o["lose"] + o["half_lose"], "push": o["push"]}
    ph = win_prob(mu, sm)
    return {"ml": {"home": ph, "away": 1 - ph}, "spread": spreads, "totals": totals,
            "expected": {"margin": mu, "total": mu_t, "home_pts": (mu_t + mu) / 2, "away_pts": (mu_t - mu) / 2}}


def live(mu: float, mu_t: float, sm: float, st: float, minutes_played: float, home_pts: int, away_pts: int,
         regulation: float = 48.0) -> dict[str, Any]:
    """In-play: remaining expectation and variance scale with the fraction of regulation left."""
    f = max(0.0, (regulation - minutes_played) / regulation)
    cur = home_pts - away_pts
    if f <= 0:
        ph = 1.0 if cur > 0 else 0.0 if cur < 0 else 0.5
    else:
        ph = win_prob(cur + mu * f, sm * math.sqrt(f))
    return {"minutes_played": minutes_played, "fraction_left": round(f, 4), "ml": {"home": ph, "away": 1 - ph},
            "expected_final": {"margin": cur + mu * f, "total": home_pts + away_pts + mu_t * f}}


def minutes_from_clock(status_short: str, clock: str | None) -> float | None:
    """Minutes of regulation played from a clock like 'Q3 7:12' (time left) or 'HT'."""
    s = (status_short or "").upper()
    if s == "HT":
        return 24.0
    if s in ("FT", "AOT"):
        return 48.0
    q = {"Q1": 1, "Q2": 2, "Q3": 3, "Q4": 4}.get(s)
    if q is None:
        return 48.0 if s == "OT" else None
    left = 6.0
    if clock:
        part = clock.split()[-1].rstrip("'")
        if ":" in part:
            mm, ss = part.split(":")
            left = int(mm) + int(ss) / 60
        elif part.replace(".", "").isdigit():
            left = float(part)
    return (q - 1) * 12 + (12 - min(12.0, left))


# --------------------------------------------------------------------------- history
async def upsert_games(s: AsyncSession, rows: list[dict]) -> int:
    new = 0
    for r in rows:
        exists = await s.scalar(select(BasketballGame.id).where(
            BasketballGame.league == r["league"], BasketballGame.date == r["date"],
            BasketballGame.home == r["home"], BasketballGame.away == r["away"]))
        if exists is None:
            s.add(BasketballGame(**r))
            new += 1
    await s.commit()
    return new


def demo_strength(team: str) -> float:
    return random.Random(f"bb-strength|{team}").gauss(0, 1)


def demo_expect(home: str, away: str) -> tuple[float, float]:
    """True (mu_margin, mu_total) of the demo league: o = 3s, d = 2s, m = 111, h = 2.5."""
    sh, sa = demo_strength(home), demo_strength(away)
    hs, as_ = 3 * sh - 2 * sa, 3 * sa - 2 * sh
    return 2.5 + hs - as_, 222 + hs + as_


def simulate_demo(today: date, seasons: int = 3) -> list[dict]:
    """Synthetic demo-league seasons (each pair meets 4 times) with Normal scores and closing odds."""
    from app.data.providers.demo import BASKETBALL_TEAMS

    rows = []
    for k in range(seasons, -1, -1):
        start = date(today.year - k if today.month >= 10 else today.year - k - 1, 10, 20)
        rng = random.Random(f"bb-history|{start.year}")
        fixtures = [(h, a) for _ in range(2) for h in BASKETBALL_TEAMS for a in BASKETBALL_TEAMS if h != a]
        rng.shuffle(fixtures)
        for n, (h, a) in enumerate(fixtures):
            d = start + timedelta(days=n // 5)
            if d >= today:
                continue
            mu, mt = demo_expect(h, a)
            margin = rng.gauss(mu, 12.5)
            total = rng.gauss(mt, 18)
            hp, ap = round((total + margin) / 2), round((total - margin) / 2)
            if hp == ap:
                hp += 1
            p = win_prob(mu, 12.5)
            noise = math.exp(rng.gauss(0, 0.06))
            ph = min(0.97, max(0.03, p * noise))
            rows.append(dict(league="DEMO-BB", season=f"{start.year}-{start.year + 1}", date=d, home=h, away=a,
                             home_pts=hp, away_pts=ap,
                             odds={"close_ml": [round(1 / (ph * 1.025), 2), round(1 / ((1 - ph) * 1.025), 2)]}))
    return rows


async def ensure_demo_history(s: AsyncSession, today: date) -> int:
    n = await s.scalar(select(func.count()).select_from(BasketballGame).where(BasketballGame.league == "DEMO-BB"))
    return 0 if n else await upsert_games(s, simulate_demo(today))
