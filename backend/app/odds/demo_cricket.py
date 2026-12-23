"""Demo cricket moneyline prices from the demo simulator (fictional teams, clearly labelled demo).

The true probability is the demo model's simulated P(home) (4,000 runs, cached per fixture);
the five demo books add their margins and pricing noise exactly as for football.
"""

from __future__ import annotations

import random
from functools import lru_cache

from app.core.time import utcnow
from app.data.providers.base import OddsQuote
from app.models.cricket import simulate_match


@lru_cache(maxsize=256)
def _true_p(home: str, away: str) -> float:
    from app.models.cricket_service import demo_model

    return simulate_match(demo_model(), home, away, n=4000, seed=3)["p_home"]


def demo_cricket_quotes(match_key: str, home: str, away: str, hours_to_kick: float) -> list[OddsQuote]:
    from app.odds.demo_odds import BOOKS, _price

    p = _true_p(home, away)
    now = utcnow()
    bucket = int(now.timestamp() // 7200)
    shrink = min(1.0, max(0.35, hours_to_kick / 48))
    quotes = []
    for book, (margin, noise) in BOOKS.items():
        rng = random.Random(f"demo-cr-odds|{match_key}|{book}|{bucket}")
        for sel, price in zip(("home", "away"), _price([p, 1 - p], margin, noise * shrink, rng), strict=True):
            quotes.append(OddsQuote(provider="demo", bookmaker=book, market="ml", selection=sel, price=price, taken_at=now))
    return quotes
