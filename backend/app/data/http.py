"""Resilient, rate-limited, DB-cached HTTP access to external APIs.

Every external call in EdgeBoard goes through `CachedFetcher`, which:

1. Returns a fresh cached response if one exists (no network call).
2. Refuses immediately if the provider's circuit breaker is open.
3. Checks the provider's quota (per day or per month) and per-minute rate limit.
4. Calls the API, retrying timeouts and 5xx responses with exponential backoff
   (base * 2^attempt, plus up to 25% random jitter so clients don't retry in lockstep).
5. Validates the payload, stores it in `api_cache`.
6. On failure, falls back to the most recent cached response (`stale=True`) and
   records the error. Only when nothing is cached does it raise
   `ProviderUnavailable`, which callers treat as "try the next provider / no data".

Credentials (query-string keys and auth headers) are redacted from every error
message before it is logged, stored or returned.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import logging
import random
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.time import utcnow
from app.data.schema import ApiCache, ProviderHealth

log = logging.getLogger(__name__)


class ProviderUnavailable(RuntimeError):
    """No live response and no cached fallback for this request."""


# Inside a fallback chain, every provider but the last should fail fast instead of
# answering with stale cache, so the next provider gets a chance to return fresh data.
ALLOW_STALE: contextvars.ContextVar[bool] = contextvars.ContextVar("allow_stale", default=True)


class RateLimited(RuntimeError):
    """The per-minute window is full and waiting would take too long."""


class _Transient(RuntimeError):
    """A failure worth retrying (timeout, connection error, HTTP 5xx)."""


# --------------------------------------------------------------------------- rate limit
class SlidingWindowLimiter:
    """At most `per_minute` calls in any rolling 60-second window.

    Keeps the timestamps of recent calls in a deque. If the window is full,
    the caller must wait until the oldest call is more than 60 s old:
        wait = 60 - (now - t_oldest)
    If that wait exceeds `max_wait` we raise instead of blocking, so an API
    request can fall back to cache (or the next provider) rather than hang.
    """

    def __init__(
        self,
        per_minute: int,
        max_wait: float = 20.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Any] = asyncio.sleep,
    ) -> None:
        self.per_minute = max(1, per_minute)
        self.max_wait = max_wait
        self._clock = clock
        self._sleep = sleep
        self._calls: deque[float] = deque()
        self._lock = asyncio.Lock()

    def _prune(self, now: float) -> None:
        """Drop call timestamps older than the 60 s window."""
        while self._calls and now - self._calls[0] >= 60.0:
            self._calls.popleft()

    async def acquire(self) -> None:
        """Reserve one call slot, sleeping briefly if the window is full."""
        async with self._lock:
            now = self._clock()
            self._prune(now)
            if len(self._calls) >= self.per_minute:
                wait = 60.0 - (now - self._calls[0])
                if wait > self.max_wait:
                    raise RateLimited(f"window full, next slot in {wait:.1f}s")
                await self._sleep(wait)
                now = self._clock()
                self._prune(now)
            self._calls.append(now)


# --------------------------------------------------------------------------- breaker
BreakerState = Literal["closed", "open", "half_open"]


class CircuitBreaker:
    """Classic three-state circuit breaker.

    closed     calls flow; `failure_threshold` consecutive failures -> open.
    open       calls are refused for `cooldown` seconds (no load on a dead API).
    half_open  after the cooldown one trial call is let through:
               success -> closed (cooldown resets); failure -> open again with
               the cooldown doubled, capped at `max_cooldown`.
    """

    def __init__(self, failure_threshold: int = 5, cooldown: float = 60.0, max_cooldown: float = 900.0,
                 clock: Callable[[], float] = time.time) -> None:
        self.failure_threshold = max(1, failure_threshold)
        self.base_cooldown = cooldown
        self.max_cooldown = max_cooldown
        self._clock = clock
        self.state: BreakerState = "closed"
        self.failures = 0
        self.cooldown = cooldown
        self.opened_at: float | None = None
        self.trips = 0
        self._trial = False  # a half-open trial call is in flight

    @property
    def open_until(self) -> float | None:
        return self.opened_at + self.cooldown if self.state == "open" and self.opened_at else None

    def peek(self) -> bool:
        """Would a call be allowed now? (No state change; used to pick a provider in a chain.)"""
        if self.state == "open":
            return self.opened_at is not None and self._clock() >= self.opened_at + self.cooldown
        return not (self.state == "half_open" and self._trial)

    def allow(self) -> bool:
        """Reserve permission for one call. After the cooldown, exactly one trial call passes."""
        if self.state == "open" and self.opened_at is not None and self._clock() >= self.opened_at + self.cooldown:
            self.state, self._trial = "half_open", False
        if self.state == "open":
            return False
        if self.state == "half_open":
            if self._trial:
                return False
            self._trial = True
        return True

    def record_success(self) -> None:
        self.state, self.failures, self.cooldown, self.opened_at = "closed", 0, self.base_cooldown, None
        self._trial = False

    def record_failure(self) -> None:
        self._trial = False
        self.failures += 1
        if self.state == "half_open":
            self.cooldown = min(self.cooldown * 2, self.max_cooldown)
            self._open()
        elif self.failures >= self.failure_threshold:
            self._open()

    def _open(self) -> None:
        self.state, self.opened_at = "open", self._clock()
        self.trips += 1


# --------------------------------------------------------------------------- quota
@dataclass(frozen=True, slots=True)
class QuotaPolicy:
    """A call allowance per UTC day or UTC calendar month."""

    period: Literal["day", "month"]
    limit: int

    def period_start(self, now: datetime) -> date:
        d = now.date()
        return d if self.period == "day" else d.replace(day=1)

    def period_end(self, now: datetime) -> datetime:
        """Naive-UTC instant when the counter resets."""
        start = self.period_start(now)
        if self.period == "day":
            return datetime.combine(start + timedelta(days=1), datetime.min.time())
        nxt = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
        return datetime.combine(nxt, datetime.min.time())


# --------------------------------------------------------------------------- fetcher
@dataclass(slots=True)
class FetchResult:
    """Decoded body plus where it came from."""

    data: Any
    from_cache: bool
    stale: bool = False


def cache_key(provider: str, url: str, params: dict[str, Any] | None) -> str:
    """Stable sha256 over provider, URL and sorted query params."""
    blob = json.dumps([provider, url, sorted((params or {}).items())], default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


class CachedFetcher:
    """HTTP GET with cache, breaker, retries, rate limit, quota and stale fallback for one provider."""

    def __init__(
        self,
        provider: str,
        base_url: str,
        sessions: async_sessionmaker[AsyncSession],
        *,
        headers: dict[str, str] | None = None,
        auth_params: dict[str, str] | None = None,
        secret_headers: tuple[str, ...] = ("x-apisports-key", "x-api-key", "authorization"),
        per_minute: int = 30,
        quota: QuotaPolicy | None = None,
        daily_quota: int | None = None,
        timeout: float = 15.0,
        retries: int = 2,
        backoff_base: float = 0.5,
        breaker: CircuitBreaker | None = None,
        enabled: bool = True,
        validate: Callable[[Any], str | None] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Any] = asyncio.sleep,
    ) -> None:
        self.provider = provider
        self.base_url = base_url.rstrip("/")
        self.sessions = sessions
        self.headers = headers or {}
        # Query-string credentials (e.g. ?apikey=) are added at call time and never cached/logged.
        self.auth_params = auth_params or {}
        self._secrets = [v for v in self.auth_params.values() if v] + [
            v for k, v in self.headers.items() if k.lower() in secret_headers and v
        ]
        self.limiter = SlidingWindowLimiter(per_minute)
        self.quota = quota or (QuotaPolicy("day", daily_quota) if daily_quota is not None else None)
        self.timeout = timeout
        self.retries = max(0, retries)
        self.backoff_base = backoff_base
        self.breaker = breaker or CircuitBreaker()
        self.enabled = enabled
        self.validate = validate
        self._transport = transport
        self._sleep = sleep
        self._inflight: dict[str, asyncio.Future[FetchResult]] = {}
        # (unix time, ok) for every network attempt, for the admin page's error rate.
        self.outcomes: deque[tuple[float, bool]] = deque(maxlen=1000)
        self.last_call_at: float | None = None

    # ------------------------------------------------------------------ public
    async def get_json(self, path: str, params: dict[str, Any] | None = None, *, ttl: timedelta,
                       cost: int = 1) -> FetchResult:
        """Fetch JSON at `path` with `params`, honouring cache TTL and falling back to stale data."""
        return await self._fetch(path, params, ttl, text=False, cost=cost)

    async def get_text(self, path: str, params: dict[str, Any] | None = None, *, ttl: timedelta) -> FetchResult:
        """Like get_json but returns the raw body (RSS/XML/CSV). `path` may be an absolute URL."""
        return await self._fetch(path, params, ttl, text=True)

    def error_rate(self, window: float = 3600.0) -> tuple[float | None, int]:
        """(share of failed attempts, attempts) over the last `window` seconds."""
        cutoff = time.time() - window
        recent = [ok for t, ok in self.outcomes if t >= cutoff]
        if not recent:
            return None, 0
        return 1 - sum(recent) / len(recent), len(recent)

    @property
    def usable(self) -> bool:
        """Configured and not refused by an open breaker (a cheap pre-check for fallback chains)."""
        return self.enabled and self.breaker.peek()

    # ----------------------------------------------------------------- private
    async def _fetch(self, path: str, params: dict[str, Any] | None, ttl: timedelta, *, text: bool,
                     cost: int = 1) -> FetchResult:
        """Shared entry point. Concurrent identical requests share one network call (in-flight dedupe)."""
        url = path if path.startswith(("http://", "https://")) else f"{self.base_url}/{path.lstrip('/')}"
        key = cache_key(self.provider, url, params)
        if key in self._inflight:
            return await asyncio.shield(self._inflight[key])
        fut: asyncio.Future[FetchResult] = asyncio.get_running_loop().create_future()
        self._inflight[key] = fut
        try:
            result = await self._get(url, key, params or {}, ttl, text, cost)
            fut.set_result(result)
            return result
        except BaseException as exc:
            fut.set_exception(exc)
            fut.exception()  # mark retrieved so asyncio doesn't warn when nobody else awaited
            raise
        finally:
            self._inflight.pop(key, None)

    def _redact(self, message: str) -> str:
        """Replace every credential value (query-string keys and auth headers) with '***'."""
        for secret in self._secrets:
            if len(secret) >= 4:
                message = message.replace(secret, "***")
        return message

    async def _get(self, url: str, key: str, params: dict[str, Any], ttl: timedelta, text: bool,
                   cost: int = 1) -> FetchResult:
        decode = (lambda p: p) if text else json.loads
        async with self.sessions() as s:
            row = await s.scalar(select(ApiCache).where(ApiCache.cache_key == key))
            if row is not None and row.expires_at > utcnow():
                return FetchResult(decode(row.payload), from_cache=True)

            try:
                if not self.enabled:
                    raise ProviderUnavailable(f"{self.provider}: no API key configured or disabled")
                if not self.breaker.allow():
                    raise ProviderUnavailable(f"{self.provider}: circuit open (recent failures)")
                data, remaining = await self._call_with_retries(s, url, params, text, cost)
            except (ProviderUnavailable, RateLimited, httpx.HTTPError, ValueError, _Transient) as exc:
                # httpx messages embed the full URL, which carries query-string keys: redact first.
                message = self._redact(str(exc))
                if self.enabled:
                    await self._record_error(s, message)
                    log.warning("%s call failed (%s); %s", self.provider, message,
                                "serving stale cache" if row is not None and ALLOW_STALE.get()
                                else "no fallback from cache")
                if row is not None and ALLOW_STALE.get():
                    return FetchResult(decode(row.payload), from_cache=True, stale=True)
                raise ProviderUnavailable(message) from None

            now = utcnow()
            if row is None:
                row = ApiCache(provider=self.provider, cache_key=key, url=url, params=params)
                s.add(row)
            row.payload = data if text else json.dumps(data)
            row.fetched_at = now
            row.expires_at = now + ttl
            await self._record_success(s, remaining)
            await s.commit()
            return FetchResult(data, from_cache=False)

    async def _call_with_retries(self, s: AsyncSession, url: str, params: dict[str, Any],
                                 text: bool, cost: int = 1) -> tuple[Any, int | None]:
        """Up to 1 + retries attempts. Only transient failures are retried; each attempt
        counts against the quota and feeds the breaker and error-rate statistics."""
        attempt = 0
        while True:
            h = await self._check_quota(s, cost)
            await self.limiter.acquire()
            h.calls_in_period += cost  # count only calls that actually go out (some APIs bill >1 credit)
            self.last_call_at = time.time()
            try:
                data, remaining = await self._http_get(url, params, text)
                problem = self.validate(data) if self.validate else None
                if problem:
                    raise ProviderUnavailable(f"{self.provider}: {problem}")
            except _Transient:
                self._note(False)
                if attempt >= self.retries:
                    raise
                delay = self.backoff_base * (2 ** attempt) * (1 + random.uniform(0, 0.25))
                attempt += 1
                await self._sleep(delay)
                continue
            except Exception:
                self._note(False)
                raise
            self._note(True)
            return data, remaining

    def _note(self, ok: bool) -> None:
        """Feed one attempt's outcome to the breaker and the error-rate window."""
        self.outcomes.append((time.time(), ok))
        if ok:
            self.breaker.record_success()
        else:
            self.breaker.record_failure()

    async def _http_get(self, url: str, params: dict[str, Any], text: bool = False) -> tuple[Any, int | None]:
        """One GET. Timeouts, connection errors and 5xx raise `_Transient`; 429 is a hard failure."""
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, headers=self.headers, transport=self._transport, follow_redirects=True
            ) as client:
                # httpx replaces a URL's own query string when `params` is given, so pass None if empty.
                merged = {**params, **self.auth_params}
                resp = await client.get(url, params=merged or None)
        except httpx.TransportError as exc:
            raise _Transient(f"{type(exc).__name__}: {exc}") from exc
        if resp.status_code == 429:
            raise ProviderUnavailable("HTTP 429 rate limited by provider")
        if resp.status_code >= 500:
            raise _Transient(f"HTTP {resp.status_code} from {self.provider}")
        resp.raise_for_status()
        # api-sports: x-ratelimit-requests-remaining; The Odds API: x-requests-remaining (credits).
        remaining = resp.headers.get("x-ratelimit-requests-remaining") or resp.headers.get("x-requests-remaining")
        body = resp.text if text else resp.json()
        return body, int(remaining) if remaining and remaining.isdigit() else None

    async def health_row(self, s: AsyncSession) -> ProviderHealth:
        """Load (or create) the provider's health row, resetting the counter when a new period starts."""
        h = await s.get(ProviderHealth, self.provider)
        if h is None:
            h = ProviderHealth(provider=self.provider, calls_in_period=0)
            s.add(h)
        start = self.quota.period_start(utcnow()) if self.quota else utcnow().date()
        if h.period_start != start:
            h.period_start, h.calls_in_period = start, 0
        return h

    async def _check_quota(self, s: AsyncSession, cost: int = 1) -> ProviderHealth:
        """Refuse the call once the period's quota is used up (counter persisted across restarts)."""
        h = await self.health_row(s)
        if self.quota is not None and h.calls_in_period + cost > self.quota.limit:
            raise ProviderUnavailable(f"{self.quota.period}ly quota of {self.quota.limit} calls exhausted")
        return h

    async def _record_success(self, s: AsyncSession, remaining: int | None) -> None:
        """Mark the provider healthy; trust the provider's own remaining-calls header if sent."""
        h = await self.health_row(s)
        h.last_success_at = utcnow()
        if remaining is not None and self.quota is not None:
            h.calls_in_period = max(h.calls_in_period, self.quota.limit - remaining)

    async def _record_error(self, s: AsyncSession, message: str) -> None:
        """Persist the last (already redacted) error so the admin page can show it."""
        h = await self.health_row(s)
        h.last_error_at = utcnow()
        h.last_error = message[:400]
        await s.commit()
