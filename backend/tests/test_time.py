from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.core.time import local_day_bounds_utc, safe_zone, utc_dates_overlapping


def test_ist_day_maps_to_two_utc_dates():
    start, end = local_day_bounds_utc(date(2026, 12, 5), ZoneInfo("Asia/Kolkata"))
    assert start == datetime(2026, 12, 4, 18, 30)
    assert end == datetime(2026, 12, 5, 18, 30)
    assert utc_dates_overlapping(start, end) == [date(2026, 12, 4), date(2026, 12, 5)]


def test_utc_day_maps_to_one_date():
    start, end = local_day_bounds_utc(date(2026, 12, 5), ZoneInfo("UTC"))
    assert utc_dates_overlapping(start, end) == [date(2026, 12, 5)]


def test_bad_zone_falls_back():
    assert safe_zone("Not/AZone").key == "UTC"
