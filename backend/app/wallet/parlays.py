"""Parlay engine: Safe, Medium and Risky parlays for the weekend from the scored candidates.

Tier rules (config/wallet.toml):
  Safe    legs with score >= 75 and p >= 0.70, 2-3 legs, combined p >= 0.40
  Medium  legs with score >= 60 and p >= 0.50, 3-4 legs, combined p >= 0.15
  Risky   legs with score >= 50, 4-6 legs (every leg already has EV_low > 0)
At most one leg per match (legs from one match are correlated), only matches kicking off
inside the window, only eligible candidates.

Legs are assumed independent, so for legs i:
  combined p      = prod p_i            combined odds = prod o_i
  combined EV     = prod p_i * prod o_i - 1
  combined EV_low = prod (p_i - sigma_i) * prod o_i - 1     (the conservative version)
Among the valid combinations of the strongest legs (top `candidate_pool` by score) that keep
a positive combined EV_low, the most likely one (highest combined p) is chosen; ties go to
the higher combined EV_low. Maximising EV instead would favour stacking longshots, since EV
multiplies across legs (a 6-leg "value" parlay at 40,000/1 is technically +EV and useless).
"""

from __future__ import annotations

import itertools
import math
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.time import as_aware_utc, safe_zone, to_naive_utc, utcnow
from app.data.schema import BetCandidate, Match, Parlay
from app.wallet.config import wallet_config

TIERS = ("safe", "medium", "risky")


def weekend_window(now: datetime | None = None) -> tuple[datetime, datetime]:
    """[now, next Monday 06:00 local) in naive UTC (local = SCHEDULER_TIMEZONE)."""
    cfg = wallet_config()["parlays"]
    zone = safe_zone(get_settings().scheduler_timezone)
    now = now or utcnow()
    local = now.replace(tzinfo=safe_zone("UTC")).astimezone(zone)
    days = (cfg["window_end_weekday"] - local.weekday()) % 7
    end = (local + timedelta(days=days)).replace(hour=cfg["window_end_hour"], minute=0, second=0, microsecond=0)
    if end <= local:
        end += timedelta(days=7)
    return now, to_naive_utc(end)


def leg_snapshot(c: BetCandidate, m: Match) -> dict[str, Any]:
    return {"candidate_id": c.id, "match_id": m.id, "home": m.home_team.name, "away": m.away_team.name,
            "competition": m.competition.name, "kickoff": as_aware_utc(m.kickoff_utc).isoformat(),
            "market": c.market, "selection": c.selection, "line": c.line, "label": c.label,
            "odds": c.odds, "bookmaker": c.bookmaker, "p": c.p, "sigma": c.sigma, "score": c.score,
            "ev_low": c.ev_low}


def combine(legs: list[dict]) -> dict[str, float]:
    """Combined probability, odds and EVs of independent legs."""
    p = math.prod(lg["p"] for lg in legs)
    p_low = math.prod(max(0.0, lg["p"] - lg["sigma"]) for lg in legs)
    o = math.prod(lg["odds"] for lg in legs)
    return {"combined_p": p, "combined_p_low": p_low, "combined_odds": o,
            "combined_ev": p * o - 1, "combined_ev_low": p_low * o - 1}


def choose(pool: list[dict], rule: dict, top_n: int) -> list[dict] | None:
    """Best valid combination for one tier (see module docstring), or None."""
    legs = [lg for lg in pool if lg["score"] >= rule["min_score"] and lg["p"] >= rule["min_p"]]
    best_by_match: dict[int, dict] = {}
    for lg in sorted(legs, key=lambda x: -x["score"]):
        best_by_match.setdefault(lg["match_id"], lg)       # one leg per match
    top = sorted(best_by_match.values(), key=lambda x: -x["score"])[:top_n]
    best = None
    for k in range(rule["min_legs"], rule["max_legs"] + 1):
        for combo in itertools.combinations(top, k):
            c = combine(list(combo))
            if c["combined_p"] < rule["min_combined_p"] or c["combined_ev_low"] <= 0:
                continue
            key = (c["combined_p"], c["combined_ev_low"])
            if best is None or key > best[0]:
                best = (key, list(combo))
    return best[1] if best else None


async def build(s: AsyncSession, sport: str = "football", now: datetime | None = None,
                demo: bool | None = None) -> list[Parlay]:
    """Build and store one parlay per tier (where the rules can be met) for the weekend window."""
    cfg = wallet_config()["parlays"]
    start, end = weekend_window(now)
    q = (select(BetCandidate, Match).join(Match, Match.id == BetCandidate.match_id)
         .where(Match.sport == sport, Match.state == "pre", Match.kickoff_utc > start, Match.kickoff_utc < end,
                BetCandidate.eligible.is_(True)))
    if demo is not None:
        q = q.where(Match.is_demo.is_(demo))
    pool = [leg_snapshot(c, m) for c, m in (await s.execute(q)).unique().all()]
    out = []
    for tier in TIERS:
        legs = choose(pool, cfg[tier], cfg["candidate_pool"])
        if not legs:
            continue
        c = combine(legs)
        p = Parlay(tier=tier, sport=sport, window_start=start, window_end=end, legs=legs,
                   **{k: round(v, 6) for k, v in c.items()})
        s.add(p)
        out.append(p)
    await s.commit()
    return out


async def current(s: AsyncSession, sport: str = "football") -> list[Parlay]:
    """Latest parlay per tier whose window has not ended."""
    now = utcnow()
    rows = (await s.scalars(select(Parlay).where(Parlay.sport == sport, Parlay.window_end > now)
                            .order_by(Parlay.built_at.desc()))).all()
    seen, out = set(), []
    for p in rows:
        if p.tier not in seen:
            seen.add(p.tier)
            out.append(p)
    return sorted(out, key=lambda p: TIERS.index(p.tier))


def parlay_out(p: Parlay) -> dict[str, Any]:
    return {"id": p.id, "tier": p.tier, "sport": p.sport, "built_at": as_aware_utc(p.built_at).isoformat(),
            "window_start": as_aware_utc(p.window_start).isoformat(),
            "window_end": as_aware_utc(p.window_end).isoformat(), "legs": p.legs,
            "combined_p": p.combined_p, "combined_p_low": p.combined_p_low, "combined_odds": p.combined_odds,
            "combined_ev": p.combined_ev, "combined_ev_low": p.combined_ev_low, "placed_bet_id": p.placed_bet_id,
            "warning": wallet_config()["parlays"]["warning"]}
