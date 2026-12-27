"""Shared fixtures: an isolated SQLite file DB per test and clean settings/registry."""

from __future__ import annotations

import pytest

from app.core import config, db
from app.data import registry


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    """Isolate every test from the developer's .env and real API keys."""
    for key in ("API_FOOTBALL_KEY", "API_BASKETBALL_KEY", "BALLDONTLIE_API_KEY", "ODDS_API_KEY", "CRICAPI_KEY",
                "ADMIN_TOKEN"):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("ENABLE_SCHEDULER", "false")
    monkeypatch.setenv("DEMO_MODE", "auto")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/test.db")
    config.get_settings.cache_clear()
    registry.set_registry(None)
    _clear_module_state()
    yield
    config.get_settings.cache_clear()
    registry.set_registry(None)
    _clear_module_state()


def _clear_module_state():
    """In-process caches that would otherwise leak between tests (polling cadence, model caches)."""
    from app.jobs import scheduler
    from app.models import service as models
    from app.odds import service as odds

    odds._last_fetch.clear()
    models._FEATURES.clear()
    models._BOOSTERS.clear()
    models._LOCKS.clear()
    scheduler._events_digest.clear()


@pytest.fixture
async def sessions(_env):
    """Fresh schema in a temp SQLite file; yields the session factory."""
    db.init_engine()
    await db.create_all()
    yield db.session_factory()
    await db.get_engine().dispose()
