"""CricketData.org (CricAPI v1) client: cricket fixtures and live scores.

Docs: https://cricketdata.org/how-to-use-cricket-data-api.aspx
Auth: `apikey` query parameter (kept out of the cache key and logs).
Free tier is ~100 hits/day, so live data uses a 90 s cache TTL even though the
poller ticks every 30 s; ball-by-ball history comes from Cricsheet in step 7.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from app.core.time import to_naive_utc
from app.data.http import CachedFetcher
from app.data.providers.base import NCompetition, NMatch, NTeam, SportsDataProvider, State

BASE_URL = "https://api.cricapi.com/v1"

FORMAT_PRIORITY = {"test": 10, "odi": 20, "t20": 30}


def cricapi_errors(payload: Any) -> str | None:
    """CricAPI signals failures with status != 'success' (and a `reason`)."""
    if not isinstance(payload, dict):
        return "unexpected payload"
    if payload.get("status") != "success":
        return str(payload.get("reason") or payload.get("status") or "failure")
    return None


def innings_text(team: str, scores: list[dict[str, Any]]) -> str | None:
    """Join a team's innings as '245/6 (50)' or '310 & 120/3 (40.2)' for Tests."""
    parts = []
    for s in scores:
        inning = str(s.get("inning", ""))
        if inning.lower().startswith(team.lower()):
            r, w, o = s.get("r"), s.get("w"), s.get("o")
            runs = f"{r}" if w in (None, 10) else f"{r}/{w}"
            parts.append(f"{runs} ({o})" if o is not None else runs)
    return " & ".join(parts) or None


def match_state(item: dict[str, Any]) -> State:
    """pre / live / post / off from CricAPI's started/ended flags and status text."""
    status = str(item.get("status", "")).lower()
    if "abandon" in status or "cancel" in status:
        return "off"
    if item.get("matchEnded"):
        return "post"
    if item.get("matchStarted"):
        return "live"
    return "pre"


def parse_match(item: dict[str, Any]) -> NMatch:
    """Map one CricAPI match object to an NMatch (home = first listed team)."""
    teams: list[str] = item.get("teams") or ["TBC", "TBC"]
    info = {t.get("name"): t for t in item.get("teamInfo") or []}
    scores = item.get("score") or []
    name_parts = [p.strip() for p in str(item.get("name", "")).split(",")]
    series = name_parts[-1] if len(name_parts) >= 3 else (item.get("matchType") or "Cricket").upper()
    fmt = str(item.get("matchType") or "").lower()
    state = match_state(item)
    last = scores[-1] if scores else None

    def team(n: str) -> NTeam:
        t = info.get(n) or {}
        return NTeam(provider_id=n, name=n, short_name=t.get("shortname"), logo_url=t.get("img"))

    return NMatch(
        sport="cricket",
        provider="cricapi",
        provider_id=str(item["id"]),
        competition=NCompetition(
            provider_id=str(item.get("series_id") or series),
            name=series,
            priority=FORMAT_PRIORITY.get(fmt, 100) + 100,
        ),
        home=team(teams[0]),
        away=team(teams[1] if len(teams) > 1 else "TBC"),
        kickoff_utc=to_naive_utc(datetime.fromisoformat(item.get("dateTimeGMT") or f"{item.get('date')}T00:00:00")),
        state=state,
        status_short={"pre": "NS", "live": "LIVE", "post": "RES", "off": "ABD"}[state],
        status_long=item.get("status"),
        clock=f"{last['o']} ov" if state == "live" and last and last.get("o") is not None else None,
        home_score_text=innings_text(teams[0], scores),
        away_score_text=innings_text(teams[1], scores) if len(teams) > 1 else None,
        details={"format": fmt, "innings": scores, "name": item.get("name"),
                 **({"toss": {"winner": item["tossWinner"], "decision": str(item.get("tossChoice", "")).lower()
                              .replace("bowl", "field")}} if item.get("tossWinner") else {})},
        venue=item.get("venue"),
        round=name_parts[1] if len(name_parts) >= 3 else None,
    )


class CricApiProvider(SportsDataProvider):
    """Cricket fixtures and live scores from CricAPI."""

    sport = "cricket"
    name = "cricapi"

    def __init__(self, fetcher: CachedFetcher) -> None:
        self.fetcher = fetcher

    async def _list(self, path: str, offset: int, ttl: timedelta) -> list[dict[str, Any]]:
        res = await self.fetcher.get_json(path, {"offset": offset}, ttl=ttl)
        return res.data.get("data") or []

    async def fixtures_for_date(self, day: date) -> list[NMatch]:
        """CricAPI has no by-date filter: read two pages of /matches (3 h TTL) and filter by date."""
        items: list[dict[str, Any]] = []
        for offset in (0, 25):
            items.extend(await self._list("/matches", offset, timedelta(hours=3)))
        out = []
        for it in items:
            try:
                m = parse_match(it)
            except (KeyError, ValueError):
                continue
            if m.kickoff_utc.date() == day:
                out.append(m)
        return out

    async def live_matches(self) -> list[NMatch]:
        """GET /currentMatches (90 s TTL to protect the free quota), filtered to live."""
        items = await self._list("/currentMatches", 0, timedelta(seconds=90))
        return [m for m in (parse_match(i) for i in items) if m.state == "live"]

    async def matches_by_ids(self, provider_ids: list[str]) -> list[NMatch]:
        """Recently finished matches stay in /currentMatches, so reuse that list."""
        items = await self._list("/currentMatches", 0, timedelta(seconds=90))
        wanted = set(provider_ids)
        return [parse_match(i) for i in items if str(i.get("id")) in wanted]
