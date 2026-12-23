"""Cricket predictions: the Monte Carlo simulator conditioned on teams, venue and toss.

Leagues: limited-overs matches map to a fitted format model ('CRICKET:T20' / 'CRICKET:ODI',
from Cricsheet), the demo competition to 'CRICKET:DEMO' (built-in priors plus fictional team
strengths). Test matches are not modelled.

sigma for the bet score combines Monte Carlo error with rating uncertainty: the match is
re-simulated 20 times (1,000 runs each) with every team multiplier perturbed by a factor
exp(N(0, 0.04)); sigma = sqrt(mc_se^2 + sd(p across runs)^2).
"""

from __future__ import annotations

import math
import random
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import as_aware_utc, utcnow
from app.data.schema import Match, ModelFit
from app.models.cricket import CricketModel, parse_score, simulate_match
from app.models.team_names import resolve

SIMS = 10_000


def league_for(m: Match) -> str | None:
    if m.sport != "cricket":
        return None
    if str(m.competition.provider_id).startswith("demo"):
        return "DEMO"
    fmt = ((m.details or {}).get("format") or "").lower()
    return {"t20": "T20", "t20i": "T20", "odi": "ODI"}.get(fmt)


def extra_inputs(m: Match) -> dict:
    """Venue and toss (when the provider reports it) condition the simulation."""
    toss = (m.details or {}).get("toss") or {}
    first = None
    if toss.get("winner") and toss.get("decision"):
        bats = toss["decision"] == "bat"
        winner_home = toss["winner"] == m.home_team.name
        first = "home" if winner_home == bats else "away"
    return {"venue": m.venue, "first": first}


async def latest_fit(s: AsyncSession, league: str) -> ModelFit | None:
    return await s.scalar(select(ModelFit).where(ModelFit.league == f"CRICKET:{league}")
                          .order_by(ModelFit.fitted_at.desc(), ModelFit.id.desc()).limit(1))


def demo_strength(team: str) -> float:
    return random.Random(f"cricket-strength|{team}").gauss(0, 1)


def demo_model() -> CricketModel:
    """Built-in T20 priors with fictional team multipliers: +-6% runs and -+8% wickets per strength sd."""
    from app.data.providers.demo import CRICKET_TEAMS

    teams = {}
    for t in CRICKET_TEAMS:
        s = demo_strength(t)
        teams[t] = {"bat_r": round(math.exp(0.06 * s), 4), "bat_w": round(math.exp(-0.08 * s), 4),
                    "bowl_r": round(math.exp(-0.05 * s), 4), "bowl_w": round(math.exp(0.07 * s), 4), "n": 1000}
    return CricketModel(teams=teams, source="default priors (demo)", matches=0)


async def ensure_demo_fit(s: AsyncSession) -> None:
    n = await s.scalar(select(func.count()).select_from(ModelFit).where(ModelFit.league == "CRICKET:DEMO"))
    if not n:
        m = demo_model()
        s.add(ModelFit(league="CRICKET:DEMO", version="mc-v1", trained_matches=0, params=m.to_json(), bootstrap={}))
        await s.commit()


def predict(fit: ModelFit, home: str, away: str, *, venue: str | None = None, first: str | None = None) -> dict[str, Any]:
    """Win probability, conditional probabilities by batting order and innings-total distributions."""
    model = CricketModel.from_json(fit.params)
    known = set(model.teams)
    hn, an = resolve(home, known), resolve(away, known)
    hk, ak = hn or home, an or away
    out = simulate_match(model, hk, ak, venue=venue, first=first, n=SIMS)
    runs = [simulate_match(model, hk, ak, venue=venue, first=first, n=1000, seed=100 + i, noise=0.04)["p_home"]
            for i in range(20)]
    sigma = math.sqrt(out["mc_se"] ** 2 + float(np.std(runs, ddof=1)) ** 2)
    warnings = [f"{n} has no ball-by-ball history: average-team ratings used" for n, k in ((home, hn), (away, an)) if k is None]
    if model.source.startswith("default"):
        warnings.append("Built-in T20 priors (no Cricsheet data ingested for this competition).")
    if venue and venue not in model.venues:
        venue_factor = 1.0
    else:
        venue_factor = model.venues.get(venue or "", 1.0)

    def team(name, key):
        t = model.team(key)
        return {"model_name": key if key in known else None, "known": key in known,
                "batting": round(t["bat_r"], 3), "bowling": round(1 / t["bowl_r"], 3), "balls": t.get("n", 0)}

    ph = out["p_home"]
    return {
        "sport": "cricket", "league": fit.league.split(":", 1)[1], "format": model.fmt, "model_version": fit.version,
        "fit_id": fit.id, "fitted_at": as_aware_utc(fit.fitted_at).isoformat(),
        "trained_matches": fit.trained_matches or 1000,
        "teams": {"home": team(home, hk), "away": team(away, ak)},
        "markets": {"ml": {"home": ph, "away": 1 - ph}},
        "sigma": {"ml.home": round(sigma, 5), "ml.away": round(sigma, 5)},
        "simulation": {k: out.get(k) for k in ("sims", "tie_rate", "mc_se", "home_batting_first", "away_batting_first")},
        "conditioning": {"venue": venue, "venue_factor": venue_factor, "batting_first": first,
                         "toss_stats": fit.params.get("toss")},
        "model": {"type": "cricket-mc", "source": model.source},
        "market_weights": {"ml": 1.0}, "calibration_tables": {}, "bootstrap_samples": 20,
        "xg_source": {"understat_share": 1.0 if model.source == "cricsheet" else 0.0, "shot_proxy": None,
                      "xg_weight": 0},
        "warnings": warnings,
    }


def live_state(m: Match) -> dict | None:
    """Current innings, score, wickets, balls and target from the match (home bats first unless
    the provider's innings list says otherwise)."""
    inn = (m.details or {}).get("innings") or []
    first = "home"
    if inn:
        first_name = str(inn[0].get("inning", ""))
        first = "away" if first_name.lower().startswith(m.away_team.name.lower()) else "home"
    bat1 = m.home_score_text if first == "home" else m.away_score_text
    bat2 = m.away_score_text if first == "home" else m.home_score_text
    s1, s2 = parse_score(bat1), parse_score(bat2)
    if s1 is None:
        return None
    if s2 is None:
        if s1[1] >= 10 or s1[2] >= 120:
            return {"innings": 2, "batting_first": first, "runs": 0, "wkts": 0, "balls": 0, "first_innings_runs": s1[0]}
        return {"innings": 1, "batting_first": first, "runs": s1[0], "wkts": s1[1], "balls": s1[2]}
    return {"innings": 2, "batting_first": first, "runs": s2[0], "wkts": s2[1], "balls": s2[2],
            "first_innings_runs": s1[0]}


def live_view(fit: ModelFit, m: Match, payload: dict) -> dict | None:
    """In-play win probability by re-simulating (10,000 runs) from the live state with the same model."""
    if m.state != "live":
        return None
    st = live_state(m)
    if st is None:
        return None
    model = CricketModel.from_json(fit.params)
    hk = payload["teams"]["home"]["model_name"] or m.home_team.name
    ak = payload["teams"]["away"]["model_name"] or m.away_team.name
    out = simulate_match(model, hk, ak, venue=m.venue, n=SIMS, state=st)
    return {"state": st, "ml": {"home": out["p_home"], "away": 1 - out["p_home"]}, "sims": out["sims"]}
