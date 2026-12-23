"""Match-centre persistence: fetch from the provider when stale, store, serve from the DB.

Freshness follows how fast a match can still change (see `centre_ttl`). If the
provider fails, whatever is stored is returned with `stale=True`.
"""

from __future__ import annotations

import logging
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.data.centre_types import Injury, Lineup, LineupPlayer, MatchCentre, MatchEvent, StatRow
from app.data.freshness import centre_ttl
from app.data.http import ProviderUnavailable
from app.data.registry import get_registry
from app.data.schema import EventRow, InjuryRow, LineupRow, Match, StatsRow

log = logging.getLogger(__name__)


def tabs_for(m: Match) -> list[str]:
    """Which match-page tabs this match can fill, given its sport and provider."""
    caps = get_registry().capabilities(m)
    tabs = ["overview"]
    if "centre" in caps:
        tabs += ["lineups", "stats"]
    if "h2h" in caps:
        tabs.append("h2h")
    if "table" in caps:
        tabs.append("table")
    return tabs + ["news", "prediction"]


async def _store(s: AsyncSession, m: Match, c: MatchCentre) -> None:
    """Replace the match's events, lineups and injuries; upsert its stats/sync row."""
    await s.execute(delete(EventRow).where(EventRow.match_id == m.id))
    await s.execute(delete(InjuryRow).where(InjuryRow.match_id == m.id))
    await s.execute(delete(LineupRow).where(LineupRow.match_id == m.id))
    for i, e in enumerate(c.events):
        s.add(EventRow(match_id=m.id, seq=i, **e.model_dump()))
    for lu in c.lineups:
        s.add(LineupRow(match_id=m.id, side=lu.side, formation=lu.formation, coach=lu.coach,
                        start=[p.model_dump() for p in lu.start], subs=[p.model_dump() for p in lu.subs]))
    for inj in c.injuries:
        s.add(InjuryRow(match_id=m.id, **inj.model_dump()))
    row = await s.get(StatsRow, m.id)
    if row is None:
        row = StatsRow(match_id=m.id)
        s.add(row)
    row.stats = [r.model_dump() for r in c.stats]
    row.referee = c.referee
    row.synced_at = utcnow()
    if m.state == "pre" and (c.lineups or c.injuries):
        # Model hook: confirmed lineups / injuries are new inputs, so recompute before kick-off.
        from app.models.service import invalidate

        await invalidate(s, m.id)
    await s.commit()


async def _load(s: AsyncSession, m: Match, row: StatsRow | None) -> MatchCentre:
    """Rebuild a MatchCentre from stored rows."""
    events = (await s.scalars(select(EventRow).where(EventRow.match_id == m.id).order_by(EventRow.seq))).all()
    lineups = (await s.scalars(select(LineupRow).where(LineupRow.match_id == m.id))).all()
    injuries = (await s.scalars(select(InjuryRow).where(InjuryRow.match_id == m.id))).all()
    return MatchCentre(
        events=[MatchEvent(minute=e.minute, extra=e.extra, side=e.side, kind=e.kind, player=e.player,
                           related=e.related, detail=e.detail) for e in events],
        lineups=sorted([Lineup(side=lu.side, formation=lu.formation, coach=lu.coach,
                               start=[LineupPlayer(**p) for p in lu.start], subs=[LineupPlayer(**p) for p in lu.subs])
                        for lu in lineups], key=lambda lu: lu.side != "home"),
        injuries=[Injury(side=i.side, player=i.player, status=i.status, reason=i.reason) for i in injuries],
        stats=[StatRow(**r) for r in (row.stats if row else [])],
        referee=row.referee if row else None,
        available=row is not None,
    )


async def get_centre(s: AsyncSession, m: Match, *, job: str | None = None) -> MatchCentre | None:
    """Centre data for a match, refreshed from its origin provider when stale.

    None if the sport/provider has no centre data. With `job`, the refresh is subject
    to the budget manager; a throttled refresh serves what is stored.
    """
    reg = get_registry()
    if "centre" not in reg.capabilities(m):
        return None
    provider = reg.origin(m)
    row = await s.get(StatsRow, m.id)
    if row is not None and utcnow() - row.synced_at < centre_ttl(m):
        return await _load(s, m, row)
    try:
        if provider is None or not provider.usable:
            raise ProviderUnavailable("provider unavailable or circuit open")
        if job and provider.fetcher is not None and not await reg.budget.permit(provider.fetcher, job):
            return await _load(s, m, row)
        fresh = await provider.match_centre(m)  # type: ignore[union-attr]
    except ProviderUnavailable as exc:
        log.info("centre for match %s unavailable: %s", m.id, exc)
        c = await _load(s, m, row)
        c.stale = True
        return c
    await _store(s, m, fresh)
    return fresh
