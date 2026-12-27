"""Odds ingestion and the derived views the scoring engine needs.

Ingestion: each odds source returns events for a sport; events are matched to our
fixtures (same sport, kick-off within 90 min, both team names match) and every quote
is appended to `odds_snapshots` only when its price changed.

Views over the latest quote per (bookmaker, market, selection, line):
* best_prices      highest bookmaker price per outcome (Polymarket excluded: it is a
                   probability signal, not a price you could take).
* market_probs     fair probability per outcome. For each book, complete groups
                   (1X2; totals at one line; handicap line h for home with -h for away;
                   BTTS) are de-vigged with Shin's method. A sharp book's numbers win
                   when present; otherwise the median across books (Polymarket included,
                   normalised proportionally) is used.
* agreement        standard deviation of the books' de-vigged probabilities per outcome.
* closing          the same views as of kick-off (the last snapshot before it).
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.data.providers.base import EventOdds, Sport
from app.data.repository import same_team
from app.data.schema import Match, OddsSnapshot
from app.models.config import team_aliases
from app.news.text import fold
from app.odds.config import odds_config
from app.scoring.odds import devig, devig_multiplicative

log = logging.getLogger(__name__)

Key = tuple[str, str, float | None]   # (market, selection, line)
GROUPS = {"1x2": ("home", "draw", "away"), "ml": ("home", "away"), "totals": ("over", "under"),
          "btts": ("yes", "no")}
PAIRED = ("ah", "spread")   # handicap line h for home pairs with -h for away


# --------------------------------------------------------------------------- matching
def names_match(a: str, b: str) -> bool:
    """Same team across sources: folded/word-overlap rule, or the configured alias table."""
    if same_team(a, b):
        return True
    fa, fb = fold(a), fold(b)
    for hist, alts in team_aliases().items():
        names = {fold(hist), *(fold(x) for x in alts)}
        if fa in names and fb in names:
            return True
    return False


async def match_events(s: AsyncSession, sport: Sport, events: list[EventOdds], demo: bool) -> list[tuple[Match, EventOdds]]:
    """Pair source events with our fixtures (kick-off within 90 min and both names matching)."""
    if not events:
        return []
    lo = min(e.commence_utc for e in events) - timedelta(hours=2)
    hi = max(e.commence_utc for e in events) + timedelta(hours=2)
    matches = (await s.scalars(select(Match).where(
        Match.sport == sport, Match.is_demo.is_(demo), Match.kickoff_utc >= lo, Match.kickoff_utc <= hi))).unique().all()
    return pair_events(matches, events)


def pair_events(matches, events: list[EventOdds], window_s: float = 5400) -> list[tuple[Match, EventOdds]]:
    """One-to-one pairing, closest kick-off first: among (match, event) pairs whose names match
    and whose kick-offs are within the window, take them in order of |kick-off gap| and skip any
    match or event already used. The same two teams can meet twice in a few hours (cup ties,
    a rearranged fixture); first-fit would let both feeds write to one match, alternating prices."""
    cands = []
    for ei, ev in enumerate(events):
        for m in matches:
            gap = abs((m.kickoff_utc - ev.commence_utc).total_seconds())
            if gap <= window_s and names_match(m.home_team.name, ev.home) and names_match(m.away_team.name, ev.away):
                cands.append((gap, ei, m.id, m))
    out, used_m, used_e = [], set(), set()
    for _gap, ei, mid, m in sorted(cands, key=lambda c: (c[0], c[1], c[2])):
        if ei in used_e or mid in used_m:
            continue
        used_e.add(ei)
        used_m.add(mid)
        out.append((m, events[ei]))
    return out


async def _latest_prices(s: AsyncSession, match_ids: list[int]) -> dict[tuple, float]:
    """Latest stored price per (match, provider, bookmaker, market, selection, line)."""
    if not match_ids:
        return {}
    sub = (select(OddsSnapshot.match_id, OddsSnapshot.provider, OddsSnapshot.bookmaker, OddsSnapshot.market,
                  OddsSnapshot.selection, OddsSnapshot.line, func.max(OddsSnapshot.id).label("mid"))
           .where(OddsSnapshot.match_id.in_(match_ids))
           .group_by(OddsSnapshot.match_id, OddsSnapshot.provider, OddsSnapshot.bookmaker, OddsSnapshot.market,
                     OddsSnapshot.selection, OddsSnapshot.line).subquery())
    rows = (await s.execute(select(OddsSnapshot).join(sub, OddsSnapshot.id == sub.c.mid))).scalars().all()
    return {(r.match_id, r.provider, r.bookmaker, r.market, r.selection, r.line): r.price for r in rows}


async def ingest(s: AsyncSession, pairs: list[tuple[Match, EventOdds]]) -> set[int]:
    """Append quotes whose price changed; returns the ids of matches with new prices."""
    last = await _latest_prices(s, [m.id for m, _ in pairs])
    changed: set[int] = set()
    now = utcnow()
    for m, ev in pairs:
        for q in ev.quotes:
            key = (m.id, q.provider, q.bookmaker, q.market, q.selection, q.line)
            if last.get(key) == q.price:
                continue
            s.add(OddsSnapshot(match_id=m.id, provider=q.provider, bookmaker=q.bookmaker, market=q.market,
                               selection=q.selection, line=q.line, price=q.price, in_play=q.in_play,
                               taken_at=q.taken_at or now, meta=q.meta))
            last[key] = q.price
            changed.add(m.id)
    await s.commit()
    return changed


# --------------------------------------------------------------------------- views
@dataclass
class Board:
    """Latest quote per (bookmaker, market, selection, line) for one match."""

    quotes: list[OddsSnapshot]

    @property
    def books(self) -> set[str]:
        return {q.bookmaker for q in self.quotes if q.provider != "polymarket"}

    def best_prices(self) -> dict[Key, tuple[float, str]]:
        best: dict[Key, tuple[float, str]] = {}
        for q in self.quotes:
            if q.provider == "polymarket":
                continue
            k = (q.market, q.selection, q.line)
            if k not in best or q.price > best[k][0]:
                best[k] = (q.price, q.bookmaker)
        return best

    def _fair_by_book(self) -> dict[str, dict[Key, float]]:
        """Each book's de-vigged probabilities for every complete outcome group it quotes."""
        method = odds_config()["market"].get("devig_method", "shin")
        by_book: dict[str, dict[Key, float]] = defaultdict(dict)
        prices: dict[str, dict[Key, float]] = defaultdict(dict)
        for q in self.quotes:
            prices[q.bookmaker][(q.market, q.selection, q.line)] = q.price
        for book, pr in prices.items():
            fn = devig_multiplicative if book == "polymarket" else (lambda o: devig(o, method))
            for market, sels in GROUPS.items():
                lines = {k[2] for k in pr if k[0] == market}
                for line in lines:
                    keys = [(market, sel, line) for sel in sels]
                    if all(k in pr for k in keys):
                        for k, p in zip(keys, fn([pr[k] for k in keys]), strict=True):
                            by_book[book][k] = float(p)
            for (market, sel, line), price in pr.items():
                if market in PAIRED and sel == "home" and (market, "away", -line if line is not None else None) in pr:
                    ka, kb = (market, "home", line), (market, "away", -line)
                    ph, pa = fn([price, pr[kb]])
                    by_book[book][ka], by_book[book][kb] = float(ph), float(pa)
        return by_book

    def market_probs(self) -> dict[Key, dict]:
        """{outcome: {p, source, n}}: sharp book if present, else the cross-book median."""
        sharp = odds_config()["market"].get("sharp_books", [])
        fair = self._fair_by_book()
        keys = {k for d in fair.values() for k in d}
        out = {}
        for k in keys:
            vals = {b: d[k] for b, d in fair.items() if k in d}
            sharp_book = next((b for b in sharp if b in vals), None)
            if sharp_book:
                out[k] = {"p": vals[sharp_book], "source": sharp_book, "n": len(vals)}
            else:
                out[k] = {"p": float(np.median(list(vals.values()))), "source": "consensus", "n": len(vals)}
            out[k]["spread"] = float(np.std(list(vals.values()))) if len(vals) > 1 else None
        return out

    def polymarket(self) -> dict | None:
        """Prediction-market 1X2 probabilities (normalised) and liquidity, if quoted."""
        pm = {q.selection: q for q in self.quotes if q.provider == "polymarket" and q.market in ("1x2", "ml")}
        if not pm:
            return None
        sels = [s for s in ("home", "draw", "away") if s in pm]
        probs = devig_multiplicative([pm[s].price for s in sels])
        meta = next(iter(pm.values())).meta or {}
        return {"probs": dict(zip(sels, map(float, probs), strict=True)), "liquidity": meta.get("liquidity")}


async def board(s: AsyncSession, match_id: int, at: datetime | None = None) -> Board:
    """Latest quote per key as of `at` (default now). `at=kickoff` gives the closing board."""
    q = select(OddsSnapshot.id).where(OddsSnapshot.match_id == match_id)
    if at is not None:
        q = q.where(OddsSnapshot.taken_at <= at)
    sub = (select(func.max(OddsSnapshot.id).label("mid")).where(OddsSnapshot.id.in_(q))
           .group_by(OddsSnapshot.provider, OddsSnapshot.bookmaker, OddsSnapshot.market,
                     OddsSnapshot.selection, OddsSnapshot.line).subquery())
    rows = (await s.scalars(select(OddsSnapshot).join(sub, OddsSnapshot.id == sub.c.mid))).all()
    return Board(list(rows))


async def history(s: AsyncSession, match_id: int, market: str, line: float | None) -> dict:
    """Line movement for one market: best price and sharp/consensus fair price per selection over time.

    Replays the snapshots in order, keeping each book's current price, and records the
    state at every change point.
    """
    q = select(OddsSnapshot).where(OddsSnapshot.match_id == match_id, OddsSnapshot.market == market,
                                   OddsSnapshot.provider != "polymarket")
    if market in ("totals", "ah", "spread"):
        q = q.where(OddsSnapshot.line.in_([line, -line] if market in PAIRED and line is not None else [line]))
    rows = (await s.scalars(q.order_by(OddsSnapshot.taken_at, OddsSnapshot.id))).all()
    current: dict[tuple[str, str], float] = {}
    series: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        current[(r.bookmaker, r.selection)] = r.price
        t = r.taken_at.isoformat() + "Z"
        if series[r.selection] and series[r.selection][-1]["t"] == t:
            series[r.selection].pop()  # several books changed in the same poll: keep one point
        prices = [p for (b, sel), p in current.items() if sel == r.selection]
        series[r.selection].append({"t": t, "best": max(prices), "median": float(np.median(prices)),
                                    "books": len(prices)})
    return {"market": market, "line": line, "series": series}


async def odds_movement_1x2(s: AsyncSession, match_id: int) -> tuple[float, float]:
    """Change in de-vigged home / away probability from the first recorded prices to the latest
    (the live counterpart of the backtest's opening-to-closing movement feature); NaN if unknown."""
    first = await s.scalar(select(func.min(OddsSnapshot.taken_at)).where(
        OddsSnapshot.match_id == match_id, OddsSnapshot.market == "1x2", OddsSnapshot.provider != "polymarket"))
    if first is None:
        return math.nan, math.nan
    p0 = (await board(s, match_id, at=first)).market_probs()
    p1 = (await board(s, match_id)).market_probs()
    h, a = ("1x2", "home", None), ("1x2", "away", None)
    if not all(k in p for p in (p0, p1) for k in (h, a)):
        return math.nan, math.nan
    return p1[h]["p"] - p0[h]["p"], p1[a]["p"] - p0[a]["p"]


async def snapshot_count(s: AsyncSession, match_id: int) -> int:
    return int(await s.scalar(select(func.count()).select_from(OddsSnapshot).where(OddsSnapshot.match_id == match_id)) or 0)


# --------------------------------------------------------------------------- refresh
def interval_for(m: Match, now: datetime) -> float | None:
    """Desired polling interval for a match: by time to kick-off, or the live cadence."""
    c = odds_config()["cadence"]
    if m.state == "live":
        return c["live_seconds"]
    if m.state != "pre":
        return None
    until = (m.kickoff_utc - now).total_seconds()
    if until <= 0:
        return None
    if until <= 3600:
        return c["final_hour_seconds"]
    if until <= 86400:
        return c["near_seconds"]
    return c["far_seconds"]


_last_fetch: dict[tuple[str, str, bool], datetime] = {}


async def refresh(s: AsyncSession, sport: Sport, *, live: bool, job: str | None = None) -> set[int]:
    """Poll every odds source for a sport's due matches; returns ids of matches whose prices changed.

    A source is called when the most urgent of its due matches needs it (30 min far out,
    10 min inside 24 h, 2 min in the final hour, 60 s in play), and only if the budget
    manager allows the job. Demo sports use the demo odds source only.
    """
    from app.data.registry import get_registry

    reg = get_registry()
    now = utcnow()
    demo = reg.demo_active(sport)
    q = select(Match).where(Match.sport == sport, Match.is_demo.is_(demo))
    q = q.where(Match.state == "live") if live else q.where(
        Match.state == "pre", Match.kickoff_utc > now, Match.kickoff_utc <= now + timedelta(days=8))
    matches = (await s.scalars(q)).unique().all()
    due = [(m, iv) for m in matches if (iv := interval_for(m, now)) is not None]
    if not due:
        return set()
    need = min(iv for _, iv in due)
    comps = sorted({m.competition.provider_id for m, _ in due})
    changed: set[int] = set()
    for p in reg.odds_sources(sport):
        key = (p.name, sport, live)
        last = _last_fetch.get(key)
        if last is not None and (now - last).total_seconds() < need * 0.95:
            continue
        cost = getattr(p, "cost_per_call", 1) * max(1, len(getattr(p, "sport_keys", lambda c: [1])(comps)))
        if job and p.fetcher is not None:
            if not p.usable or not await reg.budget.permit(p.fetcher, job, cost):
                continue
        try:
            events = await p.board(sport, comps, ttl_seconds=max(30.0, need - 5))
        except Exception as exc:  # noqa: BLE001 - one source failing must not stop the others
            log.info("odds %s %s unavailable: %s", p.name, sport, exc)
            continue
        _last_fetch[key] = now
        changed |= await ingest(s, await match_events(s, sport, events, demo))
    return changed
