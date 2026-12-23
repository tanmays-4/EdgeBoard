"""Match-page endpoints: centre (overview/lineups/stats), head-to-head, table, news."""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.time import as_aware_utc
from app.data import repository as repo
from app.data.centre import get_centre
from app.data.centre_types import H2HMatch, MatchCentre, StandingGroup
from app.data.http import ProviderUnavailable
from app.data.registry import get_registry
from app.data.schema import Match
from app.news import service as news

router = APIRouter(prefix="/api/matches", tags=["match centre"])


async def _match(s: AsyncSession, match_id: int) -> Match:
    m = await repo.get_match(s, match_id)
    if m is None:
        raise HTTPException(404, "match not found")
    return m


class CentreOut(BaseModel):
    centre: MatchCentre | None


@router.get("/{match_id}/centre", response_model=CentreOut)
async def centre(match_id: int, s: AsyncSession = Depends(get_session)) -> CentreOut:
    """Events, lineups, statistics and injuries (football); null for sports without them."""
    return CentreOut(centre=await get_centre(s, await _match(s, match_id)))


class H2HSummary(BaseModel):
    """Counts from the perspective of *this* fixture's home and away teams."""

    played: int
    home_wins: int
    draws: int
    away_wins: int
    home_goals: int
    away_goals: int


class H2HOut(BaseModel):
    available: bool
    summary: H2HSummary | None = None
    matches: list[H2HMatch] = []


def summarise_h2h(meetings: list[H2HMatch]) -> H2HSummary:
    """Re-orient each past meeting to today's home/away teams and tally W/D/L and goals."""
    hw = d = aw = hg = ag = 0
    for x in meetings:
        if x.home_score is None or x.away_score is None:
            continue
        ours, theirs = (x.home_score, x.away_score) if x.current_home_was_home else (x.away_score, x.home_score)
        hg, ag = hg + ours, ag + theirs
        if ours > theirs:
            hw += 1
        elif ours < theirs:
            aw += 1
        else:
            d += 1
    return H2HSummary(played=hw + d + aw, home_wins=hw, draws=d, away_wins=aw, home_goals=hg, away_goals=ag)


@router.get("/{match_id}/h2h", response_model=H2HOut)
async def head_to_head(match_id: int, s: AsyncSession = Depends(get_session)) -> H2HOut:
    """Last meetings between the two teams, newest first, with a summary."""
    m = await _match(s, match_id)
    reg = get_registry()
    provider = reg.origin(m)
    if provider is None or "h2h" not in reg.capabilities(m):
        return H2HOut(available=False)
    try:
        meetings = await provider.head_to_head(m)
    except ProviderUnavailable:
        return H2HOut(available=False)
    meetings = [x.model_copy(update={"date": as_aware_utc(x.date)}) for x in meetings]
    return H2HOut(available=True, summary=summarise_h2h(meetings), matches=meetings)


class TableOut(BaseModel):
    available: bool
    format: str
    groups: list[StandingGroup] = []
    home_provider_id: str
    away_provider_id: str


@router.get("/{match_id}/table", response_model=TableOut)
async def table(match_id: int, s: AsyncSession = Depends(get_session)) -> TableOut:
    """Competition standings with both teams' ids so the UI can highlight them."""
    m = await _match(s, match_id)
    reg = get_registry()
    provider = reg.origin(m)
    base = dict(format=m.sport, home_provider_id=m.home_team.provider_id, away_provider_id=m.away_team.provider_id)
    if provider is None or "table" not in reg.capabilities(m):
        return TableOut(available=False, **base)
    try:
        groups = await provider.standings(m)
    except ProviderUnavailable:
        return TableOut(available=False, **base)
    # For cups with many groups, show only the groups containing either team.
    ids = {m.home_team.provider_id, m.away_team.provider_id}
    relevant = [g for g in groups if any(r.team_provider_id in ids for r in g.rows)]
    return TableOut(available=bool(groups), groups=relevant or groups, **base)


class ArticleOut(BaseModel):
    id: int
    title: str
    url: str
    summary: str | None
    source: str
    published_at: datetime
    tags: list[str]
    sides: list[str]


class NewsOut(BaseModel):
    is_demo: bool
    articles: list[ArticleOut]


@router.get("/{match_id}/news", response_model=NewsOut)
async def match_news(match_id: int, s: AsyncSession = Depends(get_session)) -> NewsOut:
    """Articles about either team, newest first and deduplicated.

    Team search feeds are refreshed on demand (30 min cache), on top of the
    15-minute background job. Demo teams are fictional, so they have no news.
    """
    m = await _match(s, match_id)
    if m.is_demo:
        return NewsOut(is_demo=True, articles=[])
    provider = get_registry().news
    for team in (m.home_team, m.away_team):
        await news.refresh_team(s, provider, team, ttl=timedelta(minutes=30))
    rows = await news.articles_for_match(s, m)
    return NewsOut(is_demo=False, articles=[
        ArticleOut(id=a.id, title=a.title, url=a.url, summary=a.summary, source=a.source,
                   published_at=as_aware_utc(a.published_at), tags=a.tags or ["other"], sides=sides)
        for a, sides in rows
    ])
