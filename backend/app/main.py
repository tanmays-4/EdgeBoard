"""EdgeBoard FastAPI application entry point.

Run locally:  uvicorn app.main:app --reload   (from the backend/ folder)
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import centre, health, leagues, matches, picks, predictions, realtime, wallet
from app.core.config import get_settings
from app.core.db import create_all, init_engine
from app.core.logging import setup_logging
from app.jobs.scheduler import (
    build_scheduler,
    ensure_models,
    fixtures_sync_job,
    live_poll_job,
    news_job,
    odds_prematch_job,
)

log = logging.getLogger("edgeboard")


async def _warm_start() -> None:
    """Initial fixtures pull, one live tick and a news pass, so the first page load has data."""
    await fixtures_sync_job()
    await live_poll_job()
    try:
        await ensure_models()
        await odds_prematch_job()
    except Exception:  # noqa: BLE001 - the app must start even if model fitting fails
        log.exception("initial model fit / odds pass failed")
    await news_job()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Create tables, start background jobs, and stop them on shutdown."""
    settings = get_settings()
    setup_logging(settings.log_level)
    init_engine()
    await create_all()
    scheduler = None
    warm: asyncio.Task | None = None
    if settings.enable_scheduler:
        scheduler = build_scheduler()
        scheduler.start()
        app.state.scheduler = scheduler
        warm = asyncio.create_task(_warm_start())
    log.info("EdgeBoard API started (demo_mode=%s)", settings.demo_mode)
    try:
        yield
    finally:
        if warm and not warm.done():
            warm.cancel()
        if scheduler:
            scheduler.shutdown(wait=False)


def create_app() -> FastAPI:
    """Application factory (tests build their own instance)."""
    settings = get_settings()
    app = FastAPI(
        title="EdgeBoard API",
        version="0.1.0",
        description="Live scores and statistical match predictions. Paper trading only: "
                    "no real-money betting, no betting-account integration.",
        lifespan=lifespan,
    )
    app.state.scheduler = None
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    app.include_router(matches.router)
    app.include_router(centre.router)
    app.include_router(predictions.router)
    app.include_router(picks.router)
    app.include_router(wallet.router)
    app.include_router(leagues.router)
    app.include_router(realtime.router)
    return app


app = create_app()
