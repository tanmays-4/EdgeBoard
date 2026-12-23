"""Credentials must never reach logs, provider_health, exceptions or API responses."""

import logging
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.data.http import CachedFetcher, ProviderUnavailable
from app.data.schema import ProviderHealth

SECRET = "sk_test_9f8e7d6c5b4a"


async def test_failed_call_redacts_query_and_header_keys(sessions, caplog):
    def handler(r):
        return httpx.Response(404)  # httpx's 4xx message quotes the full URL, query-string key included

    async def no_sleep(_):
        return None

    f = CachedFetcher("cricapi", "https://api.example.test", sessions, auth_params={"apikey": SECRET},
                      headers={"x-apisports-key": SECRET}, transport=httpx.MockTransport(handler), sleep=no_sleep)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ProviderUnavailable) as exc:
        await f.get_json("/matches", {"offset": 0}, ttl=timedelta(minutes=1))
    assert SECRET not in str(exc.value)
    assert SECRET not in caplog.text
    async with sessions() as s:
        h = await s.get(ProviderHealth, "cricapi")
        assert h.last_error and SECRET not in h.last_error and "***" in h.last_error


def test_health_never_returns_key_values(monkeypatch):
    monkeypatch.setenv("API_FOOTBALL_KEY", SECRET)
    monkeypatch.setenv("CRICAPI_KEY", SECRET)
    monkeypatch.setenv("DEMO_MODE", "on")  # no outbound calls in the test
    from app.core.config import get_settings
    from app.main import create_app

    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        body = c.get("/api/health").text
        assert SECRET not in body
        assert '"configured":true' in body.replace(" ", "")
