"""Fallback chains, cross-provider match resolution, demo selection, balldontlie parsing, admin page."""

from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core import config
from app.core.time import utcnow
from app.data import registry as reg_mod
from app.data import repository as repo
from app.data import service
from app.data.http import ProviderUnavailable
from app.data.providers import balldontlie
from app.data.providers.base import NCompetition, NMatch, NTeam
from app.data.registry import Throttled, get_registry
from app.data.schema import Match, MatchLink, SyncLog

KEY = "bdl_secret_key_123456"


@pytest.fixture
def keys(monkeypatch):
    """Configure both basketball providers (no real network: transports are replaced per test)."""
    monkeypatch.setenv("API_BASKETBALL_KEY", "apisports_secret_987654")
    monkeypatch.setenv("BALLDONTLIE_API_KEY", KEY)
    config.get_settings.cache_clear()
    reg_mod.set_registry(None)


def _bdl_game(gid, status="Final", period=4, home=110, away=100, day=None):
    day = day or utcnow().date()
    return {"id": gid, "date": day.isoformat(), "datetime": f"{day.isoformat()}T01:00:00.000Z",
            "status": status, "period": period, "time": "5:21" if period and status != "Final" else "Final",
            "postseason": False, "home_team_score": home, "visitor_team_score": away,
            "home_team": {"id": 14, "full_name": "Los Angeles Lakers", "abbreviation": "LAL"},
            "visitor_team": {"id": 2, "full_name": "Boston Celtics", "abbreviation": "BOS"},
            "home_q1": 30, "home_q2": 25, "home_q3": None, "home_q4": None}


def _mock(reg, name, handler):
    async def no_sleep(_):
        return None

    f = reg.fetchers[name]
    f._transport = httpx.MockTransport(handler)
    f._sleep = no_sleep


def test_balldontlie_states():
    assert balldontlie.game_state({"status": "Final"})[0] == "post"
    assert balldontlie.game_state({"status": "Final/OT"})[1] == "AOT"
    assert balldontlie.game_state({"status": "Halftime", "period": 2})[1] == "HT"
    assert balldontlie.game_state({"status": "3rd Qtr", "period": 3, "time": "5:21"}) == ("live", "Q3", "Q3 5:21")
    assert balldontlie.game_state({"status": "2026-12-06T00:30:00Z", "period": 0})[0] == "pre"
    m = balldontlie.parse_game(_bdl_game(7, status="3rd Qtr", period=3))
    assert (m.state, m.home.name, m.home_score, m.details["quarters"]["home"][:2]) == ("live", "Los Angeles Lakers", 110, [30, 25])


async def test_demo_only_when_no_real_provider_is_configured(sessions, keys):
    reg = get_registry()
    assert reg.demo_active("football")                 # no football key
    assert not reg.demo_active("basketball")
    assert [p.name for p in reg.chain("basketball", "live")] == ["api-basketball", "balldontlie"]


async def test_fixtures_fall_back_when_primary_fails(sessions, keys):
    reg = get_registry()
    _mock(reg, "api-basketball", lambda r: httpx.Response(500))
    _mock(reg, "balldontlie", lambda r: httpx.Response(200, json={"data": [_bdl_game(1)]}))
    day = utcnow().date()
    async with sessions() as s:
        changed = await service.sync_day(s, "basketball", day, force=True)
        assert len(changed) == 1 and changed[0].provider == "balldontlie"
        log = (await s.scalars(select(SyncLog))).one()
        assert log.provider == "balldontlie"
    assert reg.primary_name("basketball") == "balldontlie"


async def test_stale_primary_does_not_hide_fresh_fallback(sessions, keys):
    """The first provider has expired cache and is now failing: the chain must try the next one."""
    reg = get_registry()
    _mock(reg, "api-basketball", lambda r: httpx.Response(200, json={"response": [], "errors": []}))
    _mock(reg, "balldontlie", lambda r: httpx.Response(200, json={"data": [_bdl_game(2)]}))
    p = reg.adapters["api-basketball"]
    await p.fixtures_for_date(utcnow().date())        # populates api-basketball's cache
    async with sessions() as s:                        # expire it
        from app.data.schema import ApiCache
        for row in (await s.scalars(select(ApiCache))).all():
            row.expires_at = utcnow() - timedelta(days=1)
        await s.commit()
    _mock(reg, "api-basketball", lambda r: httpx.Response(500))
    items, used = await reg.run("basketball", "fixtures", lambda p: p.fixtures_for_date(utcnow().date()))
    assert used.name == "balldontlie" and items[0].provider_id == "2"


async def test_fallback_provider_updates_the_same_match(sessions, keys):
    """api-basketball created the game; balldontlie's live feed must update that row, not add one."""
    tip = utcnow().replace(microsecond=0) - timedelta(minutes=30)
    origin = NMatch(sport="basketball", provider="api-basketball", provider_id="555",
                    competition=NCompetition("12", "NBA", priority=1),
                    home=NTeam("145", "Los Angeles Lakers"), away=NTeam("133", "Boston Celtics"),
                    kickoff_utc=tip, state="live", status_short="Q1", home_score=20, away_score=18)
    reg = get_registry()
    _mock(reg, "api-basketball", lambda r: httpx.Response(500))
    game = _bdl_game(99, status="3rd Qtr", period=3, home=80, away=77)
    game["datetime"] = tip.isoformat() + "Z"
    _mock(reg, "balldontlie", lambda r: httpx.Response(200, json={"data": [game]}))
    async with sessions() as s:
        await repo.upsert_matches(s, [origin])
        await s.commit()
        changed = await service.poll_live(s, "basketball")
        assert len(changed) == 1
        assert (await s.scalar(select(func.count()).select_from(Match))) == 1
        m = changed[0]
        assert (m.provider, m.home_score, m.away_score, m.clock) == ("api-basketball", 80, 77, "Q3 5:21")
        links = {(lk.provider, lk.provider_id) for lk in (await s.scalars(select(MatchLink))).all()}
        assert links == {("api-basketball", "555"), ("balldontlie", "99")}


async def test_name_matching_rules():
    # Abbreviated city names are not guessed: a wrong merge is worse than a missed one.
    assert not repo.same_team("LA Lakers", "Los Angeles Lakers")
    assert repo.same_team("Boston Celtics", "Celtics")
    assert repo.same_team("Atlético Madrid", "Atletico Madrid")
    assert not repo.same_team("Manchester City", "Manchester United")


async def test_all_throttled_raises_throttled(sessions, keys, monkeypatch):
    reg = get_registry()

    async def deny(*a, **k):
        return False

    monkeypatch.setattr(reg.budget, "permit", deny)
    with pytest.raises(Throttled):
        await reg.run("basketball", "live", lambda p: p.live_matches(), job="live_scores")
    with pytest.raises(ProviderUnavailable):   # Throttled is a ProviderUnavailable for callers that don't care
        await reg.run("basketball", "live", lambda p: p.live_matches(), job="live_scores")


def test_admin_status_shows_health_and_no_secrets(keys, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "on")   # no outbound calls
    config.get_settings.cache_clear()
    reg_mod.set_registry(None)
    from app.main import create_app

    with TestClient(create_app()) as c:
        r = c.get("/api/admin/status")
        assert r.status_code == 200
        body = r.json()
        names = {p["provider"]: p for p in body["providers"]}
        assert names["balldontlie"]["configured"] and names["cricapi"]["status"] == "not configured"
        assert names["api-football"]["quota"]["limit"] == 100
        assert {j["job"] for j in body["jobs"]} >= {"live_scores", "live_events", "fixtures_sync", "news"}
        assert body["chains"]["basketball"]["live"] == ["api-basketball", "balldontlie"]
        assert KEY not in r.text and "apisports_secret_987654" not in r.text
