"""News sources. NewsProvider is the interface; RssNewsProvider is the adapter that
reads public RSS feeds (BBC Sport, ESPN, ...) and Google News search RSS per team."""

from __future__ import annotations

import calendar
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import quote_plus

import feedparser

from app.core.time import utcnow
from app.data.http import CachedFetcher, ProviderUnavailable
from app.news.config import news_config
from app.news.text import clean_html, fold

log = logging.getLogger(__name__)

SPORT_WORD = {"football": "football", "basketball": "basketball", "cricket": "cricket"}


@dataclass(slots=True)
class RawArticle:
    """One feed entry before matching/tagging/storage."""

    url: str
    title: str
    summary: str
    source: str
    published_at: datetime  # naive UTC
    sport: str


class NewsProvider(ABC):
    """A source of sports news articles."""

    name: str

    @abstractmethod
    async def general(self, sport: str) -> list[RawArticle]:
        """Latest articles from the sport's general feeds."""

    @abstractmethod
    async def for_team(self, team: str, sport: str, ttl: timedelta) -> tuple[list[RawArticle], bool]:
        """Articles found by searching for one team. Returns (articles, served_from_cache)."""


def parse_feed(text: str, default_source: str, sport: str) -> list[RawArticle]:
    """Parse RSS/Atom text with feedparser into RawArticles.

    Google News titles look like 'Headline - Publisher'; the publisher becomes the
    source and is removed from the title. Summaries that only repeat the title are dropped.
    """
    parsed = feedparser.parse(text)
    out = []
    for e in parsed.entries:
        link, title = e.get("link"), (e.get("title") or "").strip()
        if not link or not title:
            continue
        source = (e.get("source") or {}).get("title") or default_source
        if source and title.endswith(f" - {source}"):
            title = title[: -len(source) - 3].strip()
        summary = clean_html(e.get("summary") or e.get("description"))
        if fold(summary).startswith(fold(title)[:60]):
            summary = ""
        when = e.get("published_parsed") or e.get("updated_parsed")
        published = (datetime.fromtimestamp(calendar.timegm(when), UTC).replace(tzinfo=None)
                     if when else utcnow())
        out.append(RawArticle(url=link, title=title, summary=summary, source=source,
                              published_at=min(published, utcnow()), sport=sport))
    return out


class RssNewsProvider(NewsProvider):
    """General sport feeds plus a Google News search feed per team (both cached)."""

    name = "rss"

    def __init__(self, feeds: CachedFetcher, google: CachedFetcher) -> None:
        self.feeds = feeds
        self.google = google

    async def general(self, sport: str) -> list[RawArticle]:
        """Read every configured feed for the sport (15 min cache); a failing feed is skipped."""
        out: list[RawArticle] = []
        for feed in news_config().feeds.get(sport, []):
            try:
                res = await self.feeds.get_text(feed.url, ttl=timedelta(minutes=14))
            except ProviderUnavailable as exc:
                log.info("feed %s unavailable: %s", feed.url, exc)
                continue
            out.extend(parse_feed(res.data, feed.name, sport))
        return out

    async def for_team(self, team: str, sport: str, ttl: timedelta) -> tuple[list[RawArticle], bool]:
        """Google News RSS search: '"<team>" <sport> when:7d'."""
        cfg = news_config()
        if not cfg.google_news_enabled or not cfg.google_news_url:
            return [], True
        query = quote_plus(f'"{team}" {SPORT_WORD.get(sport, "")} when:7d')
        res = await self.google.get_text(cfg.google_news_url.format(query=query), ttl=ttl)
        return parse_feed(res.data, "Google News", sport), res.from_cache
