"""Historical results for fitting and backtesting.

* football-data.co.uk season CSVs: results, shots, opening and closing odds
  (Pinnacle, market average and best price for 1X2, O/U 2.5 and Asian handicap).
* Understat xG, best effort: merged in when the site is reachable, otherwise the
  models fall back to a shot-based xG proxy and then to goals.

CLI:  python -m app.models.history --leagues E0 SP1 --from 2016 --to 2025
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import io
import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.data.http import CachedFetcher, ProviderUnavailable
from app.data.schema import HistMatch
from app.models.team_names import resolve

log = logging.getLogger(__name__)

FD_URL = "https://www.football-data.co.uk/mmz4281/{season}/{league}.csv"
UNDERSTAT_URL = "https://understat.com/league/{slug}/{year}"


def season_code(start_year: int) -> str:
    """2024 -> '2425' (the 2024/25 season)."""
    return f"{start_year % 100:02d}{(start_year + 1) % 100:02d}"


def season_of(d: date) -> str:
    """Season code of a match date (seasons start in July)."""
    return season_code(d.year if d.month >= 7 else d.year - 1)


def _f(row: dict[str, str], key: str) -> float | None:
    v = (row.get(key) or "").strip()
    try:
        x = float(v)
    except ValueError:
        return None
    return x if x > 1.0 else None


def _i(row: dict[str, str], key: str) -> int | None:
    v = (row.get(key) or "").strip()
    return int(float(v)) if v else None


def _triple(row, h, d, a):
    vals = [_f(row, h), _f(row, d), _f(row, a)]
    return vals if all(vals) else None


def _odds(row: dict[str, str], closing: bool) -> dict[str, Any]:
    """Pick the odds columns we use. Closing columns carry a 'C' (e.g. PSCH, AvgC>2.5, AHCh)."""
    c = "C" if closing else ""
    out: dict[str, Any] = {}
    for label, prefix in (("pinnacle", "PS"), ("avg", "Avg"), ("max", "Max"), ("b365", "B365")):
        t = _triple(row, f"{prefix}{c}H", f"{prefix}{c}D", f"{prefix}{c}A")
        if t:
            out[label] = t
    for label, prefix in (("ou25_pinnacle", f"P{c}"), ("ou25_avg", f"Avg{c}"), ("ou25_max", f"Max{c}")):
        o, u = _f(row, f"{prefix}>2.5"), _f(row, f"{prefix}<2.5")
        if o and u:
            out[label] = [o, u]
    line = (row.get(f"AH{c}h") or "").strip()
    if line:
        try:
            ah: dict[str, Any] = {"line": float(line)}
            for label, prefix in (("pinnacle", f"P{c}AH"), ("avg", f"Avg{c}AH"), ("max", f"Max{c}AH")):
                h, a = _f(row, f"{prefix}H"), _f(row, f"{prefix}A")
                if h and a:
                    ah[label] = [h, a]
            out["ah"] = ah
        except ValueError:
            pass
    return out


def _date(s: str) -> date:
    s = s.strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"bad date {s!r}")


def parse_fd_csv(text: str, league: str, season: str) -> list[dict[str, Any]]:
    """Rows of a football-data.co.uk CSV -> dicts ready for HistMatch (finished matches only)."""
    out = []
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    for row in reader:
        if not row.get("HomeTeam") or not (row.get("FTHG") or "").strip():
            continue
        try:
            d = _date(row["Date"])
        except (ValueError, KeyError):
            continue
        t = (row.get("Time") or "").strip()
        kickoff = datetime.combine(d, datetime.strptime(t, "%H:%M").time()) if re.fullmatch(r"\d\d:\d\d", t) else None
        out.append(dict(
            league=league, season=season, date=d, kickoff=kickoff,
            home=row["HomeTeam"].strip(), away=row["AwayTeam"].strip(),
            hg=_i(row, "FTHG"), ag=_i(row, "FTAG"),
            hs=_i(row, "HS"), as_=_i(row, "AS"), hst=_i(row, "HST"), ast=_i(row, "AST"),
            odds={"open": _odds(row, False), "close": _odds(row, True)},
        ))
    return out


async def upsert_history(s: AsyncSession, rows: list[dict[str, Any]]) -> int:
    """Insert new matches; refresh odds/shots on existing ones. Returns how many were new."""
    new = 0
    for r in rows:
        m = await s.scalar(select(HistMatch).where(
            HistMatch.league == r["league"], HistMatch.date == r["date"],
            HistMatch.home == r["home"], HistMatch.away == r["away"]))
        if m is None:
            s.add(HistMatch(**r))
            new += 1
        else:
            for k in ("hg", "ag", "hs", "as_", "hst", "ast", "odds", "kickoff"):
                setattr(m, k, r[k])
    await s.commit()
    return new


async def ingest_fd(s: AsyncSession, fetcher: CachedFetcher, league: str, start_year: int) -> int:
    """Download (cached) and store one league-season from football-data.co.uk."""
    season = season_code(start_year)
    current = season == season_of(utcnow().date())
    ttl = timedelta(hours=12) if current else timedelta(days=180)
    res = await fetcher.get_text(FD_URL.format(season=season, league=league), ttl=ttl)
    return await upsert_history(s, parse_fd_csv(res.data, league, season))


# --------------------------------------------------------------------------- Understat
_DATES = re.compile(r"datesData\s*=\s*JSON\.parse\('(?P<blob>.*?)'\)", re.S)


def parse_understat(html: str) -> list[dict[str, Any]]:
    """Extract finished matches from an Understat league page (embedded `datesData` JSON).

    The JSON is embedded as a JS string with \\xNN escapes, hence the unicode_escape decode.
    Raises ValueError when the page has no data (layout change or maintenance page).
    """
    m = _DATES.search(html)
    if not m:
        raise ValueError("no datesData on page (layout changed or site unavailable)")
    data = json.loads(m.group("blob").encode("utf-8").decode("unicode_escape"))
    out = []
    for g in data:
        if not g.get("isResult"):
            continue
        out.append({
            "date": datetime.strptime(g["datetime"][:10], "%Y-%m-%d").date(),
            "home": g["h"]["title"], "away": g["a"]["title"],
            "home_xg": float(g["xG"]["h"]), "away_xg": float(g["xG"]["a"]),
        })
    return out


async def merge_understat(s: AsyncSession, fetcher: CachedFetcher, league: str, slug: str, start_year: int) -> int:
    """Attach Understat xG to stored matches (same date +/- 1 day, both team names resolve).

    Returns the number of matches enriched, or -1 when Understat is unavailable.
    """
    season = season_code(start_year)
    try:
        res = await fetcher.get_text(UNDERSTAT_URL.format(slug=slug, year=start_year),
                                     ttl=timedelta(days=180 if season != season_of(utcnow().date()) else 0.5))
        games = parse_understat(res.data)
    except (ProviderUnavailable, ValueError) as exc:
        log.info("Understat %s %s unavailable: %s (models will use the shot-based proxy)", slug, start_year, exc)
        return -1
    rows = (await s.scalars(select(HistMatch).where(HistMatch.league == league, HistMatch.season == season))).all()
    known = {r.home for r in rows} | {r.away for r in rows}
    by_key = {(r.date, r.home, r.away): r for r in rows}
    merged = 0
    for g in games:
        h, a = resolve(g["home"], known), resolve(g["away"], known)
        if not h or not a:
            continue
        for dd in (0, -1, 1):
            r = by_key.get((g["date"] + timedelta(days=dd), h, a))
            if r is not None:
                r.home_xg, r.away_xg = g["home_xg"], g["away_xg"]
                merged += 1
                break
    await s.commit()
    return merged


async def ingest(leagues: list[str], first: int, last: int) -> None:
    """CLI body: football-data seasons first..last for each league, then Understat xG where covered."""
    from app.core import db
    from app.data.registry import get_registry
    from app.models.config import models_config

    db.init_engine()
    await db.create_all()
    reg = get_registry()
    fd, us = reg.fetchers["football-data"], reg.fetchers["understat"]
    # A batch job may wait for the next rate-limit slot (page requests must not, so the default is short).
    fd.limiter.max_wait = us.limiter.max_wait = 65.0
    async with db.session_factory()() as s:
        for league in leagues:
            understat_ok = True
            for y in range(first, last + 1):
                try:
                    n = await ingest_fd(s, fd, league, y)
                    print(f"{league} {season_code(y)}: {n} new matches")
                except ProviderUnavailable as exc:
                    print(f"{league} {season_code(y)}: unavailable ({exc})")
                slug = models_config().understat.get(league)
                if slug and understat_ok:
                    k = await merge_understat(s, us, league, slug, y)
                    if k < 0:
                        understat_ok = False  # site down or layout changed: don't hammer it
                        print("  Understat unavailable: using the shot-based xG proxy for this league")
                    elif k:
                        print(f"  + Understat xG for {k} matches")


def main() -> None:
    p = argparse.ArgumentParser(description="Download historical results/odds (football-data.co.uk) and xG (Understat).")
    p.add_argument("--leagues", nargs="+", default=["E0"])
    p.add_argument("--from", dest="first", type=int, default=utcnow().year - 6, help="first season start year")
    p.add_argument("--to", dest="last", type=int, default=utcnow().year if utcnow().month >= 7 else utcnow().year - 1)
    a = p.parse_args()
    asyncio.run(ingest(a.leagues, a.first, a.last))


if __name__ == "__main__":
    main()
