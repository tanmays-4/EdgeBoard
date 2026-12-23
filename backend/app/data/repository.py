"""Persistence of normalised provider data and the queries the API needs."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.data.providers.base import NCompetition, NMatch, NTeam, Sport
from app.data.schema import Competition, Match, MatchLink, SyncLog, Team
from app.news.text import fold, jaccard, tokens

# Fields whose change should be pushed to WebSocket clients.
LIVE_FIELDS: tuple[str, ...] = (
    "state", "status_short", "minute", "clock", "home_score", "away_score",
    "home_score_text", "away_score_text",
)


async def _upsert_competition(s: AsyncSession, sport: str, provider: str, c: NCompetition,
                              cache: dict) -> Competition:
    """Get-or-create a competition by (provider, provider_id), refreshing display fields."""
    key = ("c", provider, c.provider_id)
    if key in cache:
        return cache[key]
    row = await s.scalar(select(Competition).where(
        Competition.provider == provider, Competition.provider_id == c.provider_id))
    if row is None:
        row = Competition(sport=sport, provider=provider, provider_id=c.provider_id, name=c.name)
        s.add(row)
    row.name, row.country, row.logo_url, row.flag_url = c.name, c.country, c.logo_url, c.flag_url
    row.season, row.priority = c.season, c.priority
    cache[key] = row
    return row


async def _upsert_team(s: AsyncSession, sport: str, provider: str, t: NTeam, cache: dict) -> Team:
    """Get-or-create a team by (provider, provider_id)."""
    key = ("t", provider, t.provider_id)
    if key in cache:
        return cache[key]
    row = await s.scalar(select(Team).where(Team.provider == provider, Team.provider_id == t.provider_id))
    if row is None:
        row = Team(sport=sport, provider=provider, provider_id=t.provider_id, name=t.name)
        s.add(row)
    row.name = t.name
    row.short_name = t.short_name or row.short_name
    row.logo_url = t.logo_url or row.logo_url
    row.country = t.country or row.country
    cache[key] = row
    return row


def same_team(a: str, b: str) -> bool:
    """Do two providers' names denote the same team? ("LA Lakers" vs "Los Angeles Lakers").

    Equal after folding, one name's words contained in the other's, or word-set
    Jaccard >= 0.5 (shared words / all words).
    """
    fa, fb = fold(a), fold(b)
    if fa == fb:
        return True
    ta, tb = set(fa.split()), set(fb.split())
    if ta and tb and (ta <= tb or tb <= ta):
        return True
    return jaccard(tokens(a), tokens(b)) >= 0.5


async def _resolve(s: AsyncSession, n: NMatch) -> Match | None:
    """Find the row a provider's match belongs to: by link, by origin id, or cross-provider."""
    link = await s.get(MatchLink, (n.provider, n.provider_id))
    if link is not None:
        return await s.get(Match, link.match_id)
    row = await s.scalar(select(Match).where(Match.provider == n.provider, Match.provider_id == n.provider_id))
    if row is not None or n.is_demo:
        return row
    # Same fixture already created by another provider? Same sport, kick-off within 90 min, same teams.
    window = timedelta(minutes=90)
    candidates = (await s.scalars(select(Match).where(
        Match.sport == n.sport, Match.is_demo.is_(False), Match.provider != n.provider,
        Match.kickoff_utc >= n.kickoff_utc - window, Match.kickoff_utc <= n.kickoff_utc + window,
    ))).unique()
    for c in candidates:
        if same_team(c.home_team.name, n.home.name) and same_team(c.away_team.name, n.away.name):
            return c
    return None


async def upsert_matches_detailed(s: AsyncSession, items: list[NMatch]) -> tuple[list[Match], list[Match]]:
    """Insert or update matches. Returns (rows whose live-visible fields changed, all touched rows).

    A match first reported by another provider keeps its origin teams/competition;
    the reporting provider only updates the live state (score, clock, status, details).
    The caller commits.
    """
    cache: dict = {}
    changed: list[Match] = []
    touched: list[Match] = []
    for n in items:
        row = await _resolve(s, n)
        is_new = row is None
        foreign = row is not None and row.provider != n.provider
        if row is None:
            # Added to the session only once its foreign keys are set (avoids a premature autoflush).
            row = Match(sport=n.sport, provider=n.provider, provider_id=n.provider_id)
        before = tuple(getattr(row, f) for f in LIVE_FIELDS)
        if not foreign:
            comp = await _upsert_competition(s, n.sport, n.provider, n.competition, cache)
            home = await _upsert_team(s, n.sport, n.provider, n.home, cache)
            away = await _upsert_team(s, n.sport, n.provider, n.away, cache)
            await s.flush()
            row.competition_id, row.home_team_id, row.away_team_id = comp.id, home.id, away.id
            row.competition, row.home_team, row.away_team = comp, home, away
            for f in ("kickoff_utc", "venue", "round", "is_demo"):
                setattr(row, f, getattr(n, f))
        for f in LIVE_FIELDS + ("status_long",):
            setattr(row, f, getattr(n, f))
        if n.details or not foreign:
            row.details = n.details or {}
        row.updated_at = utcnow()
        if is_new:
            s.add(row)
        await s.flush()
        if await s.get(MatchLink, (n.provider, n.provider_id)) is None:
            s.add(MatchLink(provider=n.provider, provider_id=n.provider_id, match_id=row.id))
        touched.append(row)
        if is_new or before != tuple(getattr(row, f) for f in LIVE_FIELDS):
            changed.append(row)
    await s.flush()
    return changed, touched


async def upsert_matches(s: AsyncSession, items: list[NMatch]) -> list[Match]:
    """Insert or update matches; return the rows whose live-visible fields changed."""
    changed, _ = await upsert_matches_detailed(s, items)
    return changed


async def provider_ids(s: AsyncSession, provider: str, match_ids: list[int]) -> list[str]:
    """The ids a provider uses for the given matches (only those it has reported before)."""
    if not match_ids:
        return []
    rows = await s.scalars(select(MatchLink.provider_id).where(
        MatchLink.provider == provider, MatchLink.match_id.in_(match_ids)))
    return list(rows)


async def matches_between(s: AsyncSession, sport: Sport, start: datetime, end: datetime,
                          demo: bool | None = None) -> list[Match]:
    """Matches of a sport with kickoff in [start, end); `demo` filters demo vs real rows."""
    q = select(Match).where(Match.sport == sport, Match.kickoff_utc >= start, Match.kickoff_utc < end)
    if demo is not None:
        q = q.where(Match.is_demo.is_(demo))
    return list((await s.scalars(q.order_by(Match.kickoff_utc))).unique())


async def live_candidates(s: AsyncSession, sport: Sport, demo: bool, now: datetime | None = None) -> list[Match]:
    """Matches the poller must watch: live now, or scheduled to have kicked off already.

    A 'pre' match whose kickoff is within the last 4 hours (or the next 2 minutes)
    may have started without us knowing, so it counts as a candidate too. If this
    list is empty, the poller makes no API call at all.
    """
    now = now or utcnow()
    q = select(Match).where(
        Match.sport == sport,
        Match.is_demo.is_(demo),
        or_(
            Match.state == "live",
            and_(Match.state == "pre",
                 Match.kickoff_utc <= now + timedelta(minutes=2),
                 Match.kickoff_utc >= now - timedelta(hours=4)),
        ),
    )
    return list((await s.scalars(q)).unique())


async def get_match(s: AsyncSession, match_id: int) -> Match | None:
    """Single match with competition and teams eagerly loaded."""
    return await s.get(Match, match_id)


async def _sync_row(s: AsyncSession, sport: str, provider: str, day) -> SyncLog | None:
    return await s.scalar(select(SyncLog).where(
        SyncLog.sport == sport, SyncLog.provider == provider, SyncLog.day == day))


async def last_synced(s: AsyncSession, sport: str, providers: list[str], day) -> SyncLog | None:
    """Most recent fixtures pull for (sport, UTC day) by any of `providers`."""
    return await s.scalar(select(SyncLog).where(
        SyncLog.sport == sport, SyncLog.provider.in_(providers), SyncLog.day == day
    ).order_by(SyncLog.synced_at.desc()).limit(1))


async def mark_synced(s: AsyncSession, sport: str, provider: str, day, count: int) -> None:
    """Record a successful fixtures pull for (sport, provider, UTC day)."""
    row = await _sync_row(s, sport, provider, day)
    if row is None:
        row = SyncLog(sport=sport, provider=provider, day=day)
        s.add(row)
    row.synced_at, row.match_count = utcnow(), count
