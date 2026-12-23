"""News ingestion and per-match retrieval.

Pipeline per article: canonical URL -> skip if already stored (just add team links)
-> skip if an identical folded title from the same sport landed in the last 3 days
-> tag -> store -> link to every team whose name/alias appears in title+summary.
At read time, near-duplicates from different outlets (word-set Jaccard >= 0.6)
are collapsed, keeping the newest.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.data.http import ProviderUnavailable
from app.data.schema import ArticleTeam, Match, NewsArticle, Team
from app.news.matching import AliasIndex
from app.news.providers import NewsProvider, RawArticle
from app.news.tagging import classify
from app.news.text import fold, jaccard, tokens

log = logging.getLogger(__name__)

TRACKING = ("utm_", "at_", "ocid", "cmpid", "fbclid", "gclid", "ref")
DUP_THRESHOLD = 0.6


def canonical_url(url: str) -> str:
    """Lower-case host, drop fragment and tracking parameters, trim trailing slash."""
    p = urlsplit(url.strip())
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not k.lower().startswith(TRACKING)]
    path = p.path.rstrip("/") or "/"
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), path, urlencode(q), ""))


def url_hash(url: str) -> str:
    return hashlib.sha256(canonical_url(url).encode()).hexdigest()


async def build_index(s: AsyncSession, sport: str) -> AliasIndex:
    """Alias index over real (non-demo) teams playing from 2 days ago to 8 days ahead."""
    now = utcnow()
    team_ids = set()
    rows = await s.execute(
        select(Match.home_team_id, Match.away_team_id).where(
            Match.sport == sport, Match.is_demo.is_(False),
            Match.kickoff_utc >= now - timedelta(days=2), Match.kickoff_utc <= now + timedelta(days=8)))
    for h, a in rows:
        team_ids.update((h, a))
    if not team_ids:
        return AliasIndex([])
    teams = (await s.execute(select(Team.id, Team.name, Team.short_name).where(Team.id.in_(team_ids)))).all()
    return AliasIndex(teams)


async def ingest(s: AsyncSession, raws: list[RawArticle], index: AliasIndex) -> int:
    """Store new articles and link them to matched teams. Returns how many were new.

    Articles that mention no indexed team are not stored: we only keep news we can attach to a match.
    """
    new = 0
    since = utcnow() - timedelta(days=3)
    for r in raws:
        teams = index.match(f"{r.title} {r.summary}")
        if not teams:
            continue
        h = url_hash(r.url)
        art = await s.scalar(select(NewsArticle).where(NewsArticle.url_hash == h))
        if art is None:
            key = fold(r.title)[:400]
            art = await s.scalar(select(NewsArticle).where(
                NewsArticle.title_key == key, NewsArticle.sport == r.sport, NewsArticle.published_at >= since))
        if art is None:
            art = NewsArticle(url=r.url[:800], url_hash=h, title=r.title[:400], title_key=fold(r.title)[:400],
                              summary=r.summary or None, source=r.source[:120], sport=r.sport,
                              published_at=r.published_at, tags=classify(r.title, r.summary))
            s.add(art)
            await s.flush()
            new += 1
        linked = set((await s.scalars(select(ArticleTeam.team_id).where(ArticleTeam.article_id == art.id))).all())
        for tid in teams - linked:
            s.add(ArticleTeam(article_id=art.id, team_id=tid))
    await s.commit()
    return new


async def refresh_general(s: AsyncSession, provider: NewsProvider, sport: str) -> int:
    """Pull the sport's general feeds and attach articles to teams with upcoming/recent matches."""
    index = await build_index(s, sport)
    if not len(index):
        return 0
    return await ingest(s, await provider.general(sport), index)


async def refresh_team(s: AsyncSession, provider: NewsProvider, team: Team, ttl: timedelta) -> int:
    """Search news for one team; a fresh cache hit means it was already ingested, so skip."""
    try:
        raws, cached = await provider.for_team(team.name, team.sport, ttl)
    except ProviderUnavailable as exc:
        log.info("team news %s unavailable: %s", team.name, exc)
        return 0
    if cached:
        return 0
    return await ingest(s, raws, AliasIndex([(team.id, team.name, team.short_name)]))


def dedupe(articles: list[NewsArticle]) -> list[NewsArticle]:
    """Collapse near-identical headlines across outlets; input must be newest-first."""
    kept: list[tuple[NewsArticle, set[str]]] = []
    for a in articles:
        tk = tokens(a.title)
        if all(jaccard(tk, other) < DUP_THRESHOLD for _, other in kept):
            kept.append((a, tk))
    return [a for a, _ in kept]


async def articles_for_match(s: AsyncSession, m: Match, limit: int = 30) -> list[tuple[NewsArticle, list[str]]]:
    """Recent articles about either team, newest first, deduplicated, with which side(s) they concern."""
    since = utcnow() - timedelta(days=10)
    rows = (await s.execute(
        select(NewsArticle, ArticleTeam.team_id)
        .join(ArticleTeam, ArticleTeam.article_id == NewsArticle.id)
        .where(ArticleTeam.team_id.in_((m.home_team_id, m.away_team_id)), NewsArticle.published_at >= since)
        .order_by(NewsArticle.published_at.desc())
        .limit(200)
    )).all()
    sides: dict[int, set[str]] = {}
    arts: dict[int, NewsArticle] = {}
    for art, tid in rows:
        arts[art.id] = art
        sides.setdefault(art.id, set()).add("home" if tid == m.home_team_id else "away")
    ordered = sorted(arts.values(), key=lambda a: a.published_at, reverse=True)
    return [(a, sorted(sides[a.id], key=["home", "away"].index)) for a in dedupe(ordered)[:limit]]
