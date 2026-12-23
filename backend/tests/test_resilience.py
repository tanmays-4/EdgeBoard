"""Circuit breaker, retries with backoff, quota periods and the budget manager."""

from datetime import datetime, timedelta

import httpx
import pytest

from app.core.providers_config import providers_config
from app.data.budget import BudgetManager
from app.data.http import CachedFetcher, CircuitBreaker, ProviderUnavailable, QuotaPolicy


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def test_breaker_opens_half_opens_once_and_backs_off():
    c = Clock(1000.0)
    b = CircuitBreaker(failure_threshold=3, cooldown=60, max_cooldown=200, clock=c)
    for _ in range(3):
        assert b.allow()
        b.record_failure()
    assert b.state == "open" and not b.allow()
    c.t += 61
    assert b.peek() and b.allow()          # one trial call after the cooldown
    assert b.state == "half_open" and not b.allow()  # ...and only one
    b.record_failure()                     # trial failed: reopen with doubled cooldown
    assert b.state == "open" and b.cooldown == 120
    c.t += 121
    assert b.allow()
    b.record_success()
    assert b.state == "closed" and b.cooldown == 60 and b.failures == 0


def test_quota_periods():
    q = QuotaPolicy("month", 500)
    now = datetime(2026, 12, 18, 9, 30)
    assert q.period_start(now).isoformat() == "2026-12-01"
    assert q.period_end(now) == datetime(2027, 1, 1)
    assert QuotaPolicy("day", 100).period_end(now) == datetime(2026, 12, 19)


def _fetcher(sessions, responses, **kw):
    """Fetcher whose transport replays `responses` (ints = status codes, Exception = raised)."""
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request):
        r = responses[min(calls["n"], len(responses) - 1)]
        calls["n"] += 1
        if isinstance(r, Exception):
            raise r
        return httpx.Response(r, json={"ok": True})

    async def sleep(d):
        sleeps.append(d)

    f = CachedFetcher("p", "https://x.test", sessions, transport=httpx.MockTransport(handler), sleep=sleep, **kw)
    return f, calls, sleeps


async def test_transient_errors_are_retried_with_exponential_backoff(sessions):
    f, calls, sleeps = _fetcher(sessions, [503, httpx.ConnectTimeout("slow"), 200], retries=2, backoff_base=0.5)
    res = await f.get_json("/a", ttl=timedelta(minutes=1))
    assert res.data == {"ok": True} and calls["n"] == 3
    assert 0.5 <= sleeps[0] <= 0.625 and 1.0 <= sleeps[1] <= 1.25   # base * 2^attempt (+ <=25% jitter)


async def test_client_errors_are_not_retried(sessions):
    f, calls, sleeps = _fetcher(sessions, [404], retries=3)
    with pytest.raises(ProviderUnavailable):
        await f.get_json("/a", ttl=timedelta(minutes=1))
    assert calls["n"] == 1 and sleeps == []


async def test_open_breaker_stops_network_calls(sessions):
    f, calls, _ = _fetcher(sessions, [500], retries=0, breaker=CircuitBreaker(failure_threshold=2, cooldown=600))
    for path in ("/a", "/b"):
        with pytest.raises(ProviderUnavailable):
            await f.get_json(path, ttl=timedelta(minutes=1))
    assert f.breaker.state == "open" and not f.usable
    with pytest.raises(ProviderUnavailable, match="circuit open"):
        await f.get_json("/c", ttl=timedelta(minutes=1))
    assert calls["n"] == 2
    rate, attempts = f.error_rate()
    assert rate == 1.0 and attempts == 2


async def test_monthly_quota_counts_every_attempt(sessions):
    f, calls, _ = _fetcher(sessions, [503, 503, 200], retries=2, quota=QuotaPolicy("month", 2))
    with pytest.raises(ProviderUnavailable, match="quota"):
        await f.get_json("/a", ttl=timedelta(minutes=1))
    assert calls["n"] == 2   # the third attempt was refused by the quota, not sent


async def test_budget_stretches_interval_to_fit_quota(sessions):
    now = datetime(2026, 12, 5, 12, 0)          # 12 h left in the UTC day
    clock = Clock(now)
    cfg = providers_config()
    bm = BudgetManager(cfg, clock=clock)
    f = CachedFetcher("api-x", "https://x.test", sessions, quota=QuotaPolicy("day", 100))
    # 100 calls, 15% reserved -> 85 for background; one job owning the whole budget:
    interval = await bm.effective_interval(f, "live_scores")
    assert interval == pytest.approx(12 * 3600 / 85, rel=1e-3)   # ~508 s instead of 30 s
    assert await bm.permit(f, "live_scores")
    clock.t = now + timedelta(seconds=60)
    assert not await bm.permit(f, "live_scores")               # too soon at this budget
    clock.t = now + timedelta(seconds=interval + 1)
    assert await bm.permit(f, "live_scores")
    # A second job on the same provider shares the budget (0.6 vs 0.25 -> live gets 0.6/0.85).
    await bm.permit(f, "live_events")
    shared = await bm.effective_interval(f, "live_scores")
    assert shared == pytest.approx((12 * 3600 - interval - 1) / (85 * 0.6 / 0.85), rel=1e-2)


async def test_budget_exhausted_and_unmetered(sessions):
    bm = BudgetManager(providers_config(), clock=Clock(datetime(2026, 12, 5, 12, 0)))
    f = CachedFetcher("api-y", "https://x.test", sessions, quota=QuotaPolicy("day", 10))
    async with sessions() as s:
        h = await f.health_row(s)
        h.calls_in_period = 9          # only the reserve (1.5 calls) is left
        await s.commit()
    assert await bm.effective_interval(f, "live_scores") is None
    assert not await bm.permit(f, "live_scores")
    free = CachedFetcher("rss", "", sessions)
    assert await bm.effective_interval(free, "news") == 900
