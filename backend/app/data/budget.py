"""Request-budget manager: slows scheduled polling so each provider stays within quota.

For a provider with quota L per period, R reserved for on-demand page loads
(reserve_fraction * L) and U calls already used, the background jobs may still
spend  B = L - R - U  calls before the period resets in T seconds.

A job that costs c calls per run and owns share s of that provider's background
budget can run at most  B*s / c  more times, so its interval must be at least

    interval >= T * c / (B * s)

The effective interval is max(configured interval, that bound). Shares are the
`share` values from providers.yaml, normalised over the jobs that actually use the
provider. Providers without a quota (RSS, balldontlie) run at the configured cadence.
The bound assumes continuous running, so it is conservative for jobs that only
call out while matches are live.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from app.core.providers_config import ProvidersConfig
from app.core.time import utcnow
from app.data.http import CachedFetcher


@dataclass
class BudgetState:
    """What the admin page shows for one (job, provider) pair."""

    job: str
    provider: str
    base_interval: float
    effective_interval: float = 0.0
    last_permitted: datetime | None = None
    permitted: int = 0
    throttled: int = 0
    exhausted: bool = False
    reasons: list[str] = field(default_factory=list)


class BudgetManager:
    """Decides whether a scheduled job may call a provider right now."""

    # Scheduler ticks drift by a few hundred ms; allow 5% early so a 30 s job isn't skipped every other tick.
    TOLERANCE = 0.95

    def __init__(self, cfg: ProvidersConfig, clock=utcnow) -> None:
        self.cfg = cfg
        self._clock = clock
        self.states: dict[tuple[str, str], BudgetState] = {}
        self._users: dict[str, set[str]] = defaultdict(set)

    def _share(self, job: str, provider: str) -> float:
        """This job's normalised share of the provider's background budget."""
        users = self._users[provider] | {job}
        total = sum(self.cfg.job(j).share for j in users)
        return self.cfg.job(job).share / total if total else 1.0

    async def effective_interval(self, fetcher: CachedFetcher, job: str, calls_per_run: float = 1.0) -> float | None:
        """Minimum seconds between runs of `job` against this provider; None when the budget is spent."""
        base = self.cfg.job(job).interval_seconds
        if fetcher.quota is None:
            return base
        now = self._clock()
        async with fetcher.sessions() as s:
            used = (await fetcher.health_row(s)).calls_in_period
        reserve = self.cfg.budget.reserve_fraction * fetcher.quota.limit
        background_left = fetcher.quota.limit - reserve - used
        if background_left <= 0:
            return None
        seconds_left = max(1.0, (fetcher.quota.period_end(now) - now).total_seconds())
        bound = seconds_left * calls_per_run / (background_left * self._share(job, fetcher.provider))
        return max(base, bound)

    async def permit(self, fetcher: CachedFetcher, job: str, calls_per_run: float = 1.0) -> bool:
        """True if `job` may call `fetcher`'s provider now; records the decision for the admin page."""
        self._users[fetcher.provider].add(job)
        key = (job, fetcher.provider)
        st = self.states.setdefault(key, BudgetState(job, fetcher.provider, self.cfg.job(job).interval_seconds))
        interval = await self.effective_interval(fetcher, job, calls_per_run)
        now = self._clock()
        if interval is None:
            st.exhausted, st.effective_interval = True, float("inf")
            st.throttled += 1
            return False
        st.exhausted, st.effective_interval = False, interval
        if st.last_permitted and (now - st.last_permitted).total_seconds() < interval * self.TOLERANCE:
            st.throttled += 1
            return False
        st.last_permitted = now
        st.permitted += 1
        return True
