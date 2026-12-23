"""Find which teams an article is about, by name and alias.

Approach: fold the article text to plain lower-case words, then look up every
1..N-word window in an alias -> team_ids dictionary (N = longest alias). That is
O(words x N) per article regardless of how many teams are indexed, and it only
ever matches whole words ("Inter" will not match "international").
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from app.news.config import news_config
from app.news.text import fold

_AFFIXES = {"fc", "afc", "cf", "sc", "fk", "sk", "bk", "cd", "ud", "sad"}


def team_aliases(name: str, short_name: str | None = None) -> set[str]:
    """Folded names a team may appear under: full name, name without club affixes,
    configured aliases, and a short name when it is a real word (not a 3-letter code)."""
    cfg = news_config()
    stop = set(cfg.stop_aliases)
    out = {fold(name)}
    words = fold(name).split()
    trimmed = [w for w in words if w not in _AFFIXES]
    if trimmed and trimmed != words:
        cand = " ".join(trimmed)
        if cand not in stop:
            out.add(cand)
    for alias in cfg.aliases.get(name, []):
        out.add(fold(alias))
    if short_name and len(short_name) > 4 and not short_name.isupper():
        cand = fold(short_name)
        if cand not in stop:
            out.add(cand)
    return {a for a in out if a}


class AliasIndex:
    """alias -> team ids lookup with whole-word n-gram matching."""

    def __init__(self, teams: Iterable[tuple[int, str, str | None]]) -> None:
        self._index: dict[str, set[int]] = defaultdict(set)
        for team_id, name, short in teams:
            for alias in team_aliases(name, short):
                self._index[alias].add(team_id)
        self._max_n = max((len(a.split()) for a in self._index), default=1)

    def __len__(self) -> int:
        return len(self._index)

    def match(self, text: str) -> set[int]:
        """Team ids whose name or alias appears as whole words in `text`."""
        words = fold(text).split()
        found: set[int] = set()
        for n in range(1, self._max_n + 1):
            for i in range(len(words) - n + 1):
                hit = self._index.get(" ".join(words[i : i + n]))
                if hit:
                    found |= hit
        return found
