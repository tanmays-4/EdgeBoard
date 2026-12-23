"""News: text folding, team matching, tagging, URL canonicalisation, dedup, feed parsing, ingestion."""

from datetime import datetime, timedelta

import httpx

from app.core.time import utcnow
from app.data import repository as repo
from app.data.http import CachedFetcher
from app.data.providers.base import NCompetition, NMatch, NTeam
from app.data.schema import NewsArticle
from app.news import service as news
from app.news.matching import AliasIndex, team_aliases
from app.news.providers import RssNewsProvider, parse_feed
from app.news.tagging import classify
from app.news.text import clean_html, fold


def test_fold_strips_accents_and_punctuation():
    assert fold("Atlético  Madrid!") == "atletico madrid"


def test_aliases_include_config_and_trimmed_names():
    assert {"manchester united", "man utd", "man united"} <= team_aliases("Manchester United")
    assert "brentford" in team_aliases("Brentford FC")
    assert "united" not in team_aliases("United FC") - {"united fc"}  # generic word is never an alias alone


def test_alias_index_matches_whole_words_only():
    idx = AliasIndex([(1, "Inter", None), (2, "Manchester United", None), (3, "Arsenal", None)])
    assert idx.match("Man Utd beat Arsenal") == {2, 3}
    assert idx.match("An international break looms") == set()
    assert idx.match("Inter top the table") == {1}


def test_tags():
    assert classify("Saka ruled out for six weeks with hamstring injury") == ["injury"]
    assert classify("Rice banned for two games after red card") == ["suspension"]
    assert classify("Team news: confirmed XI for the derby") == ["lineup"]
    assert classify("Club in talks over £40m bid for striker") == ["transfer"]
    assert classify("Rovers appoint new manager after boss sacked") == ["manager"]
    assert classify("Fans enjoy sunny afternoon at the stadium") == ["other"]
    assert classify("Interim boss confirms striker is injured") == ["injury", "manager"]


def test_canonical_url_drops_tracking_and_fragment():
    a = news.canonical_url("https://WWW.bbc.co.uk/sport/x/?utm_source=rss&id=5#top")
    assert a == "https://www.bbc.co.uk/sport/x?id=5"
    assert news.url_hash("https://a.com/p?utm_medium=x") == news.url_hash("https://a.com/p/")


def test_clean_html_truncates_on_word_boundary():
    out = clean_html("<p>" + "word " * 100 + "</p>", limit=30)
    assert out.endswith("…") and len(out) <= 31 and "<" not in out


RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Arsenal striker ruled out with knee injury - The Example Times</title>
<link>https://example.com/a1?utm_source=x</link><source url="https://example.com">The Example Times</source>
<description>&lt;a href="x"&gt;Arsenal striker ruled out with knee injury&lt;/a&gt;</description>
<pubDate>Fri, 04 Dec 2026 10:00:00 GMT</pubDate></item>
<item><title>Arsenal forward ruled out with a knee injury</title><link>https://other.com/b</link>
<description>The forward faces weeks out.</description><pubDate>Fri, 04 Dec 2026 11:00:00 GMT</pubDate></item>
<item><title>Chelsea sign defender</title><link>https://other.com/c</link>
<pubDate>Fri, 04 Dec 2026 09:00:00 GMT</pubDate></item>
</channel></rss>"""


def test_parse_feed_google_style():
    arts = parse_feed(RSS, "Feed", "football")
    first = arts[0]
    assert first.title == "Arsenal striker ruled out with knee injury"
    assert first.source == "The Example Times"
    assert first.summary == ""  # summary only repeated the title
    assert first.published_at == datetime(2026, 12, 4, 10, 0)


async def _real_match(s):
    """Insert a non-demo football match (Arsenal v Chelsea) kicking off tomorrow."""
    n = NMatch(sport="football", provider="api-football", provider_id="900",
               competition=NCompetition("39", "Premier League", priority=2),
               home=NTeam("42", "Arsenal"), away=NTeam("49", "Chelsea"),
               kickoff_utc=utcnow() + timedelta(days=1), state="pre", status_short="NS")
    await repo.upsert_matches(s, [n])
    await s.commit()
    return await repo.get_match(s, (await repo.matches_between(
        s, "football", utcnow(), utcnow() + timedelta(days=2)))[0].id)


async def test_ingest_links_teams_dedupes_and_orders(sessions):
    async with sessions() as s:
        m = await _real_match(s)
        feed = CachedFetcher("rss", "", sessions, transport=httpx.MockTransport(lambda r: httpx.Response(200, text=RSS)))
        provider = RssNewsProvider(feed, feed)
        index = await news.build_index(s, "football")
        raws = parse_feed(RSS, "Feed", "football")
        for r in raws:  # make them recent so the 10-day window keeps them
            r.published_at = utcnow() - timedelta(hours=1) + timedelta(minutes=raws.index(r))
        assert await news.ingest(s, raws, index) == 3
        assert await news.ingest(s, raws, index) == 0  # same URLs again: nothing new
        rows = await news.articles_for_match(s, m)
        titles = [a.title for a, _ in rows]
        # the two near-identical Arsenal injury headlines collapse into one (newest kept)
        assert titles == ["Chelsea sign defender", "Arsenal forward ruled out with a knee injury"]
        assert rows[0][1] == ["away"] and rows[1][1] == ["home"]
        stored = (await s.scalars(__import__("sqlalchemy").select(NewsArticle))).all()
        assert {tuple(a.tags) for a in stored} >= {("injury",), ("transfer",)}
        # Team search path: a fresh cache hit is not re-ingested
        team = m.home_team
        assert await news.refresh_team(s, provider, team, ttl=timedelta(minutes=30)) >= 0
        assert await news.refresh_team(s, provider, team, ttl=timedelta(minutes=30)) == 0
