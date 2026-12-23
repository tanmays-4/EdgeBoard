"""Production modelling: nightly fits, per-match predictions, in-play view, recompute hooks.

* `fit_league`     Elo over the whole history (ordered logit refitted on all of it),
                   Dixon-Coles on the last `train_days` with time decay, and
                   `bootstrap` resamples for the uncertainty sigma. Stored in model_fits.
* `prediction_for` the latest pre-match prediction for a match, computed from the
                   league's latest fit and cached in `predictions`. A prediction made
                   before kick-off is frozen from kick-off on, so a finished match never
                   shows a forecast that already knew its result.
* `invalidate`     hook for changed inputs (lineups, injuries; odds from step 4): drops
                   the cached pre-kick-off prediction so the next read recomputes it.
* `live_view`      in-play probabilities from the frozen pre-match rates and the live state.

Sigma: each bootstrap fit gives its own score matrix and markets; sigma is the
standard deviation of each market probability across them. For the blended 1X2,
sigma = w * sigma_DC (Elo has no sampling distribution here, so it is held fixed).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import as_aware_utc, utcnow
from app.data.schema import EventRow, HistMatch, InjuryRow, Match, ModelFit, PredictionRow
from app.models import dixon_coles as dc
from app.models.config import models_config
from app.models.elo import EloModel, ordered_logit_probs, outcome
from app.models.ensemble import lgbm_from_string, lgbm_to_string, train_lgbm
from app.models.features import FeatureBuilder
from app.models.inplay import live_probabilities
from app.models.markets import all_markets
from app.models.model_registry import ModelParams, active_params, load
from app.models.pipeline import Pipeline, fit_pipeline, walk_forward
from app.models.team_names import resolve
from app.news.text import fold
from app.odds.service import odds_movement_1x2

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- fitting
def _elo_from_history(rows: list[HistMatch], p: ModelParams) -> EloModel:
    """Run Elo over all rows in date order and fit the 1X2 ordered logit on every match."""
    c = models_config().elo
    elo = EloModel(k=p.elo_k, home_advantage=p.elo_home, season_regression=p.elo_regression,
                   initial=c.initial, promoted_rating=c.promoted_rating)
    xs, ys = [], []
    for r in rows:
        elo.new_season(r.season)
        xs.append(elo.diff(r.home, r.away) / 400.0)
        ys.append(outcome(r.hg, r.ag))
        elo.update(r.home, r.away, r.hg, r.ag)
    elo.fit_logit(xs, ys)
    return elo


def _fit_sync(rows: list[HistMatch], p: ModelParams, n_boot: int, today: date) -> tuple[dict, dict, int]:
    """All CPU-heavy fitting for one league (runs in a worker thread).

    1. Elo over all history; Dixon-Coles on the last `train_days` + bootstrap resamples.
    2. Out-of-sample base forecasts (walk-forward) for the last two complete seasons and the
       current one -> ensemble weights, guarded isotonic calibration, market-blend weights and
       the calibration tables used by the bet score.
    3. LightGBM trained on pre-match features of every historical match.
    """
    cfg = models_config().dc
    elo = _elo_from_history(rows, p)
    last = rows[-1].date
    train = [r for r in rows if r.date >= last - timedelta(days=cfg.train_days)]
    proxy = dc.fit_shot_proxy(rows)
    data = dc.prepare(train, today, xi=p.xi, xg_weight=p.xg_weight, proxy=proxy)
    point = dc.fit(data, l2=p.l2)
    boots = dc.bootstrap(data, point, n_boot, l2=p.l2)

    seasons = sorted({r.season for r in rows})
    pipe = None
    if len(seasons) >= 4:
        window = set(seasons[-3:])
        res = walk_forward(rows, window, p, proxy=proxy, train_days=cfg.train_days, features=True)
        if len(res["y"]) >= 300:
            pipe = fit_pipeline(res).to_json()
    fb = FeatureBuilder(EloModel(k=p.elo_k, home_advantage=p.elo_home, season_regression=p.elo_regression), proxy)
    X, y = [], []
    for r in rows:
        fb.elo.new_season(r.season)
        X.append(fb.features(r))
        y.append(outcome(r.hg, r.ag))
        fb.update(r)
        fb.elo.update(r.home, r.away, r.hg, r.ag)
    lgbm = train_lgbm(np.array(X), np.array(y))
    params = {
        "elo": {"k": elo.k, "home": elo.home_advantage, "ratings": {k: round(v, 2) for k, v in elo.ratings.items()},
                "logit": list(elo.logit), "promoted_rating": elo.promoted_rating, "season": elo.season,
                "regression": p.elo_regression},
        "dc": point.to_json(), "dc_weight": p.dc_weight, "xi": p.xi, "xg_weight": p.xg_weight, "l2": p.l2,
        "proxy": list(proxy) if proxy else None, "history_from": rows[0].date.isoformat(),
        "history_to": last.isoformat(),
        "xg_coverage": round(sum(r.home_xg is not None for r in train) / len(train), 3),
        "pipeline": pipe,
        "lgbm": lgbm_to_string(lgbm) if lgbm is not None else None,
    }
    bootstrap = {"attack": [b.attack.round(4).tolist() for b in boots],
                 "defence": [b.defence.round(4).tolist() for b in boots],
                 "home": [round(b.home, 4) for b in boots], "rho": [round(b.rho, 4) for b in boots]}
    return params, bootstrap, len(train)


async def fit_league(s: AsyncSession, league: str, *, params: ModelParams | None = None,
                     n_boot: int | None = None, today: date | None = None) -> ModelFit | None:
    """Fit Elo, Dixon-Coles (+ bootstrap), LightGBM and the ensemble pipeline for one league."""
    p = params or active_params()
    rows = list((await s.scalars(select(HistMatch).where(HistMatch.league == league)
                                 .order_by(HistMatch.date, HistMatch.id))).all())
    if len(rows) < 200:
        return None
    n = n_boot if n_boot is not None else models_config().dc.bootstrap
    fitted, boots, trained = await asyncio.to_thread(_fit_sync, rows, p, n, today or utcnow().date())
    fit = ModelFit(league=league, version=p.version, trained_matches=trained, params=fitted, bootstrap=boots)
    s.add(fit)
    await s.commit()
    _FEATURES.pop(fit.id, None)
    return fit


async def latest_fit(s: AsyncSession, league: str) -> ModelFit | None:
    return await s.scalar(select(ModelFit).where(ModelFit.league == league)
                          .order_by(ModelFit.fitted_at.desc(), ModelFit.id.desc()).limit(1))


async def prune_fits(s: AsyncSession, keep: int = 3) -> None:
    """Keep the last `keep` fits per league (bootstrap samples are bulky)."""
    leagues = (await s.scalars(select(ModelFit.league).distinct())).all()
    for lg in leagues:
        ids = (await s.scalars(select(ModelFit.id).where(ModelFit.league == lg)
                               .order_by(ModelFit.fitted_at.desc(), ModelFit.id.desc()).offset(keep))).all()
        if ids:
            await s.execute(delete(ModelFit).where(ModelFit.id.in_(ids)))
    await s.commit()


# --------------------------------------------------------------------------- predicting
def _flatten(mk: dict[str, Any]) -> dict[str, float]:
    """Market probabilities as flat keys (used for sigma): 1x2.home, totals.2.5.over, ah.-0.5.home.win ..."""
    out = {f"1x2.{k}": v for k, v in mk["1x2"].items()}
    for line, d in mk["totals"].items():
        out[f"totals.{line}.over"], out[f"totals.{line}.under"] = d["over"], d["under"]
    out["btts.yes"], out["btts.no"] = mk["btts"]["yes"], mk["btts"]["no"]
    for line, sides in mk["asian_handicap"].items():
        for side, settle in sides.items():
            for k, v in settle.items():
                out[f"ah.{line}.{side}.{k}"] = v
    for k, v in mk["double_chance"].items():
        out[f"dc.{k}"] = v
    return out


# Feature state after replaying a league's history, cached per fit (team form, rest, Elo).
_FEATURES: dict[int, FeatureBuilder] = {}


async def _feature_builder(s: AsyncSession, fit: ModelFit) -> FeatureBuilder:
    if fit.id in _FEATURES:
        return _FEATURES[fit.id]
    rows = list((await s.scalars(select(HistMatch).where(HistMatch.league == fit.league)
                                 .order_by(HistMatch.date, HistMatch.id))).all())
    P = fit.params

    def build() -> FeatureBuilder:
        elo = EloModel(k=P["elo"]["k"], home_advantage=P["elo"]["home"],
                       season_regression=P["elo"].get("regression", 0.8))
        fb = FeatureBuilder(elo, P.get("proxy"))
        for r in rows:
            elo.new_season(r.season)
            fb.update(r)
            elo.update(r.home, r.away, r.hg, r.ag)
        return fb

    fb = await asyncio.to_thread(build)
    if len(_FEATURES) > 16:
        _FEATURES.pop(next(iter(_FEATURES)))
    _FEATURES[fit.id] = fb
    return fb


ATTACK_LOSS = 0.6     # share of an absent player's chance contribution not replaced by the stand-in
DEFENCE_LOSS = 0.25   # extra goals conceded per unit of missing minutes share


def absence_adjustment(absences: list[dict]) -> dict[str, float]:
    """Strength changes for one team from confirmed absences.

    Each absent player carries a share of the team's chance creation g_i (goal involvement
    as a stand-in for xG share) and of its minutes m_i. Then

        attack  += ln(1 - 0.6 * min(sum g_i, 0.8))      (lambda scales by 1 - 0.6 * sum g)
        defence += ln(1 + 0.25 * min(sum m_i, 0.6))     (goals conceded scale up with missing minutes)

    so losing a striker with 30% of the goal involvement cuts expected goals by 18%.
    """
    g = min(sum(a.get("goal_share", 0.0) for a in absences), 0.8)
    m = min(sum(a.get("minutes_share", 0.0) for a in absences), 0.6)
    return {"attack": math.log(1 - ATTACK_LOSS * g), "defence": math.log(1 + DEFENCE_LOSS * m)}


def _adjusted(params: dc.DCParams, adj: dict[str, dict[str, float]], names: dict[str, str]) -> dc.DCParams:
    """Copy of the Dixon-Coles parameters with per-team attack/defence shifts applied."""
    att, dfn = params.attack.copy(), params.defence.copy()
    extra_teams, extra_att, extra_def = [], [], []
    for side, d in adj.items():
        name = names[side]
        i = params.index.get(name)
        if i is None:
            a0, d0, _ = params.team(name)
            extra_teams.append(name)
            extra_att.append(a0 + d["attack"])
            extra_def.append(d0 + d["defence"])
        else:
            att[i] += d["attack"]
            dfn[i] += d["defence"]
    if extra_teams:
        return dc.DCParams(params.teams + extra_teams, np.concatenate([att, extra_att]),
                           np.concatenate([dfn, extra_def]), params.home, params.rho)
    return dc.DCParams(params.teams, att, dfn, params.home, params.rho)


def predict_from_fit(fit: ModelFit, home: str, away: str, *, features: np.ndarray | None = None,
                     absences: dict[str, list[dict]] | None = None) -> dict[str, Any]:
    """Full pre-match prediction for a fixture from a stored fit (pure function, no DB).

    1X2 = ensemble of Elo, Dixon-Coles and LightGBM (fitted weights; LightGBM dropped and the
    rest renormalised when no features are available), then the fitted calibration. Goals
    markets come from the Dixon-Coles score matrix (O/U 2.5 and BTTS calibrated when the
    guard kept isotonic). Confirmed absences shift Dixon-Coles strengths (absence_adjustment).
    """
    P = fit.params
    base = dc.DCParams.from_json(P["dc"])
    known = set(base.teams) | set(P["elo"]["ratings"])
    hn, an = resolve(home, known), resolve(away, known)
    warnings = []
    for name, mapped in ((home, hn), (away, an)):
        if mapped is None:
            warnings.append(f"{name} has no history in this league: using a promoted-team prior")
    h_key, a_key = hn or home, an or away
    names = {"home": h_key, "away": a_key}
    adj = {side: absence_adjustment(lst) for side, lst in (absences or {}).items() if lst}
    point = _adjusted(base, adj, names) if adj else base
    lam, mu = point.rates(h_key, a_key)
    max_goals = models_config().dc.max_goals
    m = dc.score_matrix(lam, mu, point.rho, max_goals)
    markets = all_markets(m)

    elo = EloModel(k=P["elo"]["k"], home_advantage=P["elo"]["home"], ratings=dict(P["elo"]["ratings"]),
                   promoted_rating=P["elo"].get("promoted_rating", 1420.0), logit=tuple(P["elo"]["logit"]))
    p_elo = ordered_logit_probs(elo.diff(h_key, a_key) / 400.0, *elo.logit)
    p_dc = np.array([markets["1x2"]["home"], markets["1x2"]["draw"], markets["1x2"]["away"]])
    p_lgbm = None
    if P.get("lgbm") and features is not None:
        p_lgbm = _booster(fit).predict(features[None, :])[0]

    pipe = Pipeline.from_json(P["pipeline"]) if P.get("pipeline") else None
    if pipe is not None:
        preds = {"elo": p_elo, "dc": p_dc, **({"lgbm": p_lgbm} if p_lgbm is not None else {})}
        w = {k: v for k, v in pipe.weights.items() if k in preds}
        tot = sum(w.values()) or 1.0
        w = {k: v / tot for k, v in w.items()}
        p_model = pipe.iso.apply(sum(w[k] * preds[k] for k in w))[0]
        o25 = markets["totals"]["2.5"]["over"]
        cal_o = pipe.iso_o25.apply(np.array([[o25, 1 - o25]]))[0]
        markets["totals"]["2.5"] = {"over": float(cal_o[0]), "under": float(cal_o[1]), "push": 0.0}
        bt = pipe.iso_btts.apply(np.array([[markets["btts"]["yes"], markets["btts"]["no"]]]))[0]
        markets["btts"] = {"yes": float(bt[0]), "no": float(bt[1])}
        w_dc = w.get("dc", 0.0)
        market_weights = {"1x2": pipe.w_market, "totals": pipe.w_market_o25, "btts": 1.0, "ah": 1.0}
        tables = pipe.tables
    else:
        w = {"dc": float(P["dc_weight"]), "elo": 1 - float(P["dc_weight"])}
        p_model = w["dc"] * p_dc + w["elo"] * p_elo
        w_dc = w["dc"]
        market_weights = {"1x2": 1.0, "totals": 1.0, "btts": 1.0, "ah": 1.0}
        tables = {}

    # Bootstrap: one set of markets per resample -> std of every probability.
    Bt = fit.bootstrap
    samples = []
    k = models_config().dc.sigma_samples
    for att, dfn, home_adv, rho in zip(Bt["attack"][:k], Bt["defence"][:k], Bt["home"][:k], Bt["rho"][:k],
                                       strict=False):
        bp = dc.DCParams(base.teams, np.asarray(att), np.asarray(dfn), float(home_adv), float(rho))
        if adj:
            bp = _adjusted(bp, adj, names)
        bl, bm = bp.rates(h_key, a_key)
        samples.append(_flatten(all_markets(dc.score_matrix(bl, bm, bp.rho, max_goals))))
    sigma: dict[str, float] = {}
    if samples:
        for k in samples[0]:
            sigma[k] = float(np.std([smp[k] for smp in samples], ddof=1)) if len(samples) > 1 else 0.0
        for k in ("home", "draw", "away"):
            sigma[f"1x2.{k}"] = w_dc * sigma[f"1x2.{k}"]   # only the Dixon-Coles part is resampled
    markets["1x2"] = {"home": float(p_model[0]), "draw": float(p_model[1]), "away": float(p_model[2])}

    def team(name, mapped):
        a, d, _ = point.team(mapped or name)
        return {"model_name": mapped, "known": mapped is not None, "elo": round(elo.rating(mapped or name), 1),
                "attack": round(a, 3), "defence": round(d, 3)}

    hist_to = date.fromisoformat(P["history_to"])
    if (utcnow().date() - hist_to).days > 60:
        warnings.append(f"Model history ends on {hist_to.isoformat()}: ratings may be out of date")
    three = lambda v: {"home": float(v[0]), "draw": float(v[1]), "away": float(v[2])}  # noqa: E731
    return {
        "league": fit.league, "model_version": fit.version, "fit_id": fit.id,
        "fitted_at": as_aware_utc(fit.fitted_at).isoformat(), "trained_matches": fit.trained_matches,
        "xg_source": {"understat_share": P.get("xg_coverage", 0), "shot_proxy": P.get("proxy"),
                      "xg_weight": P["xg_weight"]},
        "teams": {"home": team(home, hn), "away": team(away, an)},
        "expected_goals": {"home": round(lam, 4), "away": round(mu, 4)},
        "rho": round(point.rho, 4),
        "1x2": {"blend": markets["1x2"], "dc_weight": w_dc, "weights": {k: round(v, 3) for k, v in w.items()},
                "calibrated": bool(pipe and pipe.calibration_used and pipe.calibration_used.get("1x2")),
                "dixon_coles": three(p_dc), "elo": three(p_elo),
                **({"lightgbm": three(p_lgbm)} if p_lgbm is not None else {})},
        "markets": markets,
        "market_weights": market_weights,
        "calibration_tables": tables,
        "sigma": {k: round(v, 5) for k, v in sigma.items()},
        "bootstrap_samples": len(samples),
        "absences": {side: {"players": lst, "attack_change": round(math.exp(adj[side]["attack"]) - 1, 4),
                            "conceding_change": round(math.exp(adj[side]["defence"]) - 1, 4)}
                     for side, lst in (absences or {}).items() if lst and side in adj},
        "warnings": warnings,
    }


_BOOSTERS: dict[int, Any] = {}


def _booster(fit: ModelFit):
    if fit.id not in _BOOSTERS:
        if len(_BOOSTERS) > 16:
            _BOOSTERS.pop(next(iter(_BOOSTERS)))
        _BOOSTERS[fit.id] = lgbm_from_string(fit.params["lgbm"])
    return _BOOSTERS[fit.id]


def league_for_match(m: Match) -> str | None:
    """football-data league code for a match's competition, if we model it."""
    if m.sport != "football":
        return None
    return models_config().league_for(m.competition.provider_id)


def _inputs_hash(fit_id: int, m: Match, absences: dict, movement: tuple[float, float]) -> str:
    """Prediction inputs: the fit, the teams, confirmed absences and the odds movement (rounded)."""
    mv = tuple(None if math.isnan(x) else round(x, 3) for x in movement)
    blob = json.dumps([fit_id, m.home_team.name, m.away_team.name, absences, mv], sort_keys=True, default=str)
    return hashlib.sha1(blob.encode()).hexdigest()


async def _absences(s: AsyncSession, m: Match) -> dict[str, list[dict]]:
    """Confirmed absences (status 'out') with each player's share of goal involvement and minutes."""
    rows = (await s.scalars(select(InjuryRow).where(InjuryRow.match_id == m.id, InjuryRow.status == "out"))).all()
    if not rows:
        return {}
    from app.data.registry import get_registry

    provider = get_registry().origin(m)
    out: dict[str, list[dict]] = {}
    for side in ("home", "away"):
        names = [r.player for r in rows if r.side == side]
        if not names:
            continue
        try:
            shares = await provider.player_shares(m, side) if provider is not None else {}
        except Exception:  # noqa: BLE001 - missing share data means no adjustment, not an error
            shares = {}
        lst = []
        for name in names:
            sh = _find_share(shares, name)
            if sh:
                lst.append({"player": name, **sh})
        if lst:
            out[side] = lst
    return out


def _find_share(shares: dict[str, dict], name: str) -> dict | None:
    """Match an injury-list name to a stats name (exact, folded, or same surname and initial)."""
    if name in shares:
        return shares[name]
    f = fold(name)
    for k, v in shares.items():
        if fold(k) == f:
            return v
    parts = f.split()
    for k, v in shares.items():
        kp = fold(k).split()
        if parts and kp and parts[-1] == kp[-1] and parts[0][:1] == kp[0][:1]:
            return v
    return None


_LOCKS: dict[int, asyncio.Lock] = {}


async def prediction_for(s: AsyncSession, m: Match) -> tuple[dict[str, Any] | None, str | None, bool]:
    """(payload, reason_if_unavailable, frozen_before_kickoff).

    Serialised per match: two requests arriving together compute the prediction once
    (the second finds the first one's cached row) instead of racing to insert it.
    """
    lock = _LOCKS.setdefault(m.id, asyncio.Lock())
    async with lock:
        return await _prediction_for(s, m)


async def _store(s: AsyncSession, m: Match, cached: PredictionRow | None, fit: ModelFit, h: str,
                 payload: dict[str, Any]) -> None:
    """Cache a freshly computed prediction (a concurrent writer winning the race is fine)."""
    if cached is None:
        cached = PredictionRow(match_id=m.id)
        s.add(cached)
    cached.model_version, cached.fit_id, cached.inputs_hash = fit.version, fit.id, h
    cached.computed_at, cached.payload = utcnow(), payload
    try:
        await s.commit()
    except IntegrityError:
        await s.rollback()


async def _other_sport(s: AsyncSession, m: Match) -> tuple[dict[str, Any] | None, str | None, bool]:
    """Basketball (ratings + normal margin) and cricket (ball-by-ball Monte Carlo) predictions,
    with the same cache and kick-off freeze as football."""
    if m.sport == "basketball":
        from app.models import basketball_service as svc
    else:
        from app.models import cricket_service as svc
    league = svc.league_for(m)
    if league is None:
        return None, f"No {m.sport} model for this competition yet.", False
    cached = await s.get(PredictionRow, m.id)
    kicked_off = utcnow() >= m.kickoff_utc
    if cached is not None and kicked_off and cached.computed_at <= m.kickoff_utc:
        return cached.payload, None, True
    fit = await svc.latest_fit(s, league)
    if fit is None:
        return None, "The model for this competition has not been fitted yet (runs nightly).", False
    h = hashlib.sha1(json.dumps([fit.id, m.home_team.name, m.away_team.name, m.venue,
                                 (m.details or {}).get("toss")], default=str).encode()).hexdigest()
    if cached is not None and cached.inputs_hash == h:
        return cached.payload, None, cached.computed_at <= m.kickoff_utc
    payload = await asyncio.to_thread(svc.predict, fit, m.home_team.name, m.away_team.name, **svc.extra_inputs(m))
    if kicked_off:
        payload["warnings"].append("Computed after kick-off with the latest fit (no earlier prediction was stored).")
    await _store(s, m, cached, fit, h, payload)
    return payload, None, not kicked_off


async def _prediction_for(s: AsyncSession, m: Match) -> tuple[dict[str, Any] | None, str | None, bool]:
    if m.sport != "football":
        return await _other_sport(s, m)
    league = league_for_match(m)
    if league is None:
        return None, "No model for this competition yet (history is downloaded for the major leagues).", False
    cached = await s.get(PredictionRow, m.id)
    kicked_off = utcnow() >= m.kickoff_utc
    if cached is not None and kicked_off and cached.computed_at <= m.kickoff_utc:
        return cached.payload, None, True  # frozen at kick-off
    fit = await latest_fit(s, league)
    if fit is None:
        return None, "The model for this league has not been fitted yet (runs nightly).", False
    absences = await _absences(s, m)
    movement = await odds_movement_1x2(s, m.id)
    h = _inputs_hash(fit.id, m, absences, movement)
    if cached is not None and cached.inputs_hash == h:
        return cached.payload, None, cached.computed_at <= m.kickoff_utc
    feats = None
    if fit.params.get("lgbm"):
        fb = await _feature_builder(s, fit)
        known = set(fit.params["dc"]["teams"]) | set(fit.params["elo"]["ratings"])
        virtual = SimpleNamespace(home=resolve(m.home_team.name, known) or m.home_team.name,
                                  away=resolve(m.away_team.name, known) or m.away_team.name,
                                  date=m.kickoff_utc.date(), odds=None)
        feats = fb.features(virtual, movement=movement)
    payload = await asyncio.to_thread(predict_from_fit, fit, m.home_team.name, m.away_team.name,
                                      features=feats, absences=absences)
    payload["backtest"] = load().get("backtests", {}).get(league)
    if kicked_off:
        payload["warnings"].append("Computed after kick-off with the latest fit (no earlier prediction was stored).")
    await _store(s, m, cached, fit, h, payload)
    return payload, None, not kicked_off


async def invalidate(s: AsyncSession, match_id: int) -> None:
    """Inputs changed (lineups, injuries, later odds): recompute on next read, unless already frozen."""
    m = await s.get(Match, match_id)
    if m is not None and utcnow() < m.kickoff_utc:
        await s.execute(delete(PredictionRow).where(PredictionRow.match_id == match_id))


async def live_view(s: AsyncSession, m: Match, payload: dict[str, Any]) -> dict[str, Any] | None:
    """In-play probabilities from the pre-match model and the live state (sport-specific)."""
    if m.state == "live" and m.sport == "basketball":
        from app.models import basketball_service

        return basketball_service.live_view(m, payload)
    if m.state == "live" and m.sport == "cricket":
        from app.models import cricket_service

        fit = await s.get(ModelFit, payload.get("fit_id"))
        return await asyncio.to_thread(cricket_service.live_view, fit, m, payload) if fit else None
    if m.state != "live" or m.sport != "football" or m.home_score is None or m.away_score is None:
        return None
    reds = {"home": 0, "away": 0}
    rows = (await s.scalars(select(EventRow).where(EventRow.match_id == m.id,
                                                   EventRow.kind.in_(("red", "second_yellow"))))).all()
    for e in rows:
        reds[e.side] += 1
    minute = 45.0 if m.status_short == "HT" else float(m.minute or 0)
    eg = payload["expected_goals"]
    lv = live_probabilities(eg["home"], eg["away"], minute, m.home_score, m.away_score, reds["home"], reds["away"])
    lv["score"] = {"home": m.home_score, "away": m.away_score}
    lv["red_cards"] = reds
    return lv


# --------------------------------------------------------------------------- batch
async def refit_all(s: AsyncSession, *, n_boot: int | None = None) -> dict[str, int]:
    """Fit every league that has history; returns {league: trained matches}."""
    leagues = (await s.scalars(select(HistMatch.league).distinct())).all()
    out = {}
    for lg in leagues:
        fit = await fit_league(s, lg, n_boot=n_boot)
        if fit is not None:
            out[lg] = fit.trained_matches
    await prune_fits(s)
    return out


async def precompute_upcoming(s: AsyncSession, days: int = 7) -> int:
    """Refresh predictions for modelled football matches kicking off in the next `days`."""
    now = utcnow()
    rows = (await s.scalars(select(Match).where(Match.kickoff_utc > now,
                                                Match.kickoff_utc <= now + timedelta(days=days)))).unique().all()
    n = 0
    for m in rows:
        if m.sport == "football" and league_for_match(m) is None:
            continue
        await invalidate(s, m.id)
        payload, _, _ = await prediction_for(s, m)
        n += payload is not None
    return n


async def has_fit(s: AsyncSession, league: str) -> bool:
    return bool(await s.scalar(select(func.count()).select_from(ModelFit).where(ModelFit.league == league)))
