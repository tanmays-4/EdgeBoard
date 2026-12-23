"""Records every scheduled job run (timing, outcome) for the admin page."""

from __future__ import annotations

import functools
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from app.core.time import utcnow

log = logging.getLogger(__name__)


@dataclass
class JobStats:
    job: str
    runs: int = 0
    failures: int = 0
    last_start: datetime | None = None
    last_end: datetime | None = None
    last_duration_ms: float | None = None
    last_error: str | None = None
    last_result: str | None = None


STATS: dict[str, JobStats] = {}


def tracked(job: str) -> Callable[[Callable[..., Awaitable[str | None]]], Callable[..., Awaitable[None]]]:
    """Decorator: time the job, count runs/failures, keep its one-line result summary.

    Exceptions are logged and recorded, never propagated, so one bad run cannot
    stop the scheduler from running the job again.
    """
    def wrap(fn: Callable[..., Awaitable[str | None]]) -> Callable[..., Awaitable[None]]:
        @functools.wraps(fn)
        async def run(*args, **kwargs) -> None:
            st = STATS.setdefault(job, JobStats(job))
            st.runs += 1
            st.last_start = utcnow()
            t0 = time.perf_counter()
            try:
                st.last_result = await fn(*args, **kwargs)
                st.last_error = None
            except Exception as exc:  # noqa: BLE001
                st.failures += 1
                st.last_error = f"{type(exc).__name__}: {exc}"[:300]
                log.exception("job %s failed", job)
            finally:
                st.last_end = utcnow()
                st.last_duration_ms = (time.perf_counter() - t0) * 1000
        return run
    return wrap
