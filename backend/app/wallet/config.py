"""Loads config/wallet.toml (wallet, agent rules, parlay thresholds)."""

from __future__ import annotations

import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Any

PATH = Path(__file__).resolve().parents[2] / "config" / "wallet.toml"


@lru_cache
def wallet_config(path: Path = PATH) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding="utf-8"))
