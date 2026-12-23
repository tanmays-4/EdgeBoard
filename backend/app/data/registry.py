"""Provider registry: builds every adapter from providers.yaml + .env and runs fallback chains.

For each sport and role (fixtures, live, centre) providers are tried in the order
given in providers.yaml. A provider is skipped when it is disabled or has no key,
when its circuit breaker is open, or (for scheduled jobs) when the budget manager
says the job must wait. ProviderUnavailable moves on to the next one. Only the last
provider in a chain may answer with stale cache.

Demo data is never mixed into a real chain: a sport uses the demo provider only
when DEMO_MODE=on, or DEMO_MODE=auto and none of its real providers has a key.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal, TypeVar

from app.core.config import Settings
from app.core.db import session_factory
from app.core.providers_config import ProvidersConfig, providers_config
from app.data.budget import BudgetManager
from app.data.http import ALLOW_STALE, CachedFetcher, CircuitBreaker, ProviderUnavailable, QuotaPolicy
from app.data.providers import api_basketball, api_football, balldontlie, cricapi
from app.data.providers.base import SPORTS, OddsProvider, Provider, Sport, SportsDataProvider
from app.data.providers.demo import DemoProvider
from app.odds import polymarket, the_odds_api
from app.odds.demo_odds import DemoOddsProvider
from app.data.schema import Match

Role = Literal["fixtures", "live", "centre"]
T = TypeVar("T")


class Throttled(ProviderUnavailable):
    """Every provider in the chain was skipped by the budget manager (try again later)."""


@dataclass
class ProviderInfo:
    """What /api/health reports for one sport."""

    sport: Sport
    provider: str
    configured: bool
    demo: bool


class ProviderRegistry:
    """All adapters, their fetchers, the budget manager and the per-sport chains."""

    def __init__(self, settings: Settings, cfg: ProvidersConfig | None = None) -> None:
        self.settings = settings
        self.cfg = cfg or providers_config()
        self.budget = BudgetManager(self.cfg)
        self.last_used: dict[tuple[str, str], str] = {}
        sessions = session_factory()
        fk, bk = settings.api_football_key, settings.basketball_key
        ua = {"User-Agent": "EdgeBoard/0.1 (educational sports data app)"}

        def fetcher(name: str, base: str, *, key=None, headers=None, auth_params=None, validate=None) -> CachedFetcher:
            pc = self.cfg.provider(name)
            b = pc.breaker
            needs_key = pc.key_env is not None
            return CachedFetcher(
                name, base, sessions, headers={**ua, **(headers or {})}, auth_params=auth_params,
                per_minute=pc.rate_per_minute,
                quota=QuotaPolicy(pc.quota.period, pc.quota.limit) if pc.quota else None,
                timeout=pc.timeout_seconds, retries=pc.retries, backoff_base=pc.backoff_base_seconds,
                breaker=CircuitBreaker(b.failure_threshold, b.cooldown_seconds, b.max_cooldown_seconds),
                enabled=pc.enabled and (key is not None or not needs_key), validate=validate,
            )

        secret = lambda k: k.get_secret_value() if k else None  # noqa: E731
        self.fetchers: dict[str, CachedFetcher] = {
            "api-football": fetcher("api-football", api_football.BASE_URL, key=fk,
                                    headers={"x-apisports-key": secret(fk)} if fk else None,
                                    validate=api_football.api_sports_errors),
            "api-basketball": fetcher("api-basketball", api_basketball.BASE_URL, key=bk,
                                      headers={"x-apisports-key": secret(bk)} if bk else None,
                                      validate=api_football.api_sports_errors),
            "balldontlie": fetcher("balldontlie", balldontlie.BASE_URL, key=settings.balldontlie_api_key,
                                   headers={"Authorization": secret(settings.balldontlie_api_key)}
                                   if settings.balldontlie_api_key else None,
                                   validate=balldontlie.bdl_errors),
            "cricapi": fetcher("cricapi", cricapi.BASE_URL, key=settings.cricapi_key,
                               auth_params={"apikey": secret(settings.cricapi_key)} if settings.cricapi_key else None,
                               validate=cricapi.cricapi_errors),
            "the-odds-api": fetcher("the-odds-api", the_odds_api.BASE_URL, key=settings.odds_api_key,
                                    auth_params={"apiKey": secret(settings.odds_api_key)} if settings.odds_api_key else None),
            "polymarket": fetcher("polymarket", polymarket.BASE_URL),
            "football-data": fetcher("football-data", ""),
            "understat": fetcher("understat", ""),
            "rss": fetcher("rss", ""),
            "google-news": fetcher("google-news", ""),
        }
        self.adapters: dict[str, SportsDataProvider] = {
            "api-football": api_football.ApiFootballProvider(self.fetchers["api-football"]),
            "api-basketball": api_basketball.ApiBasketballProvider(self.fetchers["api-basketball"]),
            "balldontlie": balldontlie.BallDontLieProvider(self.fetchers["balldontlie"]),
            "cricapi": cricapi.CricApiProvider(self.fetchers["cricapi"]),
        }
        self.demo: dict[Sport, DemoProvider] = {s: DemoProvider(s) for s in SPORTS}
        self.odds: dict[Sport, list[OddsProvider]] = {
            s: [the_odds_api.TheOddsApiProvider(self.fetchers["the-odds-api"], s),
                polymarket.PolymarketProvider(self.fetchers["polymarket"], s)] for s in SPORTS
        }
        self.demo_odds = DemoOddsProvider()

        from app.news.providers import RssNewsProvider

        self.news = RssNewsProvider(self.fetchers["rss"], self.fetchers["google-news"])

    # ------------------------------------------------------------------ chains
    def _names(self, sport: Sport, role: Role) -> list[str]:
        chains = self.cfg.sports.get(sport)
        return list(getattr(chains, role)) if chains else []

    def demo_active(self, sport: Sport) -> bool:
        """Is this sport served by the demo provider?"""
        mode = self.settings.demo_mode
        if mode == "on":
            return True
        if mode == "off":
            return False
        names = set(self._names(sport, "fixtures")) | set(self._names(sport, "live"))
        return not any(self.adapters[n].available for n in names if n in self.adapters)

    def chain(self, sport: Sport, role: Role) -> list[Provider]:
        """Configured providers for a sport/role in fallback order (demo alone when demo is active)."""
        if self.demo_active(sport):
            return [self.demo[sport]] if role != "centre" or self.demo[sport].capabilities else []
        return [self.adapters[n] for n in self._names(sport, role) if n in self.adapters and self.adapters[n].available]

    def primary_name(self, sport: Sport) -> str:
        """Provider that most recently served this sport's fixtures (or the first configured)."""
        if self.demo_active(sport):
            return "demo"
        chain = self.chain(sport, "fixtures")
        return self.last_used.get((sport, "fixtures"), chain[0].name if chain else "none")

    async def run(self, sport: Sport, role: Role, op: Callable[[Provider], Awaitable[T]], *,
                  job: str | None = None, calls_per_run: float = 1.0,
                  only: Callable[[Provider], bool] | None = None) -> tuple[T, Provider]:
        """Call `op` on each provider in the chain until one succeeds.

        `job` makes the call subject to the budget manager (scheduled work only).
        `only` filters providers (e.g. those that know a given match's id).
        """
        providers = [p for p in self.chain(sport, role) if only is None or only(p)]
        errors: list[str] = []
        throttled = 0
        for i, p in enumerate(providers):
            if not p.usable:
                errors.append(f"{p.name}: circuit open")
                continue
            if job and p.fetcher is not None and not await self.budget.permit(p.fetcher, job, calls_per_run):
                throttled += 1
                errors.append(f"{p.name}: throttled by budget")
                continue
            token = ALLOW_STALE.set(i == len(providers) - 1)
            try:
                result = await op(p)
            except ProviderUnavailable as exc:
                errors.append(f"{p.name}: {exc}")
                continue
            finally:
                ALLOW_STALE.reset(token)
            self.last_used[(sport, role)] = p.name
            return result, p
        if providers and throttled == len(providers):
            raise Throttled("; ".join(errors))
        raise ProviderUnavailable("; ".join(errors) or f"no {role} provider configured for {sport}")

    def odds_sources(self, sport: Sport) -> list[OddsProvider]:
        """Odds sources for a sport. Unlike fixtures these are complementary, not a fallback
        chain: bookmakers give prices, Polymarket an extra probability. Demo sports get demo odds."""
        if self.demo_active(sport):
            return [self.demo_odds]
        return [p for p in self.odds[sport] if p.available]

    # --------------------------------------------------------------- per match
    def origin(self, m: Match) -> Provider | None:
        """The adapter that created this match (its team/competition ids belong to it)."""
        if m.is_demo:
            return self.demo[m.sport]  # type: ignore[index]
        return self.adapters.get(m.provider)

    def capabilities(self, m: Match) -> frozenset[str]:
        """Match-centre capabilities available for this match (via its origin provider)."""
        p = self.origin(m)
        if p is None or not p.available:
            return frozenset()
        if not m.is_demo and p.name not in self._names(m.sport, "centre"):  # type: ignore[arg-type]
            return frozenset()
        return getattr(p, "capabilities", frozenset())

    def info(self) -> list[ProviderInfo]:
        """Per-sport summary for the health endpoint and the UI's demo banner."""
        out = []
        for sport in SPORTS:
            names = self._names(sport, "fixtures")
            configured = any(self.adapters[n].available for n in names if n in self.adapters)
            out.append(ProviderInfo(sport, self.primary_name(sport), configured, self.demo_active(sport)))
        return out


_registry: ProviderRegistry | None = None


def get_registry() -> ProviderRegistry:
    """Process-wide registry (created lazily with current settings)."""
    global _registry
    if _registry is None:
        from app.core.config import get_settings

        _registry = ProviderRegistry(get_settings())
    return _registry


def set_registry(registry: ProviderRegistry | None) -> None:
    """Swap the registry (used by tests)."""
    global _registry
    _registry = registry
