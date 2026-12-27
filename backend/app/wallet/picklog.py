"""The pick log: every eligible pick recorded at kick-off and settled, at a flat 1 unit.

Why separate from the wallet: the agent stakes only part of the eligible picks (score >= 55,
exposure caps, one bet per market), so the wallet alone cannot say how the model's picks do.
This log is the model's unfiltered record.

* Logging: once a match has kicked off, its candidates are frozen (rescoring stops at
  kick-off), so every eligible one is copied here with the odds, bookmaker and time those
  odds were seen. The day's Safest Bet (highest p) and Best Bet (highest score) among the
  picks known at that moment, for the same sport and local day, are flagged in `tier`.
* Settlement: the same leg rules as paper bets. Flat 1-unit P/L: won o - 1, lost -1,
  void 0, half_won (o - 1)/2, half_lost -1/2. CLV = odds * p_close_fair - 1.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.time import local_day_bounds_utc, safe_zone, utcnow
from app.data.schema import BetCandidate, Match, PickLog
from app.wallet.settlement import _closing_for, leg_result

PL = {"won": lambda o: o - 1, "lost": lambda o: -1.0, "void": lambda o: 0.0,
      "half_won": lambda o: (o - 1) / 2, "half_lost": lambda o: -0.5}


async def _day_flags(s: AsyncSession, m: Match) -> tuple[int | None, int | None]:
    """(safest candidate id, best candidate id) among eligible picks of this sport on m's local day."""
    zone = safe_zone(get_settings().scheduler_timezone)
    day = m.kickoff_utc.replace(tzinfo=safe_zone("UTC")).astimezone(zone).date()
    start, end = local_day_bounds_utc(day, zone)
    rows = (await s.execute(select(BetCandidate).join(Match, Match.id == BetCandidate.match_id)
                            .where(Match.sport == m.sport, Match.is_demo.is_(m.is_demo), Match.kickoff_utc >= start,
                                   Match.kickoff_utc < end, BetCandidate.eligible.is_(True)))).scalars().all()
    if not rows:
        return None, None
    return max(rows, key=lambda c: c.p).id, max(rows, key=lambda c: c.score).id


async def log_kicked_off(s: AsyncSession, within_hours: float = 6.0) -> int:
    """Log the eligible candidates of matches that kicked off in the last `within_hours`."""
    now = utcnow()
    matches = (await s.scalars(select(Match).where(Match.kickoff_utc <= now,
                                                   Match.kickoff_utc >= now - timedelta(hours=within_hours)))).unique().all()
    n = 0
    for m in matches:
        cands = (await s.scalars(select(BetCandidate).where(BetCandidate.match_id == m.id,
                                                            BetCandidate.eligible.is_(True)))).all()
        if not cands:
            continue
        already = {(r.market, r.selection, r.line) for r in
                   (await s.scalars(select(PickLog).where(PickLog.match_id == m.id))).all()}
        safest, best = await _day_flags(s, m)
        for c in cands:
            if (c.market, c.selection, c.line) in already:
                continue
            tier = "best" if c.id == best else "safest" if c.id == safest else "eligible"
            s.add(PickLog(match_id=m.id, sport=m.sport, league=m.competition.name, market=c.market,
                          selection=c.selection, line=c.line, label=c.label, tier=tier, odds=c.odds,
                          bookmaker=c.bookmaker, odds_at=c.odds_at, p=c.p, sigma=c.sigma, ev=c.ev,
                          ev_low=c.ev_low, score=c.score, kickoff=m.kickoff_utc))
            n += 1
    await s.commit()
    return n


async def settle(s: AsyncSession) -> int:
    """Settle logged picks whose matches have finished (or been called off)."""
    rows = (await s.scalars(select(PickLog).where(PickLog.status == "pending"))).all()
    n = 0
    for r in rows:
        m = await s.get(Match, r.match_id)
        res = leg_result(r.market, r.selection, r.line, m) if m is not None else None
        if res is None:
            continue
        r.result = r.status = res
        r.pl = round(PL[res](r.odds), 4)
        r.payout = round(r.stake + r.pl, 4)
        close_o, close_p = await _closing_for(s, r.match_id, r.market, r.selection, r.line, m.kickoff_utc)
        r.closing_odds, r.closing_fair_p = close_o, close_p
        r.clv = round(r.odds * close_p - 1, 5) if close_p else None
        r.settled_at = utcnow()
        n += 1
    await s.commit()
    return n
