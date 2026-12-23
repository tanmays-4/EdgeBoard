"""Polymarket (read-only) adapter: prediction-market prices as an extra probability signal.

Uses the public Gamma API (https://gamma-api.polymarket.com/events). Game events are
titled "Home vs. Away" and carry three "moneyline" markets:
  "Will <Home> win on <date>?", "Will <Home> vs. <Away> end in a draw?", "Will <Away> win on <date>?"
The YES price of each is a probability. Prices are stored as 1/p so they line up with
bookmaker quotes, with liquidity/volume in `meta`; thin markets are skipped. EdgeBoard
only reads prices: it never trades, connects a wallet or places orders.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any

from app.core.time import to_naive_utc, utcnow
from app.data.http import CachedFetcher
from app.data.providers.base import EventOdds, OddsProvider, OddsQuote, Sport
from app.data.repository import same_team
from app.odds.config import odds_config

BASE_URL = "https://gamma-api.polymarket.com"
_VS = re.compile(r"^(?:[^:]*:\s*)?(?P<home>.+?)\s+vs\.?\s+(?P<away>.+?)\s*$", re.I)


def _yes_price(m: dict[str, Any]) -> float | None:
    try:
        outcomes = json.loads(m.get("outcomes") or "[]")
        prices = [float(x) for x in json.loads(m.get("outcomePrices") or "[]")]
        return prices[outcomes.index("Yes")]
    except (ValueError, TypeError, IndexError):
        return None


def parse_events(payload: list[dict[str, Any]], min_liquidity: float = 0.0, sport: str = "football") -> list[EventOdds]:
    """Moneyline game events -> EventOdds with home/draw/away quotes (price = 1/p)."""
    out = []
    now = utcnow()
    for ev in payload or []:
        mt = _VS.match(ev.get("title") or "")
        if not mt:
            continue
        home, away = mt.group("home").strip(), mt.group("away").strip()
        probs: dict[str, float] = {}
        start, liq, vol = None, 0.0, 0.0
        for m in ev.get("markets") or []:
            if m.get("sportsMarketType") != "moneyline" or m.get("closed"):
                continue
            q = (m.get("question") or "").lower()
            p = _yes_price(m)
            if p is None or not 0.01 <= p <= 0.99:
                continue
            if "draw" in q:
                sel = "draw"
            elif same_team(re.sub(r"^will\s+|\s+win.*$", "", q), home):
                sel = "home"
            elif same_team(re.sub(r"^will\s+|\s+win.*$", "", q), away):
                sel = "away"
            else:
                continue
            probs[sel] = p
            liq += float(m.get("liquidity") or 0)
            vol += float(m.get("volume") or 0)
            if m.get("gameStartTime"):
                start = to_naive_utc(datetime.fromisoformat(m["gameStartTime"].replace(" ", "T").replace("+00", "+00:00")))
        if start is None or not probs or liq < min_liquidity:
            continue
        meta = {"liquidity": round(liq, 2), "volume": round(vol, 2)}
        market = "1x2" if sport == "football" else "ml"
        quotes = [OddsQuote(provider="polymarket", bookmaker="polymarket", market=market, selection=sel,
                            price=round(1 / p, 4), in_play=start <= now, taken_at=now, meta=meta)
                  for sel, p in probs.items()]
        out.append(EventOdds(home=home, away=away, commence_utc=start, quotes=quotes, in_play=start <= now))
    return out


class PolymarketProvider(OddsProvider):
    """Prediction-market probabilities for football and NBA games."""

    name = "polymarket"

    def __init__(self, fetcher: CachedFetcher, sport: Sport) -> None:
        self.fetcher = fetcher
        self.sport = sport

    async def board(self, sport: Sport, competition_ids: list[str], *, ttl_seconds: float) -> list[EventOdds]:
        cfg = odds_config()["polymarket"]
        tag = cfg.get(f"{sport}_tag")
        if not tag:
            return []
        out: list[EventOdds] = []
        for offset in (0, 100):
            res = await self.fetcher.get_json(
                "/events", {"tag_slug": tag, "closed": "false", "active": "true", "limit": 100, "offset": offset},
                ttl=timedelta(seconds=max(ttl_seconds, 300)))
            out.extend(parse_events(res.data if isinstance(res.data, list) else [], cfg.get("min_liquidity", 0), sport))
        return out
