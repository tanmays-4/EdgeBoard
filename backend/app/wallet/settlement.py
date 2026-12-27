"""Settlement of paper bets from final results, at the odds taken, plus closing odds and CLV.

Leg results by market (value v, line L; see app.models.markets.asian for split lines):
  1x2 / ml   home, draw, away from the final score (football 1X2 uses the 90-minute score
             when the provider reports it; a basketball/cricket moneyline has no draw, and a
             tie or no-result voids it)
  totals     v = total points/goals, over wins if v - L > 0 (push on a whole line; quarter lines split)
  btts       both sides scored
  ah/spread  v = margin from the selected side's view, wins if v + L > 0 (push / halves likewise)
A postponed, cancelled or abandoned match voids its legs.

Payout factor per leg:  won o · lost 0 · void 1 · half_won (1 + o)/2 · half_lost 1/2.
Single payout = stake * factor.  Parlay payout = stake * product of factors, so a void leg
drops out (factor 1) and any lost leg loses the parlay.

Closing line value per leg:  CLV = odds_taken * p_close_fair - 1, with p_close_fair the
de-vigged sharp/consensus closing probability (last snapshot before kick-off). Parlay CLV
= product over legs of odds_taken * p_close_fair, minus 1.
"""

from __future__ import annotations

import logging
import math
import re

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.data.schema import Match, PaperBet, PaperBetLeg, Wallet
from app.models.markets import asian
from app.news.text import fold
from app.odds import service as odds
from app.wallet.ledger import PAYOUT_KIND, append

log = logging.getLogger(__name__)

SETTLE_KEY = {"win": "won", "half_win": "half_won", "push": "void", "half_lose": "half_lost", "lose": "lost"}


def final_score(m: Match) -> tuple[int, int] | None:
    """Score used for settlement: football's 90-minute score when available, else the final score."""
    ft = ((m.details or {}).get("score") or {}).get("fulltime") or {}
    if m.sport == "football" and ft.get("home") is not None and ft.get("away") is not None:
        return int(ft["home"]), int(ft["away"])
    if m.home_score is not None and m.away_score is not None:
        return int(m.home_score), int(m.away_score)
    return None


def cricket_winner(m: Match) -> str | None:
    """'home' / 'away' / 'tie' from a cricket result line such as 'India won by 5 wkts'."""
    text = fold(m.status_long or "")
    if re.search(r"\b(tie|tied|no result|abandon|draw|drawn)\b", text):
        return "tie"
    for side, team in (("home", m.home_team.name), ("away", m.away_team.name)):
        if fold(team) and text.startswith(fold(team)) and " won" in text:
            return side
    return None


def leg_result(market: str, selection: str, line: float | None, m: Match) -> str | None:
    """won / lost / void / half_won / half_lost, or None if the match is not settled yet."""
    if m.state == "off":
        return "void"
    if m.state != "post":
        return None
    if m.sport == "cricket":
        w = cricket_winner(m)
        if w is None:
            return None
        if w == "tie":
            return "void"
        return "won" if w == selection else "lost"
    sc = final_score(m)
    if sc is None:
        return None
    h, a = sc
    if market in ("1x2", "ml"):
        outcome = "home" if h > a else "away" if a > h else "draw"
        if market == "ml" and outcome == "draw":
            return "void"
        return "won" if outcome == selection else "lost"
    if market == "btts":
        yes = h > 0 and a > 0
        return "won" if yes == (selection == "yes") else "lost"
    if market == "totals" and line is not None:
        v = (h + a) if selection == "over" else -(h + a)
        ln = -line if selection == "over" else line
        st = asian(np.array([v]), np.array([1.0]), ln)
        return SETTLE_KEY[max(st, key=st.get)]
    if market in ("ah", "spread") and line is not None:
        margin = (h - a) if selection == "home" else (a - h)
        st = asian(np.array([margin]), np.array([1.0]), line)
        return SETTLE_KEY[max(st, key=st.get)]
    return None


def factor(result: str, o: float) -> float:
    """Payout multiple of the stake for one leg result."""
    return {"won": o, "lost": 0.0, "void": 1.0, "half_won": (1 + o) / 2, "half_lost": 0.5}[result]


def bet_status(results: list[str], payout: float, stake: float) -> str:
    """Overall status from leg results and the payout."""
    if len(results) == 1:
        return results[0]
    if "lost" in results:
        return "lost"
    if all(r == "void" for r in results):
        return "void"
    if all(r in ("won", "void") for r in results):
        return "won"
    return "partial" if payout > 0 else "lost"


async def _closing(s: AsyncSession, leg: PaperBetLeg, kickoff) -> tuple[float | None, float | None]:
    """(closing best price, closing fair probability) for the leg's outcome."""
    return await _closing_for(s, leg.match_id, leg.market, leg.selection, leg.line, kickoff)


async def _closing_for(s: AsyncSession, match_id: int, market: str, selection: str, line: float | None,
                       kickoff) -> tuple[float | None, float | None]:
    """Closing price and fair probability of one outcome: the last snapshot before kick-off."""
    board = await odds.board(s, match_id, at=kickoff)
    if not board.quotes:
        return None, None
    key = (market, selection, line)
    best = board.best_prices().get(key)
    fair = board.market_probs().get(key)
    return (best[0] if best else None), (fair["p"] if fair else None)


async def settle_pending(s: AsyncSession) -> list[PaperBet]:
    """Settle every leg whose match has finished, then every bet that can be decided.

    A parlay is decided as soon as one leg loses, or when all legs are settled.
    Returns the bets settled in this pass.
    """
    legs = (await s.scalars(select(PaperBetLeg).where(PaperBetLeg.result == "pending"))).all()
    touched: set[int] = set()
    for leg in legs:
        m = await s.get(Match, leg.match_id)
        if m is None:
            continue
        res = leg_result(leg.market, leg.selection, leg.line, m)
        if res is None:
            continue
        leg.result = res
        close_o, close_p = await _closing(s, leg, m.kickoff_utc)
        leg.closing_odds, leg.closing_fair_p = close_o, close_p
        leg.clv = round(leg.odds * close_p - 1, 5) if close_p else None
        if res in ("won", "lost"):
            y = 1.0 if res == "won" else 0.0
            pp = min(max(leg.p, 1e-6), 1 - 1e-6)
            leg.meta = {**(leg.meta or {}), "y": y, "brier": round((leg.p - y) ** 2, 6),
                        "log_loss": round(-(y * math.log(pp) + (1 - y) * math.log(1 - pp)), 6)}
        touched.add(leg.bet_id)
    await s.flush()
    settled: list[PaperBet] = []
    for bet_id in touched:
        bet = await s.get(PaperBet, bet_id)
        if bet is None or bet.status != "pending":
            continue
        all_legs = (await s.scalars(select(PaperBetLeg).where(PaperBetLeg.bet_id == bet_id))).all()
        results = [lg.result for lg in all_legs]
        if "pending" in results and "lost" not in results:
            continue
        decided = [lg for lg in all_legs if lg.result != "pending"]
        if "lost" in results:
            payout = 0.0
        else:
            payout = bet.stake * float(np.prod([factor(lg.result, lg.odds) for lg in decided]))
        bet.status = bet_status([r for r in results if r != "pending"] or ["lost"], payout, bet.stake)
        bet.payout = round(payout, 2)
        bet.pl = round(payout - bet.stake, 2)
        bet.settled_at = utcnow()
        clvs = [(lg.odds, lg.closing_fair_p) for lg in all_legs if lg.result != "void"]
        if clvs and all(p is not None for _, p in clvs):
            bet.clv = round(float(np.prod([o * p for o, p in clvs])) - 1, 5)
        w = await s.get(Wallet, bet.wallet_id)
        await append(s, w, PAYOUT_KIND[bet.status], bet.payout, bet_id=bet.id,
                     note=f"{bet.status}: {bet.label[:120]}")
        settled.append(bet)
    await s.commit()
    if settled:
        log.info("settled %d paper bets", len(settled))
    return settled
