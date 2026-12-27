"""Application settings.

All secrets (API keys) are read from environment variables or a `.env` file via
pydantic-settings. Nothing is hard-coded. A missing key is not an error: the
matching provider simply reports itself as unavailable and the app degrades
gracefully (cached data, or the synthetic demo provider when DEMO_MODE allows).
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed view over the process environment / `.env` file."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- general -----------------------------------------------------------
    app_env: Literal["dev", "prod", "test"] = "dev"
    log_level: str = "INFO"
    # SQLite by default; any SQLAlchemy async URL works (e.g. postgresql+asyncpg://...).
    database_url: str = "sqlite+aiosqlite:///./data/edgeboard.db"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    # Timezone used by scheduled jobs (e.g. the Friday 18:00 parlay build).
    scheduler_timezone: str = "Asia/Kolkata"
    # Disable background jobs (useful in tests and one-off scripts).
    enable_scheduler: bool = True

    # --- demo / degradation --------------------------------------------------
    # auto: use the synthetic demo provider for a sport only when its real key is missing.
    # on:   always use demo data.   off: never use demo data (empty lists when keys missing).
    demo_mode: Literal["auto", "on", "off"] = "auto"

    # --- API keys (all optional) ---------------------------------------------
    api_football_key: SecretStr | None = None
    # API-Basketball shares the api-sports.io account; falls back to the football key.
    api_basketball_key: SecretStr | None = None
    # balldontlie.io: official NBA API, used as the basketball fallback.
    balldontlie_api_key: SecretStr | None = None
    odds_api_key: SecretStr | None = None
    cricapi_key: SecretStr | None = None

    # --- admin ----------------------------------------------------------------
    # When set, /api/admin/* and the global "build parlays now" action need the header
    # X-Admin-Token with this value. Unset: open (fine for a single-user local setup).
    admin_token: SecretStr | None = None
    # Wallets whose browser has not been seen for this many days are skipped by the agent.
    wallet_active_days: int = 14

    # --- date window ----------------------------------------------------------
    # Days around "today" kept in sync for the date strip (yesterday .. +7).
    # Provider limits, fallback order and job cadence live in config/providers.yaml.
    sync_days_back: int = 1
    sync_days_ahead: int = 7

    @field_validator(
        "api_football_key", "api_basketball_key", "balldontlie_api_key", "odds_api_key", "cricapi_key", "admin_token",
        mode="before",
    )
    @classmethod
    def _blank_is_none(cls, v: object) -> object:
        """Treat empty strings from `.env.example` copies as 'no key'."""
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @property
    def basketball_key(self) -> SecretStr | None:
        """API-Basketball key, defaulting to the shared api-sports football key."""
        return self.api_basketball_key or self.api_football_key


@lru_cache
def get_settings() -> Settings:
    """Process-wide cached settings instance."""
    return Settings()
