"""Synthetic history for the fictional demo league, so the models run without any API key.

Each demo team gets a fixed hidden strength s ~ N(0, 1). Five past seasons (and the
current one up to yesterday) of a double round robin are simulated with Dixon-Coles-style rates
    lambda = exp(0.12 + 0.22*s_home - 0.18*s_away + 0.25),  mu = exp(0.12 + 0.22*s_away - 0.18*s_home)
plus shots consistent with the goals and bookmaker-style closing odds (true
probabilities + noise, 5% margin), so the backtest's market benchmark works too.
Clearly labelled demo data; never mixed with real leagues.
"""

from __future__ import annotations

import math
import random
from datetime import date, timedelta

import numpy as np
from scipy.stats import poisson
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.data.providers.demo import FOOTBALL_TEAMS
from app.data.schema import HistMatch
from app.models.history import season_code, upsert_history

LEAGUE = "DEMO"


def strength(team: str) -> float:
    return random.Random(f"strength|{team}").gauss(0, 1)


def _odds(p: list[float], rng: random.Random, margin: float = 0.05) -> list[float]:
    """Noisy bookmaker prices: perturb log-odds, renormalise, apply a proportional margin."""
    noisy = [max(1e-3, x * math.exp(rng.gauss(0, 0.08))) for x in p]
    tot = sum(noisy)
    return [round(1 / ((x / tot) * (1 + margin)), 2) for x in noisy]


def simulate(today: date, seasons: int = 5) -> list[dict]:
    """`seasons` complete past seasons plus the current one up to yesterday."""
    rows = []
    teams = FOOTBALL_TEAMS
    for k in range(seasons, -1, -1):
        start = date(today.year - k if today.month >= 8 else today.year - k - 1, 8, 10)
        season = season_code(start.year)
        rng = random.Random(f"demo-history|{season}")
        fixtures = [(h, a) for h in teams for a in teams if h != a]
        rng.shuffle(fixtures)
        per_round = len(teams) // 2
        for n, (h, a) in enumerate(fixtures):
            d = start + timedelta(days=7 * (n // per_round) + rng.randint(0, 2))
            if d >= today:
                continue
            sh, sa = strength(h), strength(a)
            lam = math.exp(0.12 + 0.22 * sh - 0.18 * sa + 0.25)
            mu = math.exp(0.12 + 0.22 * sa - 0.18 * sh)
            hg, ag = int(np.random.default_rng(rng.randint(0, 2**31)).poisson(lam)), \
                int(np.random.default_rng(rng.randint(0, 2**31)).poisson(mu))
            hst = hg + rng.randint(1, 5)
            ast = ag + rng.randint(1, 5)
            g = np.arange(11)
            m = np.outer(poisson.pmf(g, lam), poisson.pmf(g, mu))
            p = [float(np.tril(m, -1).sum()), float(np.trace(m)), float(np.triu(m, 1).sum())]
            i, j = np.indices(m.shape)
            over = float(m[i + j > 2.5].sum())
            close = {"pinnacle": _odds(p, rng, 0.025), "avg": _odds(p, rng, 0.05),
                     "ou25_pinnacle": _odds([over, 1 - over], rng, 0.025)}
            rows.append(dict(league=LEAGUE, season=season, date=d, kickoff=None, home=h, away=a, hg=hg, ag=ag,
                             hs=hst + rng.randint(3, 10), as_=ast + rng.randint(3, 10), hst=hst, ast=ast,
                             odds={"open": close, "close": close}))
    return rows


async def ensure_demo_history(s: AsyncSession, today: date) -> int:
    """Create the synthetic history once (idempotent)."""
    n = await s.scalar(select(func.count()).select_from(HistMatch).where(HistMatch.league == LEAGUE))
    if n:
        return 0
    return await upsert_history(s, simulate(today))
