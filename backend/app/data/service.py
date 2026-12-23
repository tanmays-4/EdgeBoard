"""Ingestion services shared by the scheduler and the API.

* `sync_day`     – pull one UTC day's fixtures for a sport and upsert them.
* `ensure_window`– make sure every UTC day overlapping a user's local day is
                   fresh enough, pulling only stale ones (quota friendly).
* `poll_live`    – the 30-second live loop: poll only when something is (or
                   should be) in play, and return what changed for broadcast.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.providers_config import providers_config
from app.core.time import utcnow
from app.data import repository as repo
from app.data.http import ProviderUnavailable
from app.data.providers.base import Sport
from app.data.registry import Throttled, get_registry
from app.data.schema import Match

log = logging.getLogger(__name__)


def sync_max_age(day: date, now: datetime) -> timedelta | None:
    """How old a day's fixture pull may be before we refresh it.

    * Days that ended more than a day ago: never refresh once synced after they ended.
    * Yesterday, today and tomorrow: at the fixtures_sync cadence (6 h; live polling keeps scores fresh).
    * Further ahead: twice a day.
    Returns None for 'only if never synced after the day ended'.
    """
    today = now.date()
    if day < today - timedelta(days=1):
        return None
    if day <= today + timedelta(days=1):
        return timedelta(seconds=providers_config().job("fixtures_sync").interval_seconds)
    return timedelta(hours=12)


async def sync_day(s: AsyncSession, sport: Sport, day: date, *, force: bool = False,
                   job: str | None = None) -> list[Match]:
    """Pull fixtures for one UTC day if stale (or forced) through the fixtures fallback chain.

    Returns changed matches. Provider failures are logged and swallowed: the API keeps
    serving what is in the DB. `job` subjects the call to the budget manager.
    """
    reg = get_registry()
    chain = reg.chain(sport, "fixtures")
    if not chain:
        return []
    now = utcnow()
    if not force:
        last = await repo.last_synced(s, sport, [p.name for p in chain], day)
        max_age = sync_max_age(day, now)
        if last is not None:
            if max_age is None and last.synced_at.date() > day:
                return []
            if max_age is not None and now - last.synced_at < max_age:
                return []
    try:
        items, used = await reg.run(sport, "fixtures", lambda p: p.fixtures_for_date(day), job=job)
    except Throttled:
        return []
    except ProviderUnavailable as exc:
        log.info("fixtures %s %s unavailable: %s", sport, day, exc)
        return []
    changed = await repo.upsert_matches(s, items)
    await repo.mark_synced(s, sport, used.name, day, len(items))
    await s.commit()
    return changed


async def ensure_days(s: AsyncSession, sport: Sport, days: list[date], *, job: str | None = None) -> None:
    """Sync each UTC day in `days` that is missing or stale."""
    for d in days:
        await sync_day(s, sport, d, job=job)


async def poll_live(s: AsyncSession, sport: Sport) -> list[Match]:
    """One tick of the live loop for a sport. Returns matches whose score/clock/state changed.

    1. Find candidates (live, or past kickoff but not yet marked live). None -> no API call.
    2. Fetch a live feed through the fallback chain (budget-gated) and upsert it. A fallback
       provider's matches resolve onto the same rows via match links.
    3. Matches we had as live that vanished from the feed have probably finished:
       refresh them by id from any provider that knows their id.
    """
    reg = get_registry()
    candidates = await repo.live_candidates(s, sport, demo=reg.demo_active(sport))
    if not candidates:
        return []
    try:
        live, _ = await reg.run(sport, "live", lambda p: p.live_matches(), job="live_scores")
    except Throttled:
        return []
    except ProviderUnavailable as exc:
        log.info("live %s unavailable: %s", sport, exc)
        await s.rollback()
        return []
    changed, touched = await repo.upsert_matches_detailed(s, live)
    seen = {m.id for m in touched}
    dropped = [m.id for m in candidates if m.state == "live" and m.id not in seen]
    if dropped:
        async def refresh(p):
            ids = await repo.provider_ids(s, p.name, dropped)
            if not ids:
                raise ProviderUnavailable("no ids for these matches")
            return await p.matches_by_ids(ids)

        try:
            finals, _ = await reg.run(sport, "live", refresh)
            changed += await repo.upsert_matches(s, finals)
        except ProviderUnavailable as exc:
            log.info("final-state refresh %s unavailable: %s", sport, exc)
    await s.commit()
    return changed
