"""Bet candidates for a match: model prediction x odds board -> scored outcomes.

`rescore(match)` is the model hook: it runs whenever a match's odds change (odds jobs),
its lineups / injuries change (value job notices the invalidated prediction), or the
nightly refit produces a new model. It stops at kick-off, so the stored candidates are
the pre-match view a paper bet would have been placed on.

For every outcome with a bookmaker price:
  p_model, sigma   from the prediction (calibrated ensemble for 1X2; Dixon-Coles for goals
                   markets and Asian handicaps; bootstrap sigma)
  p_market         de-vigged sharp / consensus probability from the board
  p                = w * p_model + (1 - w) * p_market   (w per market family, fitted in the pipeline)
  EV, EV_low, eligibility, score, quarter-Kelly stakes   (see app.scoring.bets)
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import as_aware_utc, utcnow
from app.data.schema import ArticleTeam, BetCandidate, LineupRow, Match, NewsArticle
from app.models import service as models
from app.models.ensemble import calibration_reliability
from app.odds import service as odds
from app.odds.config import odds_config
from app.scoring import bets as B

log = logging.getLogger(__name__)


def _z(x: float | None) -> float | None:
    """Normalise -0.0 to 0.0 so handicap keys format consistently."""
    return None if x is None else (0.0 if x == 0 else x)


UNIT = {"football": "goals", "basketball": "points", "cricket": "runs"}


def label(m: Match, market: str, sel: str, line: float | None) -> str:
    h, a = m.home_team.name, m.away_team.name
    if market == "1x2":
        return {"home": f"{h} to win", "draw": "Draw", "away": f"{a} to win"}[sel]
    if market == "ml":
        return f"{h if sel == 'home' else a} to win"
    if market == "spread":
        return f"{h if sel == 'home' else a} {line:+g}"
    if market == "totals":
        return f"{'Over' if sel == 'over' else 'Under'} {line:g} {UNIT.get(m.sport, 'goals')}"
    if market == "btts":
        return f"Both teams to score: {'Yes' if sel == 'yes' else 'No'}"
    if market == "ah":
        return f"{h if sel == 'home' else a} {line:+g} (Asian handicap)"
    return f"{market} {sel}"


async def _data_quality_inputs(s: AsyncSession, m: Match) -> dict[str, Any]:
    now = utcnow()
    has_lineups = bool(await s.scalar(select(LineupRow.id).where(LineupRow.match_id == m.id).limit(1)))
    lineups = True if has_lineups else (False if m.kickoff_utc - now <= timedelta(hours=2) else None)
    news_fresh = None
    if not m.is_demo:
        hit = await s.scalar(select(NewsArticle.id).join(ArticleTeam, ArticleTeam.article_id == NewsArticle.id)
                             .where(ArticleTeam.team_id.in_((m.home_team_id, m.away_team_id)),
                                    NewsArticle.published_at >= now - timedelta(hours=48)).limit(1))
        news_fresh = hit is not None
    return {"lineups": lineups, "news_fresh": news_fresh}


def _normal_side(md: dict, market: str, sel: str, line: float | None) -> dict | None:
    """Basketball outcomes priced from margin ~ N(mu, sigma_m) / total ~ N(mu_t, sigma_t) at any line.
    sigma = standard deviation of the probability across the bootstrap refits' (mu, mu_t)."""
    import numpy as np

    from app.models import basketball as bb

    mu, mt, sm, st, samples = md["mu"], md["mu_t"], md["sigma_m"], md["sigma_t"], md.get("samples") or []
    if market == "ml":
        ph = bb.win_prob(mu, sm)
        sd = float(np.std([bb.win_prob(a, sm) for a, _ in samples], ddof=1)) if len(samples) > 1 else 0.0
        return {"p": ph if sel == "home" else 1 - ph, "sigma": sd, "family": "ml"}
    if market == "spread" and line is not None:
        settle = bb.spread_settle(mu, sm, sel, line)
        wins = [bb.spread_settle(a, sm, sel, line)["win"] for a, _ in samples]
        return {"settle": settle, "family": "spread",
                "settle_sigma": {"win": float(np.std(wins, ddof=1)) if len(wins) > 1 else 0.0, "half_win": 0.0}}
    if market == "totals" and line is not None:
        settle = bb.total_settle(mt, st, sel, line)
        wins = [bb.total_settle(t, st, sel, line)["win"] for _, t in samples]
        return {"settle": settle, "family": "totals",
                "settle_sigma": {"win": float(np.std(wins, ddof=1)) if len(wins) > 1 else 0.0, "half_win": 0.0}}
    return None


def _model_side(pay: dict, market: str, sel: str, line: float | None) -> dict | None:
    """p_model / sigma (or Asian settlement) and calibration family for one outcome."""
    md = pay.get("model")
    if md and md.get("type") == "normal":
        return _normal_side(md, market, sel, line)
    mk, sg = pay["markets"], pay["sigma"]
    if market == "ml" and "ml" in mk:
        return {"p": mk["ml"][sel], "sigma": sg.get(f"ml.{sel}", 0.0), "family": "ml"}
    if market == "1x2":
        return {"p": mk["1x2"][sel], "sigma": sg.get(f"1x2.{sel}", 0.0), "family": "1x2"}
    if market == "btts":
        return {"p": mk["btts"][sel], "sigma": sg.get("btts.yes", 0.0), "family": "btts"}
    if market == "totals" and line is not None:
        t = mk["totals"].get(f"{line:g}")
        if t is None or (line * 2) % 2 != 1:   # only half-goal lines (no pushes) have a direct probability
            return None
        return {"p": t[sel], "sigma": sg.get(f"totals.{line:g}.{sel}", 0.0), "family": "totals"}
    if market == "ah" and line is not None:
        home_line = _z(line if sel == "home" else -line)
        key = f"{home_line:+g}"
        sides = mk["asian_handicap"].get(key)
        if sides is None:
            return None
        settle = sides[sel]
        return {"settle": settle, "family": "1x2",
                "settle_sigma": {k: sg.get(f"ah.{key}.{sel}.{k}", 0.0) for k in ("win", "half_win")}}
    return None


async def rescore(s: AsyncSession, m: Match) -> list[BetCandidate]:
    """Recompute and store the candidates for one match (no-op after kick-off)."""
    if utcnow() >= m.kickoff_utc:
        return list((await s.scalars(select(BetCandidate).where(BetCandidate.match_id == m.id))).all())
    pay, _, _ = await models.prediction_for(s, m)
    board = await odds.board(s, m.id)
    await s.execute(delete(BetCandidate).where(BetCandidate.match_id == m.id))
    if pay is None or not board.quotes:
        await s.commit()
        return []
    best, fair = board.best_prices(), board.market_probs()
    sharp = set(odds_config()["market"].get("sharp_books", []))
    dqi = await _data_quality_inputs(s, m)
    teams_known = pay["teams"]["home"]["known"] and pay["teams"]["away"]["known"]
    dq = B.data_quality(lineups=dqi["lineups"], news_fresh=dqi["news_fresh"], teams_known=teams_known,
                        trained_matches=pay["trained_matches"], xg_share=pay["xg_source"]["understat_share"],
                        proxy=bool(pay["xg_source"]["shot_proxy"]))
    weights = pay.get("market_weights", {})
    tables = pay.get("calibration_tables", {})
    latest = max(q.taken_at for q in board.quotes)
    rows = []
    for (market, sel, line), (price, book) in best.items():
        side = _model_side(pay, market, sel, _z(line))
        if side is None:
            continue
        fm = fair.get((market, sel, line))
        inp = B.Inputs(market=market, selection=sel, line=_z(line), label=label(m, market, sel, _z(line)),
                       p_model=side.get("p", 0.0), sigma=side.get("sigma", 0.0), odds=price, bookmaker=book,
                       p_market=fm["p"] if fm and "settle" not in side else None,
                       market_weight=weights.get(market, 1.0),
                       settle=side.get("settle"), settle_sigma=side.get("settle_sigma", {}))
        v = B.value(inp)
        mq = B.market_quality(n_books=fm["n"] if fm else len(board.books),
                              spread=fm.get("spread") if fm else None,
                              sharp=bool(fm and fm["source"] in sharp))
        rel = calibration_reliability(v["p"], tables.get(side["family"]))
        sc = B.score(v["ev_low"], rel, dq["value"], mq["value"])
        rows.append(BetCandidate(
            match_id=m.id, market=market, selection=sel, line=_z(line), label=inp.label,
            p=round(v["p"], 5), sigma=round(v["sigma"], 5), p_model=round(side.get("p", v["p"]), 5),
            p_market=round(fm["p"], 5) if fm else None, odds=price, bookmaker=book,
            n_books=fm["n"] if fm else len(board.books), ev=round(v["ev"], 5), ev_low=round(v["ev_low"], 5),
            eligible=sc["eligible"], score=sc["score"],
            components={**sc["parts"], "reliability": round(rel, 3), "data_quality": dq,
                        "market_quality": mq, "market_weight": inp.market_weight},
            kelly=round(v["kelly"], 5), kelly_low=round(v["kelly_low"], 5), odds_at=latest))
    s.add_all(rows)
    await s.commit()
    return rows


def candidate_out(c: BetCandidate, m: Match | None = None) -> dict[str, Any]:
    out = {
        "id": c.id, "match_id": c.match_id, "market": c.market, "selection": c.selection, "line": c.line,
        "label": c.label, "p": c.p, "sigma": c.sigma, "p_model": c.p_model, "p_market": c.p_market,
        "fair_odds": round(1 / c.p, 3) if c.p > 0 else None, "odds": c.odds, "bookmaker": c.bookmaker,
        "n_books": c.n_books, "ev": c.ev, "ev_low": c.ev_low, "eligible": c.eligible, "score": c.score,
        "components": c.components, "kelly": c.kelly, "kelly_low": c.kelly_low,
        "band90": [round(max(0.0, c.p - 1.645 * c.sigma), 4), round(min(1.0, c.p + 1.645 * c.sigma), 4)],
        "odds_at": as_aware_utc(c.odds_at).isoformat() if c.odds_at else None,
        "computed_at": as_aware_utc(c.computed_at).isoformat(),
    }
    if m is not None:
        out["match"] = {"id": m.id, "home": m.home_team.name, "away": m.away_team.name,
                        "competition": m.competition.name, "kickoff": as_aware_utc(m.kickoff_utc).isoformat(),
                        "state": m.state, "is_demo": m.is_demo}
    return out


async def picks(s: AsyncSession, sport: str, start: datetime, end: datetime, *, demo: bool,
                market: str | None = None, min_score: float = 0.0) -> dict[str, Any]:
    """Eligible bets for matches kicking off in [start, end): Safest (highest p), Best (highest score), all."""
    q = (select(BetCandidate, Match).join(Match, Match.id == BetCandidate.match_id)
         .where(Match.sport == sport, Match.is_demo.is_(demo), Match.kickoff_utc >= start, Match.kickoff_utc < end,
                BetCandidate.eligible.is_(True), BetCandidate.score >= min_score))
    if market:
        q = q.where(BetCandidate.market == market)
    rows = (await s.execute(q.order_by(BetCandidate.score.desc()))).unique().all()
    bets = [candidate_out(c, m) for c, m in rows]
    upcoming = [b for b in bets if b["match"]["state"] == "pre"]
    return {
        "safest": max(upcoming, key=lambda b: b["p"]) if upcoming else None,
        "best": max(upcoming, key=lambda b: b["score"]) if upcoming else None,
        "bets": bets,
        "counts": {"eligible": len(bets), "matches": len({b["match_id"] for b in bets})},
    }


async def odds_summary(s: AsyncSession, match_id: int) -> dict[str, Any]:
    """Current board for a match: best price and fair probability per outcome, books, candidates."""
    board = await odds.board(s, match_id)
    best, fair = board.best_prices(), board.market_probs()
    outcomes = []
    for (market, sel, line), (price, book) in sorted(best.items(), key=lambda kv: (kv[0][0], kv[0][2] or 0, kv[0][1])):
        f = fair.get((market, sel, line))
        outcomes.append({"market": market, "selection": sel, "line": _z(line), "best": price, "bookmaker": book,
                         "fair_p": round(f["p"], 5) if f else None, "source": f["source"] if f else None,
                         "n_books": f["n"] if f else None})
    cands = (await s.scalars(select(BetCandidate).where(BetCandidate.match_id == match_id)
                             .order_by(BetCandidate.score.desc()))).all()
    latest = max((q.taken_at for q in board.quotes), default=None)
    return {
        "match_id": match_id,
        "books": sorted(board.books),
        "updated_at": as_aware_utc(latest).isoformat() if latest else None,
        "outcomes": outcomes,
        "polymarket": board.polymarket(),
        "candidates": [candidate_out(c) for c in cands],
    }
