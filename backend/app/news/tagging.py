"""Rule-based article tags: injury, suspension, lineup, transfer, manager, other.

Keyword patterns live in config/news.toml so they can be tuned without code
changes. Tags are multi-label (an article about a manager reacting to an injury
gets both); `primary_tag` picks the most decision-relevant one for display.
"""

from __future__ import annotations

import re
from functools import lru_cache

from app.news.config import news_config

TAG_ORDER = ("injury", "suspension", "lineup", "transfer", "manager")


@lru_cache
def _patterns() -> dict[str, re.Pattern[str]]:
    """One compiled alternation per tag, anchored on word boundaries."""
    cfg = news_config()
    return {
        tag: re.compile(r"\b(?:" + "|".join(cfg.tags.get(tag, [])) + r")\b", re.IGNORECASE)
        for tag in TAG_ORDER
        if cfg.tags.get(tag)
    }


def classify(title: str, summary: str = "") -> list[str]:
    """All matching tags in priority order, or ['other']."""
    text = f"{title}. {summary}"
    tags = [t for t, rx in _patterns().items() if rx.search(text)]
    return tags or ["other"]
