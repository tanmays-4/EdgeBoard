"""Loads config/odds.toml."""

from __future__ import annotations

import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Any

PATH = Path(__file__).resolve().parents[2] / "config" / "odds.toml"


@lru_cache
def odds_config(path: Path = PATH) -> dict[str, Any]:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    raw["the_odds_api"]["sports"] = {str(k): v for k, v in raw["the_odds_api"].get("sports", {}).items()}
    return raw
