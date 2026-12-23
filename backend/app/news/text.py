"""Text normalisation shared by matching, tagging and deduplication."""

from __future__ import annotations

import html
import re
import unicodedata

_TAG = re.compile(r"<[^>]+>")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def fold(text: str) -> str:
    """Lower-case, strip accents and punctuation: 'Atlético  Madrid!' -> 'atletico madrid'."""
    t = unicodedata.normalize("NFKD", text)
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return _NON_ALNUM.sub(" ", t).strip()


def clean_html(raw: str | None, limit: int = 240) -> str:
    """Strip tags and entities, collapse whitespace, cut at a word boundary with an ellipsis."""
    if not raw:
        return ""
    t = " ".join(html.unescape(_TAG.sub(" ", raw)).split())
    if len(t) <= limit:
        return t
    cut = t[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",.;:") + "…"


def tokens(text: str) -> set[str]:
    """Set of folded words of 3+ letters (short words carry little signal for similarity)."""
    return {w for w in fold(text).split() if len(w) >= 3}


def jaccard(a: set[str], b: set[str]) -> float:
    """|A ∩ B| / |A ∪ B|: 1 for identical word sets, 0 for disjoint ones."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)
