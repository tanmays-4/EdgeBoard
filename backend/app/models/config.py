"""Loads config/models.toml (league mapping, Elo / Dixon-Coles defaults and search grids)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


@dataclass(frozen=True)
class EloConf:
    k: float = 20.0
    home_advantage: float = 65.0
    season_regression: float = 0.8
    initial: float = 1500.0
    promoted_rating: float = 1420.0
    grid_k: tuple[float, ...] = (20.0,)
    grid_home: tuple[float, ...] = (65.0,)


@dataclass(frozen=True)
class DCConf:
    xi: float = 0.0019
    xg_weight: float = 0.6
    l2: float = 0.05
    max_goals: int = 10
    train_days: int = 1100
    bootstrap: int = 200
    sigma_samples: int = 100
    grid_xi: tuple[float, ...] = (0.0019,)
    grid_xg_weight: tuple[float, ...] = (0.6,)


@dataclass(frozen=True)
class ModelsConfig:
    leagues: dict[str, str] = field(default_factory=dict)
    understat: dict[str, str] = field(default_factory=dict)
    elo: EloConf = EloConf()
    dc: DCConf = DCConf()
    dc_weight: float = 0.6
    refit_cron: str = "30 3 * * *"

    def league_for(self, provider_league_id: str) -> str | None:
        """football-data division code for a provider competition id (e.g. '39' -> 'E0')."""
        return self.leagues.get(str(provider_league_id))


def _tuples(d: dict) -> dict:
    return {k: tuple(v) if isinstance(v, list) else v for k, v in d.items()}


@lru_cache
def models_config(path: Path = CONFIG_DIR / "models.toml") -> ModelsConfig:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return ModelsConfig(
        leagues={str(k): v for k, v in raw.get("leagues", {}).items()},
        understat=raw.get("understat", {}),
        elo=EloConf(**_tuples(raw.get("elo", {}))),
        dc=DCConf(**_tuples(raw.get("dixon_coles", {}))),
        dc_weight=float(raw.get("blend", {}).get("dc_weight", 0.6)),
        refit_cron=raw.get("schedule", {}).get("refit_cron", "30 3 * * *"),
    )


@lru_cache
def team_aliases(path: Path = CONFIG_DIR / "team_names.toml") -> dict[str, list[str]]:
    """football-data name -> other spellings."""
    return tomllib.loads(path.read_text(encoding="utf-8"))
