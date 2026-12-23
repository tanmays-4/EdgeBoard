"""Loads config/news.toml (feeds, aliases, tag keywords) once per process."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "news.toml"


@dataclass(frozen=True)
class Feed:
    name: str
    url: str


@dataclass(frozen=True)
class NewsConfig:
    feeds: dict[str, list[Feed]] = field(default_factory=dict)
    google_news_enabled: bool = True
    google_news_url: str = ""
    max_teams_per_run: int = 30
    aliases: dict[str, list[str]] = field(default_factory=dict)
    stop_aliases: list[str] = field(default_factory=list)
    tags: dict[str, list[str]] = field(default_factory=dict)


@lru_cache
def news_config(path: Path = CONFIG_PATH) -> NewsConfig:
    """Parse the TOML file into a typed config (cached)."""
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    g = raw.get("google_news", {})
    return NewsConfig(
        feeds={sport: [Feed(**f) for f in feeds] for sport, feeds in raw.get("feeds", {}).items()},
        google_news_enabled=bool(g.get("enabled", True)),
        google_news_url=g.get("url", ""),
        max_teams_per_run=int(g.get("max_teams_per_run", 30)),
        aliases=raw.get("aliases", {}),
        stop_aliases=raw.get("matching", {}).get("stop_aliases", []),
        tags=raw.get("tags", {}),
    )
