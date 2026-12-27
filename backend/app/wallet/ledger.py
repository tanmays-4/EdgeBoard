"""Paper wallet state and the immutable ledger. All amounts are virtual paper units (P).

Ledger rules
------------
* Every movement is an appended LedgerEntry; nothing is ever updated or deleted
  (SQLite triggers enforce this).
* Placing a bet appends  bet_placed  with -stake (the stake leaves the available balance).
* Settling appends one entry with the payout: bet_won (+stake*odds), bet_void (+stake back),
  bet_half_won / bet_half_lost / bet_partial (partial payouts), bet_lost (+0, recorded anyway).

Derived numbers (never stored):
    available = sum(ledger amounts)
    exposure  = sum(stakes of pending bets)
    bankroll  = available + exposure           ("Balance" on the Wallet page)
    P/L       = bankroll - starting balance
    ROI       = settled P/L / settled stakes
    drawdown  = 1 - bankroll / all-time peak bankroll
"""

from __future__ import annotations

import asyncio
import zlib
from datetime import timedelta

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import as_aware_utc, utcnow
from app.data.schema import LedgerEntry, PaperBet, Wallet
from app.wallet.config import wallet_config

PAYOUT_KIND = {"won": "bet_won", "lost": "bet_lost", "void": "bet_void", "half_won": "bet_half_won",
               "half_lost": "bet_half_lost", "partial": "bet_partial"}


async def touch(s: AsyncSession, w: Wallet) -> None:
    """Record that the wallet's browser was seen (at most one write per hour)."""
    now = utcnow()
    if w.last_seen_at is None or now - w.last_seen_at > timedelta(hours=1):
        w.last_seen_at = now
        await s.commit()


async def active_users(s: AsyncSession, days: int) -> list[str]:
    """Owners of non-archived wallets seen in the last `days` days (plus the default "me")."""
    since = utcnow() - timedelta(days=days)
    rows = (await s.scalars(select(Wallet.user_id).where(
        Wallet.archived_at.is_(None), (Wallet.user_id == "me") | (Wallet.last_seen_at >= since)))).all()
    return sorted(set(rows))


# Wallet creation is serialised per user (a small pool of locks keyed by a hash of the id) so the
# several requests a new browser fires at once do not each open a wallet. The partial unique
# index uq_wallet_open is the backstop across processes.
_CREATE_LOCKS = [asyncio.Lock() for _ in range(32)]


async def _open_wallet(s: AsyncSession, user: str) -> Wallet | None:
    return await s.scalar(select(Wallet).where(Wallet.user_id == user, Wallet.archived_at.is_(None))
                          .order_by(Wallet.id.desc()).limit(1))


async def active_wallet(s: AsyncSession, user: str = "me") -> Wallet:
    """The user's current (non-archived) wallet, created with the starting deposit if none exists."""
    w = await _open_wallet(s, user)
    if w is not None:
        return w
    async with _CREATE_LOCKS[zlib.crc32(user.encode()) % len(_CREATE_LOCKS)]:
        await s.commit()                         # end the read snapshot: see wallets created meanwhile
        w = await _open_wallet(s, user)
        if w is not None:
            return w
        last_epoch = await s.scalar(select(func.max(Wallet.epoch)).where(Wallet.user_id == user)) or 0
        start = float(wallet_config()["wallet"]["starting_balance"])
        w = Wallet(user_id=user, epoch=last_epoch + 1, starting_balance=start, peak_bankroll=start,
                   last_seen_at=utcnow())
        s.add(w)
        try:
            await s.flush()
            s.add(LedgerEntry(wallet_id=w.id, kind="deposit_initial", amount=start, note="Paper bankroll (virtual P)"))
            await s.commit()
        except IntegrityError:                   # another process opened it first
            await s.rollback()
            w = await _open_wallet(s, user)
            assert w is not None
        return w


async def append(s: AsyncSession, w: Wallet, kind: str, amount: float, *, bet_id: int | None = None,
                 note: str | None = None) -> LedgerEntry:
    """Append one ledger entry (the only way money moves)."""
    e = LedgerEntry(wallet_id=w.id, kind=kind, amount=round(amount, 4), bet_id=bet_id, note=note)
    s.add(e)
    return e


async def available(s: AsyncSession, wallet_id: int) -> float:
    return float(await s.scalar(select(func.coalesce(func.sum(LedgerEntry.amount), 0.0))
                                .where(LedgerEntry.wallet_id == wallet_id)) or 0.0)


async def exposure(s: AsyncSession, wallet_id: int) -> float:
    return float(await s.scalar(select(func.coalesce(func.sum(PaperBet.stake), 0.0))
                                .where(PaperBet.wallet_id == wallet_id, PaperBet.status == "pending")) or 0.0)


async def state(s: AsyncSession, w: Wallet) -> dict[str, Any]:
    """Every number on the Wallet page header, computed from the ledger and the bets."""
    cash = await available(s, w.id)
    expo = await exposure(s, w.id)
    bankroll = cash + expo
    if bankroll > w.peak_bankroll:
        w.peak_bankroll = bankroll
        await s.commit()
    settled = (await s.execute(select(func.count(), func.coalesce(func.sum(PaperBet.stake), 0.0),
                                      func.coalesce(func.sum(PaperBet.pl), 0.0))
                               .where(PaperBet.wallet_id == w.id, PaperBet.status != "pending"))).one()
    won = await s.scalar(select(func.count()).where(PaperBet.wallet_id == w.id,
                                                   PaperBet.status.in_(("won", "half_won"))))
    lost = await s.scalar(select(func.count()).where(PaperBet.wallet_id == w.id,
                                                    PaperBet.status.in_(("lost", "half_lost"))))
    placed = await s.scalar(select(func.count()).where(PaperBet.wallet_id == w.id))
    pending = await s.scalar(select(func.count()).where(PaperBet.wallet_id == w.id, PaperBet.status == "pending"))
    n_settled, staked, pl = settled
    return {
        "wallet_id": w.id, "epoch": w.epoch, "currency": "P",
        "balance": round(bankroll, 2), "available": round(cash, 2), "pending_exposure": round(expo, 2),
        "starting_balance": w.starting_balance,
        "profit_loss": round(bankroll - w.starting_balance, 2),
        "profit_loss_pct": round((bankroll - w.starting_balance) / w.starting_balance, 4),
        "roi": round(pl / staked, 4) if staked else None,
        "settled_profit_loss": round(pl, 2), "settled_staked": round(staked, 2),
        "win_rate": round(won / (won + lost), 4) if (won + lost) else None,
        "bets_placed": int(placed or 0), "pending_bets": int(pending or 0), "settled_bets": int(n_settled or 0),
        "peak_bankroll": round(w.peak_bankroll, 2),
        "drawdown": round(1 - bankroll / w.peak_bankroll, 4) if w.peak_bankroll else 0.0,
        "paused": w.paused, "pause_reason": w.pause_reason,
        "created_at": as_aware_utc(w.created_at).isoformat(),
    }


async def reset(s: AsyncSession, user: str = "me") -> Wallet:
    """Archive the current wallet (history kept) and open a fresh one with the starting balance.

    Pending bets of the archived wallet still settle into the archived wallet's ledger.
    """
    old = await active_wallet(s, user)
    await append(s, old, "reset", 0.0, note="Wallet reset: history archived")
    old.archived_at = utcnow()
    await s.commit()
    return await active_wallet(s, user)


async def resume(s: AsyncSession, user: str = "me") -> Wallet:
    """Manual resume after a stop-loss pause. The peak resets to the current bankroll so the
    same drawdown does not pause the agent again immediately."""
    w = await active_wallet(s, user)
    cash, expo = await available(s, w.id), await exposure(s, w.id)
    w.paused, w.pause_reason = False, None
    w.peak_bankroll = cash + expo
    await s.commit()
    return w


async def bankroll_history(s: AsyncSession, w: Wallet) -> list[dict[str, Any]]:
    """Bankroll after every ledger entry (available + pending stakes), with win/loss markers.

    Placing a bet moves money from available to exposure, so the bankroll only changes at
    settlement; each settlement point carries the bet's result for the chart markers.
    """
    entries = (await s.scalars(select(LedgerEntry).where(LedgerEntry.wallet_id == w.id)
                               .order_by(LedgerEntry.created_at, LedgerEntry.id))).all()
    bets = {b.id: b for b in (await s.scalars(select(PaperBet).where(PaperBet.wallet_id == w.id))).all()}
    cash = expo = 0.0
    out = []
    for e in entries:
        cash += e.amount
        b = bets.get(e.bet_id) if e.bet_id else None
        if e.kind == "bet_placed" and b:
            expo += b.stake
            continue
        if e.kind.startswith("bet_") and b:
            expo -= b.stake
        out.append({"t": as_aware_utc(e.created_at).isoformat(), "bankroll": round(cash + expo, 2), "kind": e.kind,
                    "bet_id": e.bet_id, "result": b.status if b else None,
                    "pl": round(b.pl, 2) if b and b.pl is not None else None})
    return out
