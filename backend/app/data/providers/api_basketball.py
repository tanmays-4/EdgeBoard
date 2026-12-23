"""API-Basketball (api-sports.io v1) client: games and live scores.

Docs: https://api-sports.io/documentation/basketball/v1
Shares the api-sports account (and therefore the daily quota) with API-Football.
The /games endpoint has no `live=all` filter, so live polling re-reads today's
UTC slate with a short TTL and filters in-play games.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from app.core.time import to_naive_utc, utcnow
from app.data.centre_types import H2HMatch, StandingGroup, StandingRow
from app.data.http import CachedFetcher
from app.data.providers.base import NCompetition, NMatch, NTeam, SportsDataProvider, State
from app.data.schema import Match

BASE_URL = "https://v1.basketball.api-sports.io"

LEAGUE_PRIORITY: dict[int, int] = {12: 1, 120: 2, 116: 3, 117: 4, 202: 5}  # NBA, EuroLeague, NCAA, WNBA, ACB

STATUS_STATE: dict[str, State] = {
    "NS": "pre",
    "Q1": "live", "Q2": "live", "Q3": "live", "Q4": "live", "OT": "live", "BT": "live", "HT": "live",
    "FT": "post", "AOT": "post", "AWD": "post",
    "POST": "off", "CANC": "off", "SUSP": "off", "ABD": "off",
}


def basketball_clock(short: str, timer: str | None) -> str | None:
    """Display clock such as 'Q3 7:12', 'HT', or 'FT'."""
    if short in ("Q1", "Q2", "Q3", "Q4", "OT"):
        return f"{short} {timer}'" if timer else short
    if short in ("HT", "BT", "FT", "AOT"):
        return {"BT": "Break", "AOT": "FT/OT"}.get(short, short)
    return None


def parse_standings(payload: dict[str, Any]) -> list[StandingGroup]:
    """/standings response (a list of tables, one per group/conference) -> StandingGroups.

    Basketball has no draws or league points: rows carry wins/losses and points
    scored/conceded, and the UI ranks by the provider's position (win percentage).
    """
    groups: list[StandingGroup] = []
    for table in payload.get("response", []):
        rows = []
        for r in table:
            games = r.get("games") or {}
            pts = r.get("points") or {}
            rows.append(StandingRow(
                rank=r.get("position") or 0, team_provider_id=str(r["team"]["id"]), team=r["team"]["name"],
                logo_url=r["team"].get("logo"), played=games.get("played"),
                win=(games.get("win") or {}).get("total"), lose=(games.get("lose") or {}).get("total"),
                goals_for=pts.get("for"), goals_against=pts.get("against"), form=r.get("form"),
                description=r.get("description"),
            ))
        name = ((table[0].get("group") or {}).get("name") if table else None) or "Standings"
        groups.append(StandingGroup(name=name, rows=rows))
    return groups


def parse_game(item: dict[str, Any]) -> NMatch:
    """Map one API-Basketball `response[]` game object to an NMatch."""
    lg, country = item["league"], item.get("country") or {}
    status = item.get("status") or {}
    short = status.get("short") or "NS"
    sh = (item.get("scores") or {}).get("home") or {}
    sa = (item.get("scores") or {}).get("away") or {}
    teams = item["teams"]
    quarters = {
        "home": [sh.get(f"quarter_{i}") for i in range(1, 5)] + [sh.get("over_time")],
        "away": [sa.get(f"quarter_{i}") for i in range(1, 5)] + [sa.get("over_time")],
    }
    return NMatch(
        sport="basketball",
        provider="api-basketball",
        provider_id=str(item["id"]),
        competition=NCompetition(
            provider_id=str(lg["id"]),
            name=lg.get("name") or "Unknown",
            country=country.get("name"),
            logo_url=lg.get("logo"),
            flag_url=country.get("flag"),
            season=str(lg.get("season")) if lg.get("season") else None,
            priority=LEAGUE_PRIORITY.get(int(lg["id"]), 500),
        ),
        home=NTeam(str(teams["home"]["id"]), teams["home"]["name"], logo_url=teams["home"].get("logo")),
        away=NTeam(str(teams["away"]["id"]), teams["away"]["name"], logo_url=teams["away"].get("logo")),
        kickoff_utc=to_naive_utc(datetime.fromisoformat(item["date"])),
        state=STATUS_STATE.get(short, "pre"),
        status_short=short,
        status_long=status.get("long"),
        clock=basketball_clock(short, status.get("timer")),
        home_score=sh.get("total"),
        away_score=sa.get("total"),
        details={"quarters": quarters},
        round=item.get("stage") or item.get("week"),
    )


class ApiBasketballProvider(SportsDataProvider):
    """Basketball games for every league the API-Basketball plan covers."""

    sport = "basketball"
    name = "api-basketball"
    capabilities = frozenset({"h2h", "table"})

    def __init__(self, fetcher: CachedFetcher) -> None:
        self.fetcher = fetcher

    async def fixtures_for_date(self, day: date) -> list[NMatch]:
        """GET /games?date=YYYY-MM-DD&timezone=UTC."""
        ttl = timedelta(days=7) if day < utcnow().date() - timedelta(days=1) else timedelta(hours=1)
        res = await self.fetcher.get_json("/games", {"date": day.isoformat(), "timezone": "UTC"}, ttl=ttl)
        return [parse_game(x) for x in res.data.get("response", [])]

    async def live_matches(self) -> list[NMatch]:
        """Today's UTC slate with a 25 s TTL, filtered to in-play games."""
        res = await self.fetcher.get_json(
            "/games", {"date": utcnow().date().isoformat(), "timezone": "UTC"}, ttl=timedelta(seconds=25)
        )
        return [m for m in (parse_game(x) for x in res.data.get("response", [])) if m.state == "live"]

    async def matches_by_ids(self, provider_ids: list[str]) -> list[NMatch]:
        """GET /games?id=N for each game (the API takes one id per call), capped at 5 per poll."""
        out: list[NMatch] = []
        for pid in provider_ids[:5]:
            res = await self.fetcher.get_json("/games", {"id": pid}, ttl=timedelta(seconds=25))
            out.extend(parse_game(x) for x in res.data.get("response", []))
        return out

    async def head_to_head(self, m: Match, last: int = 10) -> list[H2HMatch]:
        """GET /games?h2h=home-away (cached a day); keep the last `last` finished games."""
        h, a = m.home_team.provider_id, m.away_team.provider_id
        res = await self.fetcher.get_json("/games", {"h2h": f"{h}-{a}"}, ttl=timedelta(days=1))
        games = [parse_game(x) for x in res.data.get("response", [])]
        out = [H2HMatch(date=g.kickoff_utc, competition=g.competition.name, home=g.home.name, away=g.away.name,
                        home_score=g.home_score, away_score=g.away_score,
                        current_home_was_home=g.home.provider_id == h) for g in games if g.state == "post"]
        return sorted(out, key=lambda x: x.date, reverse=True)[:last]

    async def standings(self, m: Match) -> list[StandingGroup]:
        """GET /standings?league=&season= (6 h TTL)."""
        if not m.competition.season:
            return []
        res = await self.fetcher.get_json(
            "/standings", {"league": m.competition.provider_id, "season": m.competition.season},
            ttl=timedelta(hours=6))
        return parse_standings(res.data)

    async def season_games(self, start_year: int) -> list[NMatch]:
        """Every NBA game of a season in one call: GET /games?league=12&season=YYYY-YYYY+1 (cached a day)."""
        res = await self.fetcher.get_json("/games", {"league": 12, "season": f"{start_year}-{start_year + 1}"},
                                          ttl=timedelta(days=1))
        return [parse_game(x) for x in res.data.get("response", [])]
