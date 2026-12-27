"""Track-record statistics over settled paper bets (the self-test loop's report card).

Probability accuracy is measured on single legs that won or lost (voids and half results are
excluded from Brier / log loss / calibration, since they are not a clean 0/1 outcome):
  Brier    = mean (p - y)^2           log loss = mean -[y ln p + (1 - y) ln(1 - p)]
  hit rate per probability bucket (50-60%, 60-70%, 70-80%, 80%+)
  calibration: mean predicted p vs observed win rate in 10 bins
Money: P/L, ROI = P/L / staked, hit rate, average odds; CLV = odds_taken * p_close_fair - 1
(average, and the share of bets that beat the closing line). Breakdowns by sport, league,
market, and singles vs each parlay tier; weekly trends for Brier / log loss and CLV.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import as_aware_utc
from app.data.schema import PaperBet, PaperBetLeg, PickLog

BUCKETS = [(0.0, 0.5, "<50%"), (0.5, 0.6, "50-60%"), (0.6, 0.7, "60-70%"), (0.7, 0.8, "70-80%"), (0.8, 1.01, "80%+")]
SMALL_SAMPLE = 500


def money(bets: list[PaperBet]) -> dict[str, Any]:
    """P/L, ROI, hit rate, CLV for a list of settled bets."""
    if not bets:
        return {"n": 0}
    staked = sum(b.stake for b in bets)
    pl = sum(b.pl or 0 for b in bets)
    decided = [b for b in bets if b.status in ("won", "lost", "half_won", "half_lost", "partial")]
    wins = [b for b in decided if (b.pl or 0) > 0]
    clv = [b.clv for b in bets if b.clv is not None]
    return {"n": len(bets), "staked": round(staked, 2), "pl": round(pl, 2),
            "roi": round(pl / staked, 4) if staked else None,
            "hit_rate": round(len(wins) / len(decided), 4) if decided else None,
            "avg_odds": round(sum(b.odds for b in bets) / len(bets), 3),
            "avg_clv": round(sum(clv) / len(clv), 4) if clv else None,
            "beat_close": round(sum(c > 0 for c in clv) / len(clv), 4) if clv else None}


def accuracy(legs: list[PaperBetLeg]) -> dict[str, Any]:
    """Brier, log loss, per-bucket hit rate and calibration over won/lost single legs."""
    pts = [(lg.p, 1.0 if lg.result == "won" else 0.0) for lg in legs if lg.result in ("won", "lost")]
    if not pts:
        return {"n": 0, "buckets": [], "calibration": []}
    brier = sum((p - y) ** 2 for p, y in pts) / len(pts)
    ll = sum(-(y * math.log(max(p, 1e-6)) + (1 - y) * math.log(max(1 - p, 1e-6))) for p, y in pts) / len(pts)
    buckets = []
    for lo, hi, name in BUCKETS:
        sel = [(p, y) for p, y in pts if lo <= p < hi]
        if sel:
            buckets.append({"bucket": name, "n": len(sel), "predicted": round(sum(p for p, _ in sel) / len(sel), 4),
                            "hit_rate": round(sum(y for _, y in sel) / len(sel), 4)})
    cal = []
    for b in range(10):
        lo, hi = b / 10, (b + 1) / 10
        sel = [(p, y) for p, y in pts if lo <= p < hi or (b == 9 and p >= 1)]
        if sel:
            cal.append({"bin": [lo, hi], "n": len(sel), "predicted": round(sum(p for p, _ in sel) / len(sel), 4),
                        "observed": round(sum(y for _, y in sel) / len(sel), 4)})
    return {"n": len(pts), "brier": round(brier, 5), "log_loss": round(ll, 5), "buckets": buckets, "calibration": cal}


def weekly(bets: list[PaperBet], legs_by_bet: dict[int, list[PaperBetLeg]]) -> list[dict[str, Any]]:
    """Per ISO week: settled count, ROI, average CLV, Brier and log loss (single legs)."""
    groups: dict[str, list[PaperBet]] = defaultdict(list)
    for b in bets:
        week = (b.settled_at - timedelta(days=b.settled_at.weekday())).date().isoformat()
        groups[week].append(b)
    out = []
    for week in sorted(groups):
        bs = groups[week]
        legs = [lg for b in bs if b.kind == "single" for lg in legs_by_bet.get(b.id, [])]
        acc = accuracy(legs)
        m = money(bs)
        out.append({"week": week, "n": m["n"], "roi": m["roi"], "avg_clv": m["avg_clv"],
                    "brier": acc.get("brier"), "log_loss": acc.get("log_loss")})
    return out


async def track_record(s: AsyncSession, *, wallet_ids: list[int] | None = None, sport: str | None = None,
                       tier: str | None = None) -> dict[str, Any]:
    """Everything the Track Record page and the Wallet accuracy panel show."""
    q = select(PaperBet).where(PaperBet.status != "pending")
    if wallet_ids:
        q = q.where(PaperBet.wallet_id.in_(wallet_ids))
    if sport:
        q = q.where(PaperBet.sport == sport)
    if tier:
        q = q.where(PaperBet.tier == tier)
    bets = list((await s.scalars(q.order_by(PaperBet.settled_at))).all())
    ids = [b.id for b in bets]
    legs = list((await s.scalars(select(PaperBetLeg).where(PaperBetLeg.bet_id.in_(ids)))).all()) if ids else []
    by_bet: dict[int, list[PaperBetLeg]] = defaultdict(list)
    for lg in legs:
        by_bet[lg.bet_id].append(lg)
    single_legs = [lg for b in bets if b.kind == "single" for lg in by_bet[b.id]]

    def split(key) -> dict[str, Any]:
        groups: dict[str, list[PaperBet]] = defaultdict(list)
        for b in bets:
            groups[key(b) or "unknown"].append(b)
        return {k: money(v) for k, v in sorted(groups.items())}

    n = len(bets)
    clv_series = [{"t": as_aware_utc(b.settled_at).isoformat(), "clv": b.clv, "tier": b.tier}
                  for b in bets if b.clv is not None]
    return {
        "settled": n,
        "small_sample": n < SMALL_SAMPLE,
        "honesty_note": "Small sample: results are mostly variance so far." if n < SMALL_SAMPLE else None,
        "money": money(bets),
        "accuracy": accuracy(single_legs),
        "by_tier": split(lambda b: b.tier),
        "by_sport": split(lambda b: b.sport),
        "by_league": split(lambda b: b.league if b.kind == "single" else "parlays"),
        "by_market": split(lambda b: b.market),
        "weekly": weekly(bets, by_bet),
        "clv_series": clv_series,
    }


async def picks_record(s: AsyncSession, *, sport: str | None = None, tier: str | None = None) -> dict[str, Any]:
    """Track record of every logged pick at a flat 1 unit (tier: safest / best / eligible)."""
    q = select(PickLog).where(PickLog.status != "pending")
    if sport:
        q = q.where(PickLog.sport == sport)
    if tier:
        q = q.where(PickLog.tier == tier)
    rows = list((await s.scalars(q.order_by(PickLog.settled_at))).all())
    by = {r.id: [r] for r in rows}   # each pick is its own single leg

    def split(key) -> dict[str, Any]:
        groups: dict[str, list] = defaultdict(list)
        for r in rows:
            groups[key(r) or "unknown"].append(r)
        return {k: money(v) for k, v in sorted(groups.items())}

    n = len(rows)
    return {
        "settled": n,
        "small_sample": n < SMALL_SAMPLE,
        "honesty_note": "Small sample: results are mostly variance so far." if n < SMALL_SAMPLE else None,
        "money": money(rows),
        "accuracy": accuracy(rows),
        "by_tier": split(lambda r: r.tier),
        "by_sport": split(lambda r: r.sport),
        "by_league": split(lambda r: r.league),
        "by_market": split(lambda r: r.market),
        "weekly": weekly(rows, by),
        "clv_series": [{"t": as_aware_utc(r.settled_at).isoformat(), "clv": r.clv, "tier": r.tier}
                       for r in rows if r.clv is not None],
    }

