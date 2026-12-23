"""Map a provider's team name (e.g. API-Football 'Manchester United') to the name a
league's history uses (football-data.co.uk 'Man United')."""

from __future__ import annotations

from app.data.repository import same_team
from app.models.config import team_aliases
from app.news.text import fold


def resolve(name: str, known: set[str]) -> str | None:
    """The history name for `name`, or None if the team has no history in this league.

    Order: exact -> configured alias -> folded equality -> word-overlap rule shared
    with cross-provider match linking (only when exactly one candidate matches).
    """
    if name in known:
        return name
    f = fold(name)
    for hist, alts in team_aliases().items():
        if hist in known and (f == fold(hist) or any(f == fold(a) for a in alts)):
            return hist
    folded = {fold(k): k for k in known}
    if f in folded:
        return folded[f]
    hits = [k for k in known if same_team(k, name)]
    return hits[0] if len(hits) == 1 else None
