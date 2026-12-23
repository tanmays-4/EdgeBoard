"""The Odds API (v4) adapter: pre-match and in-play prices from many bookmakers.

Docs: https://the-odds-api.com/liveapi/guides/v4/
GET /v4/sports/{sport_key}/odds?regions=eu&markets=h2h,totals,spreads&oddsFormat=decimal
returns every event of a competition with each bookmaker's prices; events already in
play carry live prices. Credits per call = markets x regions (tracked as the call cost
against the monthly quota; the API's own x-requests-remaining header is trusted too).

Markets are normalised to EdgeBoard's names:
  h2h     -> 1x2 (home / draw / away, matched by team name)
  totals  -> totals (over / under, line = point)
  spreads -> ah (home / away, line = that side's handicap)
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.core.time import to_naive_utc, utcnow
from app.data.http import CachedFetcher
from app.data.providers.base import EventOdds, OddsProvider, OddsQuote, Sport
from app.odds.config import odds_config

BASE_URL = "https://api.the-odds-api.com/v4"


def parse_events(payload: list[dict[str, Any]], provider: str = "the-odds-api",
                 sport: str = "football") -> list[EventOdds]:
    """Normalise a /odds response into EventOdds with one OddsQuote per bookmaker price.

    Football: h2h -> 1x2, spreads -> ah. Basketball / cricket: h2h -> ml (two-way), spreads -> spread.
    """
    win_market = "1x2" if sport == "football" else "ml"
    hcp_market = "ah" if sport == "football" else "spread"
    out = []
    now = utcnow()
    for ev in payload or []:
        home, away = ev.get("home_team"), ev.get("away_team")
        if not home or not away or not ev.get("commence_time"):
            continue
        commence = to_naive_utc(datetime.fromisoformat(ev["commence_time"].replace("Z", "+00:00")))
        quotes: list[OddsQuote] = []
        for bk in ev.get("bookmakers") or []:
            book = bk.get("key") or "unknown"
            for mk in bk.get("markets") or []:
                key = mk.get("key")
                for oc in mk.get("outcomes") or []:
                    price, name, point = oc.get("price"), oc.get("name"), oc.get("point")
                    if not price or price <= 1:
                        continue
                    if key == "h2h":
                        sel = "home" if name == home else "away" if name == away else "draw" if name == "Draw" else None
                        market, line = win_market, None
                    elif key == "totals":
                        sel = {"Over": "over", "Under": "under"}.get(name)
                        market, line = "totals", point
                    elif key == "spreads":
                        sel = "home" if name == home else "away" if name == away else None
                        market, line = hcp_market, point
                    else:
                        continue
                    if sel is None:
                        continue
                    quotes.append(OddsQuote(provider=provider, bookmaker=book, market=market, selection=sel,
                                            price=float(price), line=None if line is None else float(line),
                                            in_play=commence <= now, taken_at=now))
        out.append(EventOdds(home=home, away=away, commence_utc=commence, quotes=quotes, in_play=commence <= now))
    return out


class TheOddsApiProvider(OddsProvider):
    """Bookmaker odds for the competitions mapped in config/odds.toml."""

    name = "the-odds-api"

    def __init__(self, fetcher: CachedFetcher, sport: Sport) -> None:
        self.fetcher = fetcher
        self.sport = sport
        cfg = odds_config()["the_odds_api"]
        self.cost_per_call = len(cfg["markets"].split(",")) * len(cfg["regions"].split(","))

    def sport_keys(self, competition_ids: list[str]) -> list[str]:
        """Sport keys for these competitions; cricket series ids are not stable, so every configured
        cricket key is polled and events are matched to fixtures by teams and start time."""
        cfg = odds_config()["the_odds_api"]
        if self.sport == "cricket":
            return list(cfg.get("cricket_keys", []))
        mapping = cfg["sports"]
        return sorted({mapping[c] for c in competition_ids if c in mapping})

    async def board(self, sport: Sport, competition_ids: list[str], *, ttl_seconds: float) -> list[EventOdds]:
        """One call per sport key (a whole competition), cached for `ttl_seconds`."""
        cfg = odds_config()["the_odds_api"]
        out: list[EventOdds] = []
        for key in self.sport_keys(competition_ids):
            res = await self.fetcher.get_json(
                f"/sports/{key}/odds",
                {"regions": cfg["regions"], "markets": cfg["markets"], "oddsFormat": "decimal", "dateFormat": "iso"},
                ttl=timedelta(seconds=ttl_seconds), cost=self.cost_per_call)
            out.extend(parse_events(res.data if isinstance(res.data, list) else [], sport=sport))
        return out
