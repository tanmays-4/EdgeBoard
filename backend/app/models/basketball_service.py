"""Basketball fits, predictions and history ingestion (NBA via the provider chain, or demo).

CLI:  python -m app.models.basketball_service --ingest --seasons 2024 2025     (NBA history)
      python -m app.models.basketball_service --backtest [--league NBA|DEMO-BB]
"""

from __future__ import annotations

import argparse
import asyncio
import math
from datetime import date, timedelta
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import as_aware_utc, utcnow
from app.data.schema import BasketballGame, Match, ModelFit
from app.models import basketball as bb
from app.models.team_names import resolve

VERSION = "netrating-v1"
LEAGUES = {"12": "NBA", "nba": "NBA", "demo-hoops": "DEMO-BB"}
TRAIN_DAYS = 500
BOOT = 100


def extra_inputs(m: Match) -> dict:
    """No extra inputs beyond the two teams for the basketball model."""
    return {}


def league_for(m: Match) -> str | None:
    return LEAGUES.get(str(m.competition.provider_id)) if m.sport == "basketball" else None


def _fit_sync(games: list, today: date) -> tuple[dict, dict, int]:
    last = max(g.date for g in games)
    train = [g for g in games if g.date >= last - timedelta(days=TRAIN_DAYS)]
    p = bb.fit(train, today)
    boots = bb.bootstrap(train, today, p, BOOT)
    params = {"bb": p.to_json(), "xi": 0.004, "ridge": 3.0, "history_to": last.isoformat(),
              "history_from": games[0].date.isoformat()}
    samples = {"o": [b[0].round(3).tolist() for b in boots], "d": [b[1].round(3).tolist() for b in boots],
               "m": [round(b[2], 3) for b in boots], "h": [round(b[3], 3) for b in boots]}
    return params, samples, len(train)


async def fit_league(s: AsyncSession, league: str, today: date | None = None) -> ModelFit | None:
    games = list((await s.scalars(select(BasketballGame).where(BasketballGame.league == league)
                                  .order_by(BasketballGame.date))).all())
    if len(games) < 60:
        return None
    params, samples, n = await asyncio.to_thread(_fit_sync, games, today or utcnow().date())
    fit = ModelFit(league=f"BB:{league}", version=VERSION, trained_matches=n, params=params, bootstrap=samples)
    s.add(fit)
    await s.commit()
    return fit


async def latest_fit(s: AsyncSession, league: str) -> ModelFit | None:
    return await s.scalar(select(ModelFit).where(ModelFit.league == f"BB:{league}")
                          .order_by(ModelFit.fitted_at.desc(), ModelFit.id.desc()).limit(1))


def sample_expectations(fit: ModelFit, home: str, away: str) -> list[tuple[float, float]]:
    """(mu_margin, mu_total) under every bootstrap refit (for sigma)."""
    base = bb.BBParams.from_json(fit.params["bb"])
    B = fit.bootstrap
    out = []
    for o, d, m, h in zip(B["o"], B["d"], B["m"], B["h"], strict=False):
        p = bb.BBParams(base.teams, np.asarray(o), np.asarray(d), m, h, base.sigma_m, base.sigma_t)
        out.append(p.expect(home, away))
    return out


def predict(fit: ModelFit, home: str, away: str) -> dict[str, Any]:
    """Pre-match basketball prediction payload."""
    p = bb.BBParams.from_json(fit.params["bb"])
    known = set(p.teams)
    hn, an = resolve(home, known), resolve(away, known)
    hk, ak = hn or home, an or away
    warnings = [f"{n} has no history in this league: using a weak-team prior" for n, k in ((home, hn), (away, an)) if k is None]
    mu, mt = p.expect(hk, ak)
    mk = bb.markets(mu, mt, p.sigma_m, p.sigma_t)
    samples = sample_expectations(fit, hk, ak)
    ph = [bb.win_prob(a, p.sigma_m) for a, _ in samples]
    sig = float(np.std(ph, ddof=1)) if len(ph) > 1 else 0.0

    def team(name, key):
        o, d, ok = p.team(key)
        return {"model_name": key if ok else None, "known": ok, "net_rating": round(o + d, 2),
                "scoring": round(o - d, 2), "offence": round(o, 2), "defence": round(d, 2)}

    hist_to = date.fromisoformat(fit.params["history_to"])
    if (utcnow().date() - hist_to).days > 60:
        warnings.append(f"Model history ends on {hist_to.isoformat()}: ratings may be out of date")
    return {
        "sport": "basketball", "league": fit.league.split(":", 1)[1], "model_version": fit.version, "fit_id": fit.id,
        "fitted_at": as_aware_utc(fit.fitted_at).isoformat(), "trained_matches": fit.trained_matches,
        "teams": {"home": team(home, hk), "away": team(away, ak)},
        "home_advantage": round(p.h, 2),
        "expected": {k: round(v, 2) for k, v in mk["expected"].items()},
        "markets": {"ml": mk["ml"], "spread": mk["spread"], "totals": mk["totals"]},
        "model": {"type": "normal", "mu": mu, "mu_t": mt, "sigma_m": p.sigma_m, "sigma_t": p.sigma_t,
                  "samples": [[round(a, 3), round(b, 3)] for a, b in samples]},
        "sigma": {"ml.home": round(sig, 5), "ml.away": round(sig, 5)},
        "market_weights": {"ml": 1.0, "spread": 1.0, "totals": 1.0},
        "calibration_tables": {},
        "bootstrap_samples": len(samples),
        "xg_source": {"understat_share": 0, "shot_proxy": None, "xg_weight": 0},
        "warnings": warnings,
    }


def live_view(m: Match, payload: dict) -> dict | None:
    if m.state != "live" or m.home_score is None or m.away_score is None:
        return None
    mins = bb.minutes_from_clock(m.status_short, m.clock)
    if mins is None:
        return None
    md = payload["model"]
    lv = bb.live(md["mu"], md["mu_t"], md["sigma_m"], md["sigma_t"], mins, m.home_score, m.away_score)
    lv["score"] = {"home": m.home_score, "away": m.away_score}
    return lv


# --------------------------------------------------------------------------- ingestion
def _rows(league: str, matches: list) -> list[dict]:
    out = []
    for n in matches:
        if n.state != "post" or n.home_score is None or n.away_score is None:
            continue
        d = n.kickoff_utc.date()
        season = f"{d.year}-{d.year + 1}" if d.month >= 8 else f"{d.year - 1}-{d.year}"
        out.append(dict(league=league, season=season, date=d, home=n.home.name, away=n.away.name,
                        home_pts=n.home_score, away_pts=n.away_score, odds={}))
    return out


async def ingest_seasons(s: AsyncSession, seasons: list[int]) -> int:
    """NBA regular-season games through the basketball fixtures chain (API-Basketball, then balldontlie)."""
    from app.data.registry import get_registry

    reg = get_registry()
    total = 0
    for year in seasons:
        async def op(p, year=year):
            return await p.season_games(year)

        games, used = await reg.run("basketball", "fixtures", op)
        total += await bb.upsert_games(s, _rows("NBA", games))
        print(f"NBA {year}-{year + 1}: {len(games)} games via {used.name}")
    return total


async def has_fit(s: AsyncSession, league: str) -> bool:
    return bool(await s.scalar(select(func.count()).select_from(ModelFit).where(ModelFit.league == f"BB:{league}")))


# --------------------------------------------------------------------------- backtest
def backtest(games: list, test_from: date) -> dict:
    """Walk-forward: refit weekly on games before each date; score moneyline log loss / Brier vs market."""
    games = sorted(games, key=lambda g: g.date)
    p_model, p_mkt, ys = [], [], []
    params, last = None, None
    for g in games:
        if g.date < test_from:
            continue
        if params is None or (g.date - last).days >= 7:
            train = [x for x in games if x.date < g.date and x.date >= g.date - timedelta(days=TRAIN_DAYS)]
            if len(train) < 60:
                continue
            params, last = bb.fit(train, g.date), g.date
        mu, _ = params.expect(g.home, g.away)
        p_model.append(bb.win_prob(mu, params.sigma_m))
        ys.append(1.0 if g.home_pts > g.away_pts else 0.0)
        o = (g.odds or {}).get("close_ml")
        if o:
            inv = [1 / o[0], 1 / o[1]]
            p_mkt.append(inv[0] / sum(inv))
        else:
            p_mkt.append(math.nan)
    pm, y, mk = np.array(p_model), np.array(ys), np.array(p_mkt)
    ll = lambda p, yy: float(-(yy * np.log(np.clip(p, 1e-9, 1)) + (1 - yy) * np.log(np.clip(1 - p, 1e-9, 1))).mean())  # noqa: E731
    has = ~np.isnan(mk)
    return {"n": int(len(y)), "log_loss": round(ll(pm, y), 5), "brier": round(float(((pm - y) ** 2).mean()), 5),
            "accuracy": round(float(((pm > 0.5) == (y == 1)).mean()), 4),
            **({"market_log_loss": round(ll(mk[has], y[has]), 5),
                "model_log_loss_same_games": round(ll(pm[has], y[has]), 5)} if has.sum() else {})}


async def _cli(args) -> None:
    from app.core import db

    db.init_engine()
    await db.create_all()
    async with db.session_factory()() as s:
        if args.ingest:
            await ingest_seasons(s, args.seasons)
        if args.backtest:
            if args.league == "DEMO-BB":
                await bb.ensure_demo_history(s, utcnow().date())
            games = list((await s.scalars(select(BasketballGame).where(BasketballGame.league == args.league))).all())
            if not games:
                print("no games: ingest first")
                return
            dates = sorted(g.date for g in games)
            test_from = dates[len(dates) // 2]
            print(f"{args.league}: {len(games)} games, testing from {test_from}")
            print(backtest(games, test_from))


def main() -> None:
    ap = argparse.ArgumentParser(description="Basketball model: history ingest and backtest.")
    ap.add_argument("--ingest", action="store_true")
    ap.add_argument("--seasons", type=int, nargs="+", default=[utcnow().year - 1])
    ap.add_argument("--backtest", action="store_true")
    ap.add_argument("--league", default="NBA")
    asyncio.run(_cli(ap.parse_args()))


if __name__ == "__main__":
    main()
