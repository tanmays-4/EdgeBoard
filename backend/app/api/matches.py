"""Match list / live / detail endpoints."""

from __future__ import annotations

from datetime import date as Date
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import CompetitionGroup, MatchDetailOut, MatchListOut, MatchOut, competition_out, match_out
from app.core.config import get_settings
from app.core.db import get_session
from app.core.time import local_day_bounds_utc, safe_zone, utc_dates_overlapping, utcnow
from app.data import repository as repo
from app.data import service
from app.data.centre import tabs_for
from app.data.providers.base import Sport
from app.data.registry import get_registry
from app.data.schema import Match

router = APIRouter(prefix="/api/matches", tags=["matches"])


@router.get("", response_model=MatchListOut)
async def list_matches(
    sport: Sport = "football",
    date: Date | None = Query(None, description="Local calendar date, default today in `tz`"),
    tz: str = Query("UTC", description="IANA timezone of the viewer, e.g. Asia/Kolkata"),
    s: AsyncSession = Depends(get_session),
) -> MatchListOut:
    """All matches on a local calendar day, grouped by competition, live ones pinned.

    The local day maps to a UTC interval that can straddle two UTC dates; each
    is synced from the provider on demand if stale (cached, quota-aware).
    """
    zone = safe_zone(tz)
    settings = get_settings()
    today_local = utcnow().replace(tzinfo=safe_zone("UTC")).astimezone(zone).date()
    day = date or today_local
    if abs((day - today_local).days) > 60:
        raise HTTPException(400, "date must be within 60 days of today")
    start, end = local_day_bounds_utc(day, zone)
    reg = get_registry()
    demo = reg.demo_active(sport)
    # Only reach out to the provider for the configured window; other dates serve what's stored.
    in_window = -settings.sync_days_back - 1 <= (day - today_local).days <= settings.sync_days_ahead + 1
    if in_window:
        await service.ensure_days(s, sport, utc_dates_overlapping(start, end))

    rows = await repo.matches_between(s, sport, start, end, demo=demo)
    live = [m for m in rows if m.state == "live"]
    groups: dict[int, list[Match]] = {}
    for m in rows:
        if m.state != "live":
            groups.setdefault(m.competition_id, []).append(m)
    ordered = sorted(groups.values(), key=lambda ms: (ms[0].competition.priority,
                                                      ms[0].competition.country or "", ms[0].competition.name))
    return MatchListOut(
        sport=sport,
        date=day.isoformat(),
        tz=zone.key,
        provider=reg.primary_name(sport),
        is_demo=demo,
        live=[match_out(m) for m in sorted(live, key=lambda m: (m.competition.priority, m.kickoff_utc))],
        groups=[CompetitionGroup(competition=competition_out(ms[0].competition),
                                 matches=[match_out(m) for m in ms]) for ms in ordered],
        total=len(rows),
    )


@router.get("/live", response_model=list[MatchOut])
async def live_matches(sport: Sport | None = None, s: AsyncSession = Depends(get_session)) -> list[MatchOut]:
    """Every match currently in play (optionally for one sport); a polling fallback for the WebSocket."""
    q = select(Match).where(Match.state == "live", Match.kickoff_utc >= utcnow() - timedelta(hours=12))
    if sport:
        q = q.where(Match.sport == sport, Match.is_demo.is_(get_registry().demo_active(sport)))
    rows = (await s.scalars(q.order_by(Match.kickoff_utc))).unique().all()
    return [match_out(m) for m in rows]


@router.get("/{match_id}", response_model=MatchDetailOut)
async def match_detail(match_id: int, s: AsyncSession = Depends(get_session)) -> MatchDetailOut:
    """One match with its sport-specific details (half-time score, quarters, innings)."""
    m = await repo.get_match(s, match_id)
    if m is None:
        raise HTTPException(404, "match not found")
    out = match_out(m, detail=True)
    out.tabs = tabs_for(m)
    return out
