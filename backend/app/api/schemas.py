"""Pydantic response models and ORM -> API serialisation."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.core.time import as_aware_utc
from app.data.schema import Competition, Match, Team


class CompetitionOut(BaseModel):
    id: int
    name: str
    country: str | None = None
    logo_url: str | None = None
    flag_url: str | None = None
    priority: int


class TeamOut(BaseModel):
    id: int
    name: str
    short_name: str | None = None
    logo_url: str | None = None


class MatchOut(BaseModel):
    id: int
    sport: str
    competition: CompetitionOut
    home: TeamOut
    away: TeamOut
    kickoff: datetime
    state: str
    status_short: str
    status_long: str | None = None
    minute: int | None = None
    clock: str | None = None
    home_score: int | None = None
    away_score: int | None = None
    home_score_text: str | None = None
    away_score_text: str | None = None
    venue: str | None = None
    round: str | None = None
    is_demo: bool = False


class MatchDetailOut(MatchOut):
    details: dict[str, Any] = {}
    tabs: list[str] = []


class CompetitionGroup(BaseModel):
    competition: CompetitionOut
    matches: list[MatchOut]


class MatchListOut(BaseModel):
    sport: str
    date: str
    tz: str
    provider: str
    is_demo: bool
    live: list[MatchOut]
    groups: list[CompetitionGroup]
    total: int


def competition_out(c: Competition) -> CompetitionOut:
    return CompetitionOut(id=c.id, name=c.name, country=c.country, logo_url=c.logo_url,
                          flag_url=c.flag_url, priority=c.priority)


def team_out(t: Team) -> TeamOut:
    return TeamOut(id=t.id, name=t.name, short_name=t.short_name, logo_url=t.logo_url)


def match_out(m: Match, detail: bool = False) -> MatchOut:
    """Serialise a Match row (kickoff converted to aware UTC)."""
    cls = MatchDetailOut if detail else MatchOut
    data: dict[str, Any] = dict(
        id=m.id, sport=m.sport, competition=competition_out(m.competition),
        home=team_out(m.home_team), away=team_out(m.away_team),
        kickoff=as_aware_utc(m.kickoff_utc), state=m.state, status_short=m.status_short,
        status_long=m.status_long, minute=m.minute, clock=m.clock,
        home_score=m.home_score, away_score=m.away_score,
        home_score_text=m.home_score_text, away_score_text=m.away_score_text,
        venue=m.venue, round=m.round, is_demo=m.is_demo,
    )
    if detail:
        data["details"] = m.details or {}
    return cls(**data)
