"""CachedFetcher: cache hits, stale fallback, quotas, disabled providers, payload validation."""

from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.data.http import CachedFetcher, ProviderUnavailable
from app.data.providers.api_football import api_sports_errors
from app.data.schema import ApiCache, ProviderHealth


def make(sessions, handler, **kw):
    calls = {"n": 0}

    def wrapped(request: httpx.Request):
        calls["n"] += 1
        return handler(request)

    async def no_sleep(_):
        return None

    f = CachedFetcher("test", "https://api.example.test", sessions,
                      transport=httpx.MockTransport(wrapped), sleep=no_sleep, **kw)
    return f, calls


async def test_second_call_is_served_from_cache(sessions):
    f, calls = make(sessions, lambda r: httpx.Response(200, json={"response": [1]}))
    a = await f.get_json("/x", {"d": 1}, ttl=timedelta(hours=1))
    b = await f.get_json("/x", {"d": 1}, ttl=timedelta(hours=1))
    assert a.data == b.data == {"response": [1]}
    assert (a.from_cache, b.from_cache) == (False, True)
    assert calls["n"] == 1


async def test_stale_cache_served_when_provider_fails(sessions):
    state = {"ok": True}

    def handler(r):
        return httpx.Response(200, json={"v": 1}) if state["ok"] else httpx.Response(503)

    f, _ = make(sessions, handler)
    await f.get_json("/x", ttl=timedelta(seconds=1))
    async with sessions() as s:  # force expiry
        await s.execute(update(ApiCache).values(expires_at=datetime(2000, 1, 1)))
        await s.commit()
    state["ok"] = False
    res = await f.get_json("/x", ttl=timedelta(seconds=1))
    assert res.stale and res.data == {"v": 1}
    async with sessions() as s:
        h = await s.get(ProviderHealth, "test")
        assert h.last_error and "503" in h.last_error


async def test_no_cache_and_failure_raises(sessions):
    f, _ = make(sessions, lambda r: httpx.Response(500))
    with pytest.raises(ProviderUnavailable):
        await f.get_json("/x", ttl=timedelta(seconds=1))


async def test_disabled_provider_never_calls_network(sessions):
    f, calls = make(sessions, lambda r: httpx.Response(200, json={}), enabled=False)
    with pytest.raises(ProviderUnavailable):
        await f.get_json("/x", ttl=timedelta(seconds=1))
    assert calls["n"] == 0


async def test_daily_quota_is_enforced(sessions):
    f, calls = make(sessions, lambda r: httpx.Response(200, json={}), daily_quota=2)
    await f.get_json("/a", ttl=timedelta(hours=1))
    await f.get_json("/b", ttl=timedelta(hours=1))
    with pytest.raises(ProviderUnavailable, match="quota"):
        await f.get_json("/c", ttl=timedelta(hours=1))
    assert calls["n"] == 2


async def test_api_level_errors_are_failures(sessions):
    f, _ = make(sessions, lambda r: httpx.Response(200, json={"errors": {"token": "bad key"}}),
                validate=api_sports_errors)
    with pytest.raises(ProviderUnavailable, match="bad key"):
        await f.get_json("/x", ttl=timedelta(hours=1))
    async with sessions() as s:  # an error payload must never be cached
        assert (await s.scalars(select(ApiCache))).all() == []


async def test_auth_params_sent_but_not_in_cache_key(sessions):
    seen = {}

    def handler(r):
        seen.update(dict(r.url.params))
        return httpx.Response(200, json={})

    f, _ = make(sessions, handler, auth_params={"apikey": "secret"})
    await f.get_json("/x", {"offset": 0}, ttl=timedelta(hours=1))
    assert seen["apikey"] == "secret"
    async with sessions() as s:
        row = (await s.scalars(select(ApiCache))).one()
        assert "secret" not in row.url and "apikey" not in row.params
