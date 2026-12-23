"""Autonomous paper-betting agent. Virtual paper units only; it never touches real money,
a bank or a betting account, and it only uses the existing scoring engine.

Each run (every 2 h, 60 and 15 min before kick-off of matches with an eligible bet, or on demand):
  1. Stop-loss: if bankroll < 60% of its all-time peak, pause (banner; resume only by hand).
  2. Re-score matches with eligible candidates so decisions use the best *current* prices.
  3. Singles: every eligible candidate (EV_low > 0) with score >= 55, best first.
       stake = bankroll * min(quarter Kelly on p - sigma, 5%)
  4. Parlays: the current Safe / Medium / Risky parlays from the engine, at fixed stakes
       of 2% / 1% / 0.5% of bankroll, priced at the current best odds of each leg.
  Guards for every bet: no bets after kick-off; one bet per market per match (so never both
  sides); total pending stakes <= 25% of bankroll; stake rounded to cents and skipped when
  below P1; never more than the available balance.
  5. Each bet stores the exact odds, bookmaker and timestamp it was placed at, and a
     plain-English explanation generated from a template that cites the actual numbers
     (the template explains decisions; it never makes or changes them).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.data.schema import (
    AgentRun,
    ArticleTeam,
    BetCandidate,
    Match,
    NewsArticle,
    PaperBet,
    PaperBetLeg,
    Parlay,
    PredictionRow,
    Wallet,
)
from app.scoring.service import rescore
from app.wallet import ledger
from app.wallet.config import wallet_config
from app.wallet.parlays import current as current_parlays

log = logging.getLogger(__name__)


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


async def _news_lines(s: AsyncSession, m: Match) -> list[str]:
    """Up to three recent tagged headlines about either team (the news the bet saw)."""
    rows = (await s.scalars(select(NewsArticle).join(ArticleTeam, ArticleTeam.article_id == NewsArticle.id)
                            .where(ArticleTeam.team_id.in_((m.home_team_id, m.away_team_id)),
                                   NewsArticle.published_at >= utcnow() - timedelta(days=3))
                            .order_by(NewsArticle.published_at.desc()).limit(3))).unique().all()
    return [f"[{', '.join(a.tags or ['other'])}] {a.title} ({a.source})" for a in rows]


async def explain_single(s: AsyncSession, c: BetCandidate, m: Match, stake: float, bankroll: float,
                         capped: bool) -> str:
    """Template explanation citing the actual numbers behind one single."""
    comp = c.components or {}
    pred = await s.get(PredictionRow, m.id)
    absences = (pred.payload.get("absences") if pred else None) or {}
    news = await _news_lines(s, m)
    mkt = (f"the de-vigged market says {_pct(c.p_market)}, blended with weight {comp.get('market_weight', 1):g} "
           f"on the model to {_pct(c.p)}") if c.p_market is not None else f"no market price, so p = {_pct(c.p)}"
    lines = [
        f"{c.label} at {c.odds:.2f} ({c.bookmaker}, best of {c.n_books} books).",
        f"The model gives {_pct(c.p_model)}; {mkt} (uncertainty ±{_pct(c.sigma)}). Fair odds {1 / c.p:.2f}.",
        f"EV {c.ev:+.1%}; at the conservative p - σ = {_pct(c.p - c.sigma)} the edge is still {c.ev_low:+.1%}, "
        f"so it passes the EV_low gate.",
        f"Score {c.score:.0f}/100: edge {comp.get('edge', 0):.0f}/45, calibration {comp.get('calibration', 0):.0f}/25, "
        f"data {comp.get('data', 0):.0f}/15, market {comp.get('market', 0):.0f}/15.",
        f"Stake P{stake:.2f} = quarter Kelly on p - σ ({_pct(c.kelly_low)} of the P{bankroll:.2f} bankroll)"
        + (", capped at the 5% single-bet limit." if capped else "."),
    ]
    if absences:
        parts = [f"{side}: {', '.join(x['player'] for x in a['players'])} out "
                 f"(expected goals {a['attack_change']:+.0%})" for side, a in absences.items()]
        lines.append("Absences used: " + "; ".join(parts) + ".")
    lines.append("News considered: " + (" | ".join(news) if news else "no recent articles for these teams") + ".")
    return " ".join(lines)


def explain_parlay(p: Parlay, legs: list[dict], stake: float, pct: float, bankroll: float, odds: float) -> str:
    leg_txt = "; ".join(f"{lg['label']} @ {lg['odds']:.2f} (p {_pct(lg['p'])}, score {lg['score']:.0f})" for lg in legs)
    p_all = 1.0
    for lg in legs:
        p_all *= lg["p"]
    return (f"{p.tier.title()} parlay of {len(legs)} legs from different matches: {leg_txt}. "
            f"Combined odds {odds:.2f}, combined probability {_pct(p_all)} (legs treated as independent), "
            f"combined EV {p_all * odds - 1:+.1%}. Fixed {p.tier} stake of {pct:.1%} of the P{bankroll:.2f} "
            f"bankroll = P{stake:.2f}. Parlay variance is high: one losing leg loses the bet.")


async def _taken(s: AsyncSession, w: Wallet) -> set[tuple[int, str]]:
    """(match, market) pairs this wallet already has a bet on (pending or settled)."""
    rows = (await s.execute(select(PaperBetLeg.match_id, PaperBetLeg.market)
                            .join(PaperBet, PaperBet.id == PaperBetLeg.bet_id)
                            .where(PaperBet.wallet_id == w.id))).all()
    return {(a, b) for a, b in rows}


async def run(s: AsyncSession, trigger: str = "manual", user: str = "me") -> dict[str, Any]:
    """One agent run (see module docstring). Returns a summary that is also stored as an AgentRun."""
    cfg = wallet_config()["agent"]
    w = await ledger.active_wallet(s, user)
    st = await ledger.state(s, w)
    summary: dict[str, Any] = {"trigger": trigger, "placed": [], "skipped": {}, "bankroll": st["balance"]}

    def skip(reason: str) -> None:
        summary["skipped"][reason] = summary["skipped"].get(reason, 0) + 1

    if not w.paused and st["balance"] < w.peak_bankroll * (1 - cfg["stop_loss_drawdown"]):
        w.paused = True
        w.pause_reason = (f"Stop-loss: bankroll P{st['balance']:.2f} is more than "
                          f"{cfg['stop_loss_drawdown']:.0%} below its peak of P{w.peak_bankroll:.2f}. "
                          f"The agent is paused until you resume it.")
        await s.commit()
    if w.paused:
        summary["paused"] = w.pause_reason
        s.add(AgentRun(wallet_id=w.id, trigger=trigger, placed=0, summary=summary))
        await s.commit()
        return summary

    now = utcnow()
    bankroll = st["balance"]
    cash, expo = st["available"], st["pending_exposure"]
    max_expo = cfg["max_exposure_pct"] * bankroll
    taken = await _taken(s, w)

    # Re-score upcoming matches that have eligible candidates, so the odds are current.
    mids = (await s.scalars(select(BetCandidate.match_id).distinct().join(Match, Match.id == BetCandidate.match_id)
                            .where(BetCandidate.eligible.is_(True), Match.state == "pre",
                                   Match.kickoff_utc > now))).all()
    for mid in mids:
        await rescore(s, await s.get(Match, mid))

    # ---- singles
    cands = (await s.execute(select(BetCandidate, Match).join(Match, Match.id == BetCandidate.match_id)
                             .where(BetCandidate.eligible.is_(True), BetCandidate.score >= cfg["single_min_score"],
                                    Match.state == "pre", Match.kickoff_utc > now)
                             .order_by(BetCandidate.score.desc()))).unique().all()
    for c, m in cands:
        if (m.id, c.market) in taken:
            skip("already bet on this market")
            continue
        frac = min(c.kelly_low, cfg["max_single_pct"])
        stake = round(bankroll * frac, 2)
        if stake < cfg["min_stake"]:
            skip("stake below minimum")
            continue
        if expo + stake > max_expo:
            skip("exposure cap")
            continue
        if stake > cash:
            skip("insufficient available balance")
            continue
        text = await explain_single(s, c, m, stake, bankroll, capped=c.kelly_low > cfg["max_single_pct"])
        bet = PaperBet(wallet_id=w.id, kind="single", tier="single", stake=stake, odds=c.odds, p=c.p,
                       p_low=max(0.0, c.p - c.sigma), ev=c.ev, ev_low=c.ev_low, score=c.score, sport=m.sport,
                       league=m.competition.name, market=c.market, label=c.label, explanation=text,
                       meta={"components": c.components, "kelly": c.kelly, "kelly_low": c.kelly_low,
                             "trigger": trigger, "match": f"{m.home_team.name} v {m.away_team.name}"})
        s.add(bet)
        await s.flush()
        s.add(PaperBetLeg(bet_id=bet.id, match_id=m.id, market=c.market, selection=c.selection, line=c.line,
                          label=c.label, odds=c.odds, bookmaker=c.bookmaker, odds_at=c.odds_at, p=c.p,
                          sigma=c.sigma, score=c.score, kickoff=m.kickoff_utc,
                          meta={"p_model": c.p_model, "p_market": c.p_market}))
        await ledger.append(s, w, "bet_placed", -stake, bet_id=bet.id, note=c.label[:120])
        taken.add((m.id, c.market))
        cash -= stake
        expo += stake
        summary["placed"].append({"bet_id": bet.id, "label": c.label, "stake": stake, "odds": c.odds})

    # ---- parlays
    pct_cfg = cfg["parlay_stake_pct"]
    for sport in ("football", "basketball", "cricket"):
        for par in await current_parlays(s, sport):
            if par.placed_bet_id:
                continue
            legs, ok = [], True
            for lg in par.legs:
                m = await s.get(Match, lg["match_id"])
                line_cond = BetCandidate.line.is_(None) if lg["line"] is None else BetCandidate.line == lg["line"]
                live = await s.scalar(select(BetCandidate).where(
                    BetCandidate.match_id == lg["match_id"], BetCandidate.market == lg["market"],
                    BetCandidate.selection == lg["selection"], line_cond))
                if m is None or m.state != "pre" or m.kickoff_utc <= now or live is None:
                    ok = False
                    break
                legs.append({**lg, "odds": live.odds, "bookmaker": live.bookmaker, "odds_at": live.odds_at,
                             "kickoff_dt": m.kickoff_utc})
            if not ok:
                skip("parlay leg already started or no longer priced")
                continue
            stake = round(bankroll * pct_cfg[par.tier], 2)
            odds = 1.0
            p_all = p_low = 1.0
            for lg in legs:
                odds *= lg["odds"]
                p_all *= lg["p"]
                p_low *= max(0.0, lg["p"] - lg["sigma"])
            if stake < cfg["min_stake"]:
                skip("stake below minimum")
                continue
            if expo + stake > max_expo or stake > cash:
                skip("exposure cap")
                continue
            bet = PaperBet(wallet_id=w.id, kind="parlay", tier=par.tier, stake=stake, odds=round(odds, 4), p=p_all,
                           p_low=p_low, ev=p_all * odds - 1, ev_low=p_low * odds - 1, score=None, sport=sport,
                           league=", ".join(sorted({lg["competition"] for lg in legs})), market="parlay",
                           label=f"{par.tier.title()} parlay ({len(legs)} legs)",
                           explanation=explain_parlay(par, legs, stake, pct_cfg[par.tier], bankroll, odds),
                           parlay_id=par.id, meta={"trigger": trigger})
            s.add(bet)
            await s.flush()
            for lg in legs:
                s.add(PaperBetLeg(bet_id=bet.id, match_id=lg["match_id"], market=lg["market"],
                                  selection=lg["selection"], line=lg["line"], label=lg["label"], odds=lg["odds"],
                                  bookmaker=lg["bookmaker"], odds_at=lg["odds_at"], p=lg["p"], sigma=lg["sigma"],
                                  score=lg["score"], kickoff=lg["kickoff_dt"]))
            await ledger.append(s, w, "bet_placed", -stake, bet_id=bet.id, note=bet.label)
            par.placed_bet_id = bet.id
            cash -= stake
            expo += stake
            summary["placed"].append({"bet_id": bet.id, "label": bet.label, "stake": stake, "odds": round(odds, 2)})

    s.add(AgentRun(wallet_id=w.id, trigger=trigger, placed=len(summary["placed"]), summary=summary))
    await s.commit()
    return summary


async def due_prekickoff(s: AsyncSession, done: set[tuple[int, int]]) -> list[str]:
    """Pre-kick-off triggers due now: matches with an eligible bet kicking off in ~60 or ~15 minutes."""
    now = utcnow()
    triggers = []
    rows = (await s.execute(select(Match.id, Match.kickoff_utc).distinct().join(
        BetCandidate, BetCandidate.match_id == Match.id).where(
        BetCandidate.eligible.is_(True), Match.state == "pre", Match.kickoff_utc > now,
        Match.kickoff_utc <= now + timedelta(minutes=70)))).all()
    for mid, ko in rows:
        mins = (ko - now).total_seconds() / 60
        for target in wallet_config()["agent"]["pre_kickoff_minutes"]:
            if target - 5 < mins <= target + 5 and (mid, target) not in done:
                done.add((mid, target))
                triggers.append(f"pre_kickoff_{target}")
    return sorted(set(triggers))
