"""Walk-forward backtest of the full pipeline, with tuning, a betting replay and a promotion gate.

Season layout for each league:  warm-up seasons | 2 validation seasons | test seasons.

1. Base forecasts (pipeline.walk_forward) for validation + test seasons, all out of sample:
   Elo, Dixon-Coles refitted weekly (bootstrap sigma optional), LightGBM retrained each
   season on all earlier matches.
2. The ensemble weights, isotonic calibration, market-blend weights and calibration
   tables are fitted on the *validation* seasons only, then applied to the test seasons.
3. Report: RPS / log loss / Brier / accuracy / calibration for every stage vs the
   de-vigged closing market, and a replay of the bet rule (EV_low > 0 and score) at the
   best closing price: ROI, hit rate, P/L, CLV, Brier, per market / score tier / season.
4. --tune grid-searches Elo and Dixon-Coles parameters on the validation seasons;
   --promote makes the tuned configuration active only if it beats the active one on
   the identical test window (lower RPS, log loss not worse).

    python -m app.models.backtest --leagues E0 SP1 D1 I1 F1 --test-seasons 5 --bets
    python -m app.models.backtest --leagues E0 --tune --promote
    python -m app.models.backtest --demo
"""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from sqlalchemy import select

from app.core.time import utcnow
from app.data.schema import HistMatch
from app.models import dixon_coles as dc
from app.models import metrics as M
from app.models.config import models_config
from app.models.history import season_of
from app.models.model_registry import ModelParams, active_params, record, save_backtest_summary
from app.models.pipeline import (
    apply_pipeline,
    fit_pipeline,
    forecast_report,
    simulate_bets,
    subset,
    walk_forward,
)

REPORT_DIR = Path(__file__).resolve().parents[2] / "data" / "backtests"
__all__ = ["walk_forward", "run", "tune", "plan"]


def tune(rows: list, val: set[str], base: ModelParams, *, proxy, train_days: int, log=print) -> ModelParams:
    """Grid-search Elo (K, home advantage) and Dixon-Coles (xi, xG weight) on validation seasons only."""
    c = models_config()
    best = None
    for k in c.elo.grid_k:
        for h in c.elo.grid_home:
            p = replace(base, elo_k=k, elo_home=h)
            r = walk_forward(rows, val, p, proxy=proxy, train_days=train_days, elo_only=True)
            ll = M.log_loss(r["elo"], r["y"].astype(int))
            if best is None or ll < best[0]:
                best = (ll, p)
    p = best[1]
    log(f"  tuned Elo: K={p.elo_k:g}, home={p.elo_home:g} (val log loss {best[0]:.4f})")
    best = None
    for xi in c.dc.grid_xi:
        for xw in c.dc.grid_xg_weight:
            cand = replace(p, xi=xi, xg_weight=xw)
            r = walk_forward(rows, val, cand, proxy=proxy, train_days=train_days)
            score = M.rps(r["dc"], r["y"].astype(int))
            if best is None or score < best[0]:
                best = (score, cand)
    log(f"  tuned Dixon-Coles: xi={best[1].xi:g}, xG weight={best[1].xg_weight:g} (val RPS {best[0]:.4f})")
    return best[1]


async def load_rows(league: str) -> list:
    from app.core import db

    async with db.session_factory()() as s:
        return list((await s.scalars(select(HistMatch).where(HistMatch.league == league)
                                     .order_by(HistMatch.date, HistMatch.id))).all())


def complete_seasons(rows: list) -> list[str]:
    """Seasons in order, excluding the one still being played."""
    current = season_of(utcnow().date())
    return [s for s in sorted({r.season for r in rows}) if s != current]


def plan(rows: list, n_test: int, log=print) -> tuple[set[str], set[str], list[str]]:
    """(test seasons, 2 validation seasons, warm-up seasons). Needs at least one warm-up season."""
    seasons = complete_seasons(rows)
    n_test = min(n_test, len(seasons) - 3)
    if n_test < 1:
        raise SystemExit(f"not enough seasons ({len(seasons)}) for a walk-forward backtest")
    test, val = seasons[-n_test:], seasons[-n_test - 2:-n_test]
    if n_test < 5:
        log(f"  note: only {n_test} test season(s) available (5+ recommended)")
    return set(test), set(val), seasons[: len(seasons) - n_test - 2]


def evaluate_params(rows: list, val: set[str], test: set[str], p: ModelParams, *, proxy, boot: int,
                    min_score: float) -> dict:
    """Full pipeline for one configuration: fit on validation, report on test."""
    c = models_config()
    res = walk_forward(rows, val | test, p, proxy=proxy, train_days=c.dc.train_days, features=True, boot=boot)
    is_val = np.isin(res["season"], sorted(val))
    pp = fit_pipeline(subset(res, is_val))
    test_res = subset(res, ~is_val)
    fin = apply_pipeline(pp, test_res)
    rep = forecast_report(test_res, fin)
    rep["pipeline"] = {"weights": pp.weights, "w_market": pp.w_market, "w_market_o25": pp.w_market_o25,
                       "isotonic_used": pp.calibration_used}
    if boot:
        rep["bets"] = simulate_bets(test_res, fin, pp, min_score=min_score)
    return rep


async def run(leagues: list[str], n_test: int, do_tune: bool, promote: bool, *, boot: int = 0,
              min_score: float = 0.0, log=print) -> dict:
    from app.core import db
    from app.models.demo_history import LEAGUE as DEMO, ensure_demo_history

    db.init_engine()
    await db.create_all()
    if DEMO in leagues:
        async with db.session_factory()() as s:
            await ensure_demo_history(s, utcnow().date())
    baseline = active_params()
    reports, cand_all, base_all = {}, [], []
    for league in leagues:
        rows = await load_rows(league)
        if not rows:
            log(f"{league}: no history (run `python -m app.models.history --leagues {league}` first)")
            continue
        test, val, warm = plan(rows, n_test, log)
        log(f"{league}: {len(rows)} matches · warm-up {', '.join(warm)} · validation {', '.join(sorted(val))} "
            f"· test {', '.join(sorted(test))}")
        proxy = dc.fit_shot_proxy([r for r in rows if r.season < min(val)])
        xg_cov = sum(r.home_xg is not None for r in rows) / len(rows)
        log(f"  xG source: Understat on {xg_cov:.0%} of matches; shot proxy "
            + (f"goals = {proxy[0]:.3f}*SoT + {proxy[1]:.3f}*other shots" if proxy else "unavailable"))
        candidate = tune(rows, val, baseline, proxy=proxy, train_days=models_config().dc.train_days, log=log) \
            if do_tune else baseline
        rep = evaluate_params(rows, val, test, candidate, proxy=proxy, boot=boot, min_score=min_score)
        entry = {"league": league, "test_seasons": sorted(test), "validation_seasons": sorted(val),
                 "params": asdict(candidate), "version": candidate.version, "report": rep,
                 "xg_coverage": round(xg_cov, 3), "shot_proxy": proxy}
        final = rep["models"]["final_with_market"]
        cand_all.append((rep["n"], rep["models"]["ensemble_calibrated"]))
        if candidate != baseline:
            rb = evaluate_params(rows, val, test, baseline, proxy=proxy, boot=0, min_score=min_score)
            entry["baseline"] = {"version": baseline.version,
                                 "model": {k: rb["models"]["ensemble_calibrated"][k] for k in ("rps", "log_loss")}}
            base_all.append((rb["n"], rb["models"]["ensemble_calibrated"]))
        reports[league] = entry
        _print(entry, log)
        save_backtest_summary(league, {
            "at": datetime.now(UTC).isoformat(), "version": candidate.version, "test_seasons": sorted(test),
            "n": rep["n"],
            "blend": {k: rep["models"]["ensemble_calibrated"][k] for k in ("rps", "log_loss", "brier", "accuracy")},
            "final": {k: final[k] for k in ("rps", "log_loss", "brier", "accuracy")},
            "market": rep.get("vs_market", {}).get("market_closing"),
            "pipeline": rep["pipeline"],
            "bets": (rep.get("bets") or {}).get("all"),
        })
    if base_all:
        def pooled(xs):
            n = sum(k for k, _ in xs)
            return {m: sum(k * v[m] for k, v in xs) / n for m in ("rps", "log_loss")}
        cm, bm = pooled(cand_all), pooled(base_all)
        promoted = record(candidate, cm, bm, {"leagues": leagues, "test_seasons": n_test}, promote)
        verdict = "PROMOTED" if promoted else ("passes the gate (rerun with --promote)"
                                               if cm["rps"] < bm["rps"] else "kept the active model (candidate not better)")
        log(f"\nGate: candidate RPS {cm['rps']:.5f} / log loss {cm['log_loss']:.5f} vs active "
            f"RPS {bm['rps']:.5f} / log loss {bm['log_loss']:.5f} -> {verdict}")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORT_DIR / f"backtest_{'-'.join(leagues)}_{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    path.write_text(json.dumps(reports, indent=2, default=str))
    log(f"Report: {path}")
    return reports


def _print(entry: dict, log) -> None:
    rep = entry["report"]
    pl = rep["pipeline"]
    log(f"  {rep['n']} test matches · model {entry['version']} · ensemble weights "
        + ", ".join(f"{k} {v:.1f}" for k, v in pl["weights"].items())
        + f" · market blend w={pl['w_market']:g} (O/U {pl['w_market_o25']:g})"
        + f" · isotonic {', '.join(k for k, v in (pl.get('isotonic_used') or {}).items() if v) or 'not used'}")
    log(f"  {'stage':<22}{'RPS':>9}{'log loss':>10}{'Brier':>9}{'acc':>7}{'ECE':>8}")
    for name, m in rep["models"].items():
        log(f"  {name:<22}{m['rps']:>9.4f}{m['log_loss']:>10.4f}{m['brier']:>9.4f}{m['accuracy']:>7.3f}"
            f"{m['calibration']['ece']:>8.4f}")
    vm = rep.get("vs_market")
    if vm:
        log(f"  closing market on {vm['n']} matches: RPS {vm['market_closing']['rps']:.4f}")
    o = rep["over_2_5"]
    log(f"  over 2.5 log loss: DC {o['dixon_coles']:.4f} · calibrated {o['calibrated']:.4f} · final "
        f"{o['final_with_market']:.4f}" + (f" · market {o['market_closing']:.4f}" if "market_closing" in o else ""))
    b = rep.get("bets")
    if b and b["all"]["n"]:
        a = b["all"]
        log(f"  bets (EV_low > 0): {a['n']} · hit {a['hit_rate']:.1%} · avg odds {a['avg_odds']:.2f} · "
            f"P/L {a['pl_units']:+.1f}u · ROI {a['roi']:+.1%} (quarter-Kelly {a['roi_kelly']:+.1%}) · "
            f"CLV {a['avg_clv']:+.2%} · beat close {a['beat_close']:.0%}")
        for tier, t in b["by_tier"].items():
            if t["n"]:
                log(f"    {tier:<12} n={t['n']:<5} ROI {t['roi']:+.1%}  CLV {t['avg_clv']:+.2%}")
    elif b:
        log("  bets: none passed the EV_low gate")
    if "baseline" in entry:
        bm = entry["baseline"]["model"]
        log(f"  active model ({entry['baseline']['version']}): RPS {bm['rps']:.4f} · log loss {bm['log_loss']:.4f}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Walk-forward backtest of the full forecasting pipeline.")
    ap.add_argument("--leagues", nargs="+", default=["E0"])
    ap.add_argument("--demo", action="store_true", help="backtest the synthetic demo league")
    ap.add_argument("--test-seasons", type=int, default=5)
    ap.add_argument("--tune", action="store_true", help="grid-search Elo / Dixon-Coles on validation seasons")
    ap.add_argument("--promote", action="store_true", help="make the tuned model active if it beats the current one")
    ap.add_argument("--bets", type=int, nargs="?", const=30, default=0, metavar="BOOTSTRAP",
                    help="replay the bet rule (needs bootstrap sigma; default 30 resamples per refit)")
    ap.add_argument("--min-score", type=float, default=0.0, help="only count bets with at least this score")
    a = ap.parse_args()
    asyncio.run(run(["DEMO"] if a.demo else a.leagues, a.test_seasons, a.tune, a.promote,
                    boot=a.bets, min_score=a.min_score))


if __name__ == "__main__":
    main()
