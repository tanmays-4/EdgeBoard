"""Picks and odds endpoints. Paper trading only: these are model outputs, not betting advice."""

from __future__ import annotations

from datetime import date as Date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.time import local_day_bounds_utc, safe_zone, utcnow
from app.data import repository as repo
from app.data.providers.base import Sport
from app.data.registry import get_registry
from app.odds import service as odds
from app.scoring import service as scoring

router = APIRouter(prefix="/api", tags=["picks"])


@router.get("/picks")
async def picks(
    sport: Sport = "football",
    date: Date | None = Query(None, description="Local calendar date (default today in `tz`)"),
    tz: str = "UTC",
    market: str | None = Query(None, pattern="^(1x2|totals|ah|btts|ml|spread)$"),
    min_score: float = Query(0.0, ge=0, le=100),
    s: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Safest Bet (highest p), Best Bet (highest score) and every eligible bet (EV_low > 0) for a day."""
    zone = safe_zone(tz)
    day = date or utcnow().replace(tzinfo=safe_zone("UTC")).astimezone(zone).date()
    start, end = local_day_bounds_utc(day, zone)
    demo = get_registry().demo_active(sport)
    out = await scoring.picks(s, sport, start, end, demo=demo, market=market, min_score=min_score)
    return {"date": day.isoformat(), "tz": zone.key, "sport": sport, "is_demo": demo, **out}


@router.get("/matches/{match_id}/odds")
async def match_odds(match_id: int, s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Best price and fair probability per outcome, Polymarket signal, and the scored candidates."""
    if await repo.get_match(s, match_id) is None:
        raise HTTPException(404, "match not found")
    return await scoring.odds_summary(s, match_id)


@router.get("/matches/{match_id}/odds/history")
async def odds_history(match_id: int, market: str = Query("1x2", pattern="^(1x2|totals|ah|btts|ml|spread)$"),
                       line: float | None = None, s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Line movement: best and median price per selection at every change."""
    if await repo.get_match(s, match_id) is None:
        raise HTTPException(404, "match not found")
    return await odds.history(s, match_id, market, line)
