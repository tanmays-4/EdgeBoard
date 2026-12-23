"""balldontlie.io (v1) client: NBA games and live scores, used as the basketball fallback.

Docs: https://docs.balldontlie.io
Auth: `Authorization: <key>` header (free key; the free tier allows 5 requests/minute).
The games endpoint has no live filter, so live polling re-reads today's games with a
short TTL. Status is "Final", an in-game label ("3rd Qtr", "Halftime"), or, before
tip-off, the scheduled start time.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from app.core.time import to_naive_utc, utcnow
from app.data.http import CachedFetcher, ProviderUnavailable
from app.data.providers.base import NCompetition, NMatch, NTeam, SportsDataProvider, State

BASE_URL = "https://api.balldontlie.io/v1"
NBA = NCompetition(provider_id="nba", name="NBA", country="USA", priority=1)


def bdl_errors(payload: Any) -> str | None:
    """balldontlie answers errors with an `error`/`message` object instead of `data`."""
    if not isinstance(payload, dict) or "data" not in payload:
        return str((payload or {}).get("error") or (payload or {}).get("message") or "unexpected payload")
    return None


def _team(t: dict[str, Any]) -> NTeam:
    return NTeam(provider_id=str(t["id"]), name=t.get("full_name") or t.get("name") or "?",
                 short_name=t.get("abbreviation"))


def game_state(g: dict[str, Any]) -> tuple[State, str, str | None]:
    """(state, status_short, clock) from balldontlie's free-text status, period and time."""
    status = str(g.get("status") or "")
    period = int(g.get("period") or 0)
    low = status.lower()
    if low.startswith("final"):
        return "post", "AOT" if "ot" in low else "FT", "FT"
    if "half" in low:
        return "live", "HT", "HT"
    if period > 0:
        q = f"Q{period}" if period <= 4 else "OT"
        t = str(g.get("time") or "").strip()
        return "live", q, f"{q} {t}" if t and t.lower() not in ("final", "end") else q
    if "postpon" in low:
        return "off", "POST", None
    return "pre", "NS", None


def parse_game(g: dict[str, Any]) -> NMatch:
    """Map one balldontlie game to an NMatch (kick-off from `datetime`, else the date)."""
    state, short, clock = game_state(g)
    raw_dt = g.get("datetime") or (g.get("status") if "T" in str(g.get("status")) else None)
    kickoff = to_naive_utc(datetime.fromisoformat(str(raw_dt).replace("Z", "+00:00"))) if raw_dt else \
        datetime.combine(date.fromisoformat(str(g["date"])[:10]), datetime.min.time())
    quarters = {
        side: [g.get(f"{prefix}_q{i}") for i in range(1, 5)] + [
            sum(v for i in range(1, 4) if (v := g.get(f"{prefix}_ot{i}")) is not None) or None]
        for side, prefix in (("home", "home"), ("away", "visitor"))
    }
    has_quarters = any(v is not None for v in quarters["home"])
    return NMatch(
        sport="basketball", provider="balldontlie", provider_id=str(g["id"]), competition=NBA,
        home=_team(g["home_team"]), away=_team(g["visitor_team"]), kickoff_utc=kickoff,
        state=state, status_short=short, status_long=g.get("status"), clock=clock,
        home_score=g.get("home_team_score") if state != "pre" else None,
        away_score=g.get("visitor_team_score") if state != "pre" else None,
        details={"quarters": quarters} if has_quarters else {},
        round="Playoffs" if g.get("postseason") else "Regular season",
    )


class BallDontLieProvider(SportsDataProvider):
    """NBA fixtures + live scores (no match-centre data)."""

    sport = "basketball"
    name = "balldontlie"

    def __init__(self, fetcher: CachedFetcher) -> None:
        self.fetcher = fetcher

    async def _games(self, day: date, ttl: timedelta) -> list[NMatch]:
        res = await self.fetcher.get_json("/games", {"dates[]": day.isoformat(), "per_page": 100}, ttl=ttl)
        return [parse_game(g) for g in res.data.get("data", [])]

    async def fixtures_for_date(self, day: date) -> list[NMatch]:
        """Games listed under `day` plus the next date, filtered to tip-offs on UTC `day`.

        balldontlie dates are US calendar dates, so evening tip-offs fall on the next UTC day.
        """
        ttl = timedelta(days=7) if day < utcnow().date() - timedelta(days=1) else timedelta(hours=1)
        games = await self._games(day, ttl) + await self._games(day - timedelta(days=1), ttl)
        seen, out = set(), []
        for g in games:
            if g.kickoff_utc.date() == day and g.provider_id not in seen:
                seen.add(g.provider_id)
                out.append(g)
        return out

    async def live_matches(self) -> list[NMatch]:
        """Today's and yesterday's (US date) games with a 25 s TTL, filtered to in-play."""
        today = utcnow().date()
        out = []
        for d in (today - timedelta(days=1), today):
            out.extend(m for m in await self._games(d, timedelta(seconds=25)) if m.state == "live")
        return out

    async def matches_by_ids(self, provider_ids: list[str]) -> list[NMatch]:
        """GET /games/{id} for each (capped at 3 per poll to respect the 5/min free tier)."""
        out = []
        for pid in provider_ids[:3]:
            try:
                res = await self.fetcher.get_json(f"/games/{pid}", ttl=timedelta(seconds=25))
            except ProviderUnavailable:
                continue
            g = res.data.get("data")
            if g:
                out.append(parse_game(g))
        return out

    async def season_games(self, start_year: int) -> list[NMatch]:
        """Every game of a season: GET /games?seasons[]=YYYY, following the cursor (100 per page)."""
        out: list[NMatch] = []
        cursor = None
        for _ in range(30):
            params = {"seasons[]": start_year, "per_page": 100, **({"cursor": cursor} if cursor else {})}
            res = await self.fetcher.get_json("/games", params, ttl=timedelta(days=1))
            out.extend(parse_game(g) for g in res.data.get("data", []))
            cursor = (res.data.get("meta") or {}).get("next_cursor")
            if not cursor:
                break
        return out
