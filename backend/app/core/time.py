"""Time helpers. Internally everything is naive UTC; conversion happens at the edges."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def utcnow() -> datetime:
    """Current UTC time as a naive datetime (the storage convention)."""
    return datetime.now(UTC).replace(tzinfo=None)


def to_naive_utc(dt: datetime) -> datetime:
    """Convert any datetime to naive UTC; naive inputs are assumed to be UTC already."""
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(UTC).replace(tzinfo=None)


def as_aware_utc(dt: datetime) -> datetime:
    """Attach UTC tzinfo to a stored naive-UTC datetime for serialisation."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def safe_zone(tz: str | None, default: str = "UTC") -> ZoneInfo:
    """Resolve an IANA zone name, falling back to `default` on bad input."""
    try:
        return ZoneInfo(tz or default)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(default)


def local_day_bounds_utc(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """UTC [start, end) interval covering calendar `day` in timezone `tz`.

    A user in IST asking for "5 Dec" wants 4 Dec 18:30 UTC .. 5 Dec 18:30 UTC,
    so the provider must be queried for both UTC dates that overlap it.
    """
    start_local = datetime.combine(day, time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    return to_naive_utc(start_local), to_naive_utc(end_local)


def utc_dates_overlapping(start: datetime, end: datetime) -> list[date]:
    """All UTC calendar dates touched by the half-open interval [start, end)."""
    days: list[date] = []
    d = start.date()
    last = (end - timedelta(microseconds=1)).date()
    while d <= last:
        days.append(d)
        d += timedelta(days=1)
    return days
