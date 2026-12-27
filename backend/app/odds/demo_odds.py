"""Demo odds for the fictional demo fixtures (no key needed). Clearly labelled demo data.

"True" probabilities come from the demo league's hidden team strengths (the same ones
that generated its synthetic history): lambda = exp(0.12 + 0.22*s_h - 0.18*s_a + 0.25),
mu = exp(0.12 + 0.22*s_a - 0.18*s_h), scored through an independent-Poisson matrix.

Five fictional books quote 1X2, totals, Asian handicap and BTTS:
  demo-sharp           2.5% margin, small pricing noise (the sharp benchmark)
  demo-book-a .. d     5-7% margin, larger noise (occasionally mispriced, so value exists)
Noise is redrawn every 2 hours and shrinks as kick-off approaches, so the odds history
shows realistic line movement that converges toward the true price. Deterministic per
(match, book, time bucket), so polling twice in a bucket changes nothing.
"""

from __future__ import annotations

import math
import random
from datetime import timedelta

import numpy as np
from scipy.stats import poisson

from app.core.time import utcnow
from app.data.providers.base import EventOdds, OddsProvider, OddsQuote, Sport
from app.data.providers.demo import DemoProvider
from app.models.demo_history import strength
from app.models.markets import _distribution, asian

BOOKS = {"demo-sharp": (0.025, 0.03), "demo-book-a": (0.05, 0.07), "demo-book-b": (0.06, 0.08),
         "demo-book-c": (0.065, 0.09), "demo-book-d": (0.07, 0.10)}
AH_LINES = (-1.0, -0.75, -0.5, -0.25, 0.0, 0.25, 0.5)
TOTAL_LINES = (1.5, 2.5, 3.5)


def true_matrix(home: str, away: str) -> np.ndarray:
    sh, sa = strength(home), strength(away)
    lam = math.exp(0.12 + 0.22 * sh - 0.18 * sa + 0.25)
    mu = math.exp(0.12 + 0.22 * sa - 0.18 * sh)
    g = np.arange(11)
    m = np.outer(poisson.pmf(g, lam), poisson.pmf(g, mu))
    return m / m.sum()


def _price(probs: list[float], margin: float, noise: float, rng: random.Random) -> list[float]:
    """Perturb log-odds by N(0, noise), renormalise, apply a proportional margin."""
    noisy = [max(1e-4, p * math.exp(rng.gauss(0, noise))) for p in probs]
    tot = sum(noisy)
    return [round(max(1.01, 1 / ((x / tot) * (1 + margin))), 2) for x in noisy]


def _shrink(hours_to_kick: float, now) -> float:
    """Noise scale: books sharpen towards kick-off, noise x clip(h / 48, 0.35, 1). h is measured
    from the start of the current 2-hour price bucket, so prices are constant within a bucket."""
    h = hours_to_kick + (now.timestamp() % 7200) / 3600
    return min(1.0, max(0.35, h / 48))


def demo_quotes(match_key: str, home: str, away: str, hours_to_kick: float) -> list[OddsQuote]:
    m = true_matrix(home, away)
    now = utcnow()
    bucket = int(now.timestamp() // 7200)
    shrink = _shrink(hours_to_kick, now)
    i, j = np.indices(m.shape)
    p1x2 = [float(m[i > j].sum()), float(np.trace(m)), float(m[i < j].sum())]
    tv, tp = _distribution(m, "total")
    dv, dp = _distribution(m, "diff")
    quotes: list[OddsQuote] = []
    for book, (margin, noise) in BOOKS.items():
        rng = random.Random(f"demo-odds|{match_key}|{book}|{bucket}")
        nz = noise * shrink

        def add(market, sels, probs, line_for=None):
            for sel, price in zip(sels, _price(probs, margin, nz, rng), strict=True):
                quotes.append(OddsQuote(provider="demo", bookmaker=book, market=market, selection=sel, price=price,
                                        line=line_for(sel) if line_for else None, taken_at=now))

        add("1x2", ("home", "draw", "away"), p1x2)
        for line in TOTAL_LINES:
            over = float(tp[tv > line].sum())
            add("totals", ("over", "under"), [over, 1 - over], lambda _s, line=line: line)
        for line in AH_LINES:
            s = asian(dv, dp, line)
            # Two-way price on the effective win share (push/half outcomes split the stake).
            ph = s["win"] + 0.5 * s["half_win"] + 0.5 * s["push"]
            pa = s["lose"] + 0.5 * s["half_lose"] + 0.5 * s["push"]
            add("ah", ("home", "away"), [ph, pa], lambda sel, line=line: line if sel == "home" else -line)
        btts = float(m[1:, 1:].sum())
        add("btts", ("yes", "no"), [btts, 1 - btts])
    return quotes


def demo_basketball_quotes(match_key: str, home: str, away: str, hours_to_kick: float) -> list[OddsQuote]:
    """Moneyline, spreads and totals for a demo basketball game from the demo league's true model."""
    from app.models import basketball as bb

    mu, mt = bb.demo_expect(home, away)
    now = utcnow()
    bucket = int(now.timestamp() // 7200)
    shrink = _shrink(hours_to_kick, now)
    main = round(-mu * 2) / 2
    tot = round(mt * 2) / 2
    quotes: list[OddsQuote] = []
    for book, (margin, noise) in BOOKS.items():
        rng = random.Random(f"demo-bb-odds|{match_key}|{book}|{bucket}")
        nz = noise * shrink
        ph = bb.win_prob(mu, 12.5)
        for sel, price in zip(("home", "away"), _price([ph, 1 - ph], margin, nz, rng), strict=True):
            quotes.append(OddsQuote(provider="demo", bookmaker=book, market="ml", selection=sel, price=price, taken_at=now))
        for L in (main - 1, main, main + 1):
            s = bb.spread_settle(mu, 12.5, "home", L)
            p = s["win"] + 0.5 * s["push"]
            for sel, price in zip(("home", "away"), _price([p, 1 - p], margin, nz, rng), strict=True):
                quotes.append(OddsQuote(provider="demo", bookmaker=book, market="spread", selection=sel, price=price,
                                        line=L if sel == "home" else -L, taken_at=now))
        for L in (tot - 3, tot, tot + 3):
            o = bb.total_settle(mt, 18.0, "over", L)
            p = o["win"] + 0.5 * o["push"]
            for sel, price in zip(("over", "under"), _price([p, 1 - p], margin, nz, rng), strict=True):
                quotes.append(OddsQuote(provider="demo", bookmaker=book, market="totals", selection=sel, price=price,
                                        line=L, taken_at=now))
    return quotes


class DemoOddsProvider(OddsProvider):
    """Odds for demo fixtures (football, basketball, cricket) over the next 8 days."""

    name = "demo"
    is_demo = True

    def __init__(self, sport: Sport = "football") -> None:
        self.sport = sport

    async def board(self, sport: Sport, competition_ids: list[str], *, ttl_seconds: float) -> list[EventOdds]:
        pricer = {"football": demo_quotes, "basketball": demo_basketball_quotes,
                  "cricket": _cricket_pricer()}.get(sport)
        if pricer is None:
            return []
        now = utcnow()
        demo = DemoProvider(sport)
        out = []
        for d in range(-1, 8):
            day = now.date() + timedelta(days=d)
            for idx, slot in enumerate(demo._slots(day)):
                hours = (slot.kickoff - now).total_seconds() / 3600
                if hours <= 0:
                    continue  # demo books do not price matches in play
                key = f"demo-{sport}-{day.isoformat()}-{idx}"
                out.append(EventOdds(home=slot.home, away=slot.away, commence_utc=slot.kickoff,
                                     quotes=pricer(key, slot.home, slot.away, hours)))
        return out


def _cricket_pricer():
    """Demo cricket prices come from the cricket simulator (step 7); None until it is available."""
    try:
        from app.odds.demo_cricket import demo_cricket_quotes
    except ImportError:
        return None
    return demo_cricket_quotes
