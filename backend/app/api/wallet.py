"""Paper wallet, agent, parlays and track-record endpoints.

All amounts are virtual paper units (P). There are no deposit, withdrawal or bookmaker
endpoints, by design: EdgeBoard never handles real money or connects to a betting account.
"""

from __future__ import annotations

from datetime import date as Date
from datetime import datetime, time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.realtime import broadcast_picks
from app.core.db import get_session
from app.core.time import as_aware_utc
from app.data.schema import AgentRun, PaperBet, PaperBetLeg, Wallet
from app.data.registry import get_registry
from app.wallet import agent, ledger, parlays, stats
from app.wallet.config import wallet_config

router = APIRouter(prefix="/api", tags=["wallet"])


def bet_out(b: PaperBet, legs: list[PaperBetLeg] | None = None) -> dict[str, Any]:
    out = {
        "id": b.id, "kind": b.kind, "tier": b.tier, "status": b.status, "stake": b.stake, "odds": b.odds,
        "p": b.p, "p_low": b.p_low, "ev": b.ev, "ev_low": b.ev_low, "score": b.score, "sport": b.sport,
        "league": b.league, "market": b.market, "label": b.label,
        "placed_at": as_aware_utc(b.placed_at).isoformat(),
        "settled_at": as_aware_utc(b.settled_at).isoformat() if b.settled_at else None,
        "payout": b.payout, "pl": b.pl, "clv": b.clv, "wallet_id": b.wallet_id, "match": (b.meta or {}).get("match"),
    }
    if legs is not None:
        out["explanation"] = b.explanation
        out["legs"] = [{"id": lg.id, "match_id": lg.match_id, "market": lg.market, "selection": lg.selection,
                        "line": lg.line, "label": lg.label, "odds": lg.odds, "bookmaker": lg.bookmaker,
                        "odds_at": as_aware_utc(lg.odds_at).isoformat() if lg.odds_at else None, "p": lg.p,
                        "sigma": lg.sigma, "score": lg.score, "kickoff": as_aware_utc(lg.kickoff).isoformat(),
                        "result": lg.result, "closing_odds": lg.closing_odds, "closing_fair_p": lg.closing_fair_p,
                        "clv": lg.clv} for lg in legs]
        out["components"] = (b.meta or {}).get("components")
    return out


@router.get("/wallet")
async def wallet(s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Header cards: balance, P/L, ROI, win rate, bets placed, pending; pause state; archived wallets."""
    w = await ledger.active_wallet(s)
    st = await ledger.state(s, w)
    archived = (await s.scalars(select(Wallet).where(Wallet.user_id == w.user_id, Wallet.archived_at.is_not(None))
                                .order_by(Wallet.epoch.desc()))).all()
    last = await s.scalar(select(AgentRun).where(AgentRun.wallet_id == w.id).order_by(AgentRun.id.desc()).limit(1))
    return {**st, "rules": wallet_config()["agent"],
            "archived": [{"wallet_id": a.id, "epoch": a.epoch, "archived_at": as_aware_utc(a.archived_at).isoformat()}
                         for a in archived],
            "last_run": None if last is None else {"at": as_aware_utc(last.started_at).isoformat(),
                                                   "trigger": last.trigger, "placed": last.placed,
                                                   "summary": last.summary}}


@router.get("/wallet/history")
async def wallet_history(wallet_id: int | None = None, s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Bankroll after every ledger entry, with win/loss markers, peak and drawdown."""
    w = await s.get(Wallet, wallet_id) if wallet_id else await ledger.active_wallet(s)
    if w is None:
        raise HTTPException(404, "wallet not found")
    pts = await ledger.bankroll_history(s, w)
    return {"wallet_id": w.id, "starting_balance": w.starting_balance, "points": pts}


@router.get("/wallet/bets")
async def wallet_bets(
    wallet_id: int | None = None, sport: str | None = None, league: str | None = None, market: str | None = None,
    kind: str | None = Query(None, pattern="^(single|parlay)$"), tier: str | None = None,
    status: str | None = Query(None, pattern="^(pending|won|lost|void|half_won|half_lost|partial)$"),
    date_from: Date | None = None, date_to: Date | None = None, limit: int = Query(200, le=1000),
    s: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Bet history with filters (newest first)."""
    w = await s.get(Wallet, wallet_id) if wallet_id else await ledger.active_wallet(s)
    q = select(PaperBet).where(PaperBet.wallet_id == w.id)
    for col, val in ((PaperBet.sport, sport), (PaperBet.league, league), (PaperBet.market, market),
                     (PaperBet.kind, kind), (PaperBet.tier, tier), (PaperBet.status, status)):
        if val:
            q = q.where(col == val)
    if date_from:
        q = q.where(PaperBet.placed_at >= datetime.combine(date_from, time.min))
    if date_to:
        q = q.where(PaperBet.placed_at <= datetime.combine(date_to, time.max))
    rows = (await s.scalars(q.order_by(PaperBet.placed_at.desc()).limit(limit))).all()
    leagues = sorted({b.league for b in (await s.scalars(select(PaperBet).where(PaperBet.wallet_id == w.id))).all()
                      if b.league and b.kind == "single"})
    return {"wallet_id": w.id, "bets": [bet_out(b) for b in rows], "leagues": leagues}


@router.get("/wallet/bets/{bet_id}")
async def wallet_bet(bet_id: int, s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """One bet with its full explanation and every leg's result, closing odds and CLV."""
    b = await s.get(PaperBet, bet_id)
    if b is None:
        raise HTTPException(404, "bet not found")
    legs = (await s.scalars(select(PaperBetLeg).where(PaperBetLeg.bet_id == bet_id))).all()
    return bet_out(b, list(legs))


class Confirm(BaseModel):
    confirm: bool = False


@router.post("/wallet/reset")
async def wallet_reset(body: Confirm, s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Archive the current wallet and start a new P500 one. Requires {"confirm": true}."""
    if not body.confirm:
        raise HTTPException(400, 'send {"confirm": true} to reset the wallet (history is archived, not deleted)')
    w = await ledger.reset(s)
    await broadcast_picks({"type": "wallet_reset", "wallet_id": w.id})
    return await ledger.state(s, w)


@router.post("/wallet/resume")
async def wallet_resume(s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Resume the agent after a stop-loss pause (manual only)."""
    w = await ledger.resume(s)
    await broadcast_picks({"type": "agent_resumed"})
    return await ledger.state(s, w)


@router.post("/wallet/agent/run")
async def agent_run(s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """'Run agent now': one agent pass with the same rules as the scheduled runs."""
    out = await agent.run(s, trigger="manual")
    await broadcast_picks({"type": "agent_run", "placed": len(out["placed"])})
    return out


@router.get("/parlays")
async def get_parlays(sport: str = "football", s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Current Safe / Medium / Risky parlays (built Friday 18:00 IST for the weekend)."""
    cur = await parlays.current(s, sport)
    return {"sport": sport, "parlays": [parlays.parlay_out(p) for p in cur],
            "schedule": wallet_config()["parlays"]["build_cron"], "warning": wallet_config()["parlays"]["warning"],
            "is_demo": get_registry().demo_active(sport)}


@router.post("/parlays/build")
async def build_parlays(sport: str = "football", s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Build parlays now (the scheduled build runs Friday 18:00 IST)."""
    built = await parlays.build(s, sport, demo=get_registry().demo_active(sport))
    await broadcast_picks({"type": "parlays_built", "n": len(built)})
    return {"built": [parlays.parlay_out(p) for p in built]}


@router.get("/track-record")
async def track_record(scope: str = Query("current", pattern="^(current|all)$"), sport: str | None = None,
                       tier: str | None = None, s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """ROI, hit rate, Brier, log loss, calibration, CLV over time, per tier / sport / league / market."""
    ids = None
    if scope == "current":
        ids = [(await ledger.active_wallet(s)).id]
    return await stats.track_record(s, wallet_ids=ids, sport=sport, tier=tier)
