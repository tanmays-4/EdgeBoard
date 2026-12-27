"""Health (lightweight, used by the UI banners) and admin status (providers, quotas, jobs).

Neither endpoint ever includes key values: only whether a key is configured.
Error messages shown here were redacted by the fetcher before being stored.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.identity import require_admin
from app.api.realtime import hub
from app.core.config import get_settings
from app.core.db import get_session
from app.core.providers_config import providers_config
from app.core.time import as_aware_utc, utcnow
from app.data.providers.base import SPORTS
from app.data.registry import get_registry
from app.data.schema import ProviderHealth
from app.jobs.tracker import STATS

router = APIRouter(prefix="/api", tags=["health"])


def _iso(dt: datetime | None) -> str | None:
    return as_aware_utc(dt).isoformat() if dt else None


def _ts(t: float | None) -> str | None:
    return datetime.fromtimestamp(t, UTC).isoformat() if t else None


@router.get("/health")
async def health() -> dict:
    """Which provider serves each sport and whether it is demo data."""
    settings = get_settings()
    return {
        "status": "ok",
        "time": as_aware_utc(utcnow()).isoformat(),
        "demo_mode": settings.demo_mode,
        "websocket_clients": hub.count,
        "sports": [vars(i) for i in get_registry().info()],
    }


@router.get("/admin/status", dependencies=[Depends(require_admin)])
async def admin_status(request: Request, s: AsyncSession = Depends(get_session)) -> dict:
    """Provider status (breaker, error rate, quota), fallback chains, and every job's last run."""
    reg = get_registry()
    cfg = providers_config()
    rows = {h.provider: h for h in (await s.scalars(select(ProviderHealth))).all()}
    now = utcnow()

    providers = []
    for name, f in reg.fetchers.items():
        pc = cfg.provider(name)
        h = rows.get(name)
        err_rate, attempts = f.error_rate()
        used = h.calls_in_period if h and f.quota and h.period_start == f.quota.period_start(now) else 0
        if not f.enabled:
            status = "not configured" if pc.enabled else "disabled"
        elif f.breaker.state != "closed":
            status = "down"
        elif err_rate is not None and err_rate > 0.2:
            status = "degraded"
        else:
            status = "up"
        providers.append({
            "provider": name,
            "status": status,
            "configured": f.enabled,
            "key_env": pc.key_env,
            "breaker": {"state": f.breaker.state, "consecutive_failures": f.breaker.failures,
                        "trips": f.breaker.trips, "open_until": _ts(f.breaker.open_until)},
            "error_rate_1h": None if err_rate is None else round(err_rate, 3),
            "attempts_1h": attempts,
            "rate_per_minute": pc.rate_per_minute,
            "quota": None if not f.quota else {
                "period": f.quota.period, "limit": f.quota.limit, "used": used,
                "remaining": max(0, f.quota.limit - used), "resets_at": _iso(f.quota.period_end(now)),
                "reserve": round(cfg.budget.reserve_fraction * f.quota.limit),
            },
            "last_call_at": _ts(f.last_call_at),
            "last_success_at": _iso(h.last_success_at) if h else None,
            "last_error_at": _iso(h.last_error_at) if h else None,
            "last_error": h.last_error if h else None,
        })

    scheduler = getattr(request.app.state, "scheduler", None)
    jobs = []
    from app.core.providers_config import JobConf

    all_jobs = {**cfg.jobs, "model_refit": JobConf(interval_seconds=86400, share=0),
                "parlays_build": JobConf(interval_seconds=7 * 86400, share=0),
                "calibration": JobConf(interval_seconds=7 * 86400, share=0)}
    for job_id, jc in all_jobs.items():
        st = STATS.get(job_id)
        sj = scheduler.get_job(job_id) if scheduler else None
        budgets = [
            {"provider": b.provider, "effective_interval": None if b.exhausted else round(b.effective_interval, 1),
             "exhausted": b.exhausted, "permitted": b.permitted, "throttled": b.throttled,
             "last_permitted": _iso(b.last_permitted)}
            for (j, _), b in reg.budget.states.items() if j == job_id
        ]
        jobs.append({
            "job": job_id,
            "interval_seconds": jc.interval_seconds,
            "next_run": sj.next_run_time.isoformat() if sj and sj.next_run_time else None,
            "runs": st.runs if st else 0,
            "failures": st.failures if st else 0,
            "last_start": _iso(st.last_start) if st else None,
            "last_duration_ms": round(st.last_duration_ms, 1) if st and st.last_duration_ms is not None else None,
            "last_result": st.last_result if st else None,
            "last_error": st.last_error if st else None,
            "budget": budgets,
        })

    chains = {
        sport: {
            "demo": reg.demo_active(sport),
            "serving": reg.primary_name(sport),
            **{role: list(getattr(cfg.sports[sport], role)) for role in ("fixtures", "live", "centre")},
        }
        for sport in SPORTS if sport in cfg.sports
    }
    return {
        "time": as_aware_utc(now).isoformat(),
        "demo_mode": get_settings().demo_mode,
        "scheduler_running": bool(scheduler and scheduler.running),
        "websocket_clients": hub.count,
        "providers": providers,
        "chains": chains,
        "news": cfg.news,
        "jobs": jobs,
    }
