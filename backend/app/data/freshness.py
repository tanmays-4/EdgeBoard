"""Cache/refresh lifetimes shared by providers and the persistence layer."""

from __future__ import annotations

from datetime import timedelta

from app.core.time import utcnow
from app.data.schema import Match


def centre_ttl(m: Match) -> timedelta:
    """How long stored centre data stays fresh.

    live: 30 s (events every poll) · finished > 4 h ago: 7 days · just finished: 5 min
    · kick-off within 2 h: 10 min (lineups appear ~60 min before) · otherwise 6 h.
    """
    now = utcnow()
    if m.state == "live":
        return timedelta(seconds=30)
    if m.state == "post":
        return timedelta(days=7) if now - m.kickoff_utc > timedelta(hours=4) else timedelta(minutes=5)
    if m.kickoff_utc - now < timedelta(hours=2):
        return timedelta(minutes=10)
    return timedelta(hours=6)
