"""Typed loader for config/providers.yaml (provider limits, fallback chains, job cadence)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "providers.yaml"


class Quota(BaseModel):
    period: Literal["day", "month"]
    limit: int


class Breaker(BaseModel):
    failure_threshold: int = 5
    cooldown_seconds: float = 60
    max_cooldown_seconds: float = 900


class Defaults(BaseModel):
    timeout_seconds: float = 15
    retries: int = 2
    backoff_base_seconds: float = 0.5
    breaker: Breaker = Breaker()


class ProviderConf(BaseModel):
    enabled: bool = True
    key_env: str | None = None
    rate_per_minute: int = 30
    quota: Quota | None = None
    timeout_seconds: float | None = None
    retries: int | None = None
    backoff_base_seconds: float | None = None
    breaker: Breaker | None = None


class SportChains(BaseModel):
    fixtures: list[str] = []
    live: list[str] = []
    centre: list[str] = []


class JobConf(BaseModel):
    interval_seconds: float
    share: float = 1.0


class Budget(BaseModel):
    reserve_fraction: float = Field(0.15, ge=0, lt=1)


class ProvidersConfig(BaseModel):
    providers: dict[str, ProviderConf]
    defaults: Defaults = Defaults()
    sports: dict[str, SportChains]
    news: list[str] = ["rss"]
    jobs: dict[str, JobConf]
    budget: Budget = Budget()

    def provider(self, name: str) -> ProviderConf:
        """Provider settings with defaults filled in."""
        p = self.providers.get(name, ProviderConf())
        d = self.defaults
        return p.model_copy(update={
            "timeout_seconds": p.timeout_seconds or d.timeout_seconds,
            "retries": d.retries if p.retries is None else p.retries,
            "backoff_base_seconds": p.backoff_base_seconds or d.backoff_base_seconds,
            "breaker": p.breaker or d.breaker,
        })

    def job(self, name: str) -> JobConf:
        return self.jobs[name]


@lru_cache
def providers_config(path: Path = CONFIG_PATH) -> ProvidersConfig:
    """Parse and validate providers.yaml once per process; unknown chain entries are an error."""
    cfg = ProvidersConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    for sport, chains in cfg.sports.items():
        for role in ("fixtures", "live", "centre"):
            for name in getattr(chains, role):
                if name not in cfg.providers:
                    raise ValueError(f"providers.yaml: {sport}.{role} lists unknown provider '{name}'")
    return cfg
