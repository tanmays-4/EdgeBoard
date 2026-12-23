"""The full football forecasting pipeline, shared by the backtest and the nightly fit.

walk_forward   out-of-sample base forecasts for every match in a set of seasons: Elo,
               Dixon-Coles (weekly refits, optional bootstrap sigma) and LightGBM
               (retrained at the start of each season on all earlier matches), plus the
               market and price data needed downstream. Nothing uses information from
               after a match's kick-off.
fit_pipeline   learns the ensemble weights, per-outcome isotonic calibration, market
               blend weights and calibration tables from out-of-sample forecasts.
apply_pipeline turns base forecasts into final probabilities.
simulate_bets  replays the bet-selection rule (EV_low gate + score) on historical prices.

Bet timing in the simulation: just before kick-off, at the best closing price across
books (football-data.co.uk "Max" closing columns). Everything the forecast uses is known
then, including the opening-to-closing odds-movement feature. Closing-line value (CLV)
is measured against Pinnacle's de-vigged closing price: CLV = odds_taken * p_close_fair - 1.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

import numpy as np

from app.models import dixon_coles as dc
from app.models import metrics as M
from app.models.elo import EloModel, ordered_logit_probs, outcome
from app.models.ensemble import (
    Isotonic,
    binary_to_2col,
    calibration_reliability,
    combine,
    lgbm_predict,
    reliability_table,
    train_lgbm,
    tune_market_weight,
    tune_weights,
)
from app.models.features import FeatureBuilder
from app.models.markets import one_x_two
from app.models.model_registry import ModelParams
from app.scoring import bets as B
from app.scoring.odds import devig_shin

REFIT_DAYS = 7
NAN3 = [math.nan] * 3


def _shin(odds) -> np.ndarray | None:
    return devig_shin(odds) if odds else None


def _close(r) -> dict:
    return ((r.odds or {}).get("close") or {}) if hasattr(r, "odds") else {}


def market_close(r) -> tuple[list[float], float]:
    """Pinnacle (else market-average) closing 1X2 and P(over 2.5), Shin de-vigged; NaN if absent."""
    c = _close(r)
    x = _shin(c.get("pinnacle") or c.get("avg"))
    ou = _shin(c.get("ou25_pinnacle") or c.get("ou25_avg"))
    return (x.tolist() if x is not None else NAN3), (float(ou[0]) if ou is not None else math.nan)


def best_close(r) -> tuple[list[float], list[float]]:
    """Best closing price per outcome: the 'Max' column, else the best of the books stored."""
    c = _close(r)
    books = [c[k] for k in ("max", "pinnacle", "avg", "b365") if c.get(k)]
    x = [max(b[i] for b in books) for i in range(3)] if books else NAN3
    ou_books = [c[k] for k in ("ou25_max", "ou25_pinnacle", "ou25_avg") if c.get(k)]
    ou = [max(b[i] for b in ou_books) for i in range(2)] if ou_books else [math.nan] * 2
    return x, ou


def market_quality_hist(r) -> dict:
    """Coverage (the 'avg' column aggregates many books), agreement (Pinnacle vs average) and sharp presence."""
    c = _close(r)
    p, a = _shin(c.get("pinnacle")), _shin(c.get("avg"))
    spread = float(np.abs(p - a).mean()) if p is not None and a is not None else None
    n = 8 if c.get("avg") else sum(1 for k in ("pinnacle", "b365") if c.get(k))
    return B.market_quality(n_books=n, spread=spread, sharp=c.get("pinnacle") is not None)


def walk_forward(rows: list, test_seasons: set[str], p: ModelParams, *, proxy, train_days: int,
                 max_goals: int = 10, elo_only: bool = False, features: bool = False,
                 boot: int = 0) -> dict[str, np.ndarray]:
    """Out-of-sample base forecasts for every match in `test_seasons` (rows must be date-sorted)."""
    ords = [r.date.toordinal() for r in rows]
    elo = EloModel(k=p.elo_k, home_advantage=p.elo_home, season_regression=p.elo_regression)
    fb = FeatureBuilder(elo, proxy) if features else None
    lx: list[float] = []
    ly: list[int] = []
    X_hist: list[np.ndarray] = []
    lgbm = None
    keys = ("season", "y", "elo", "dc", "lgbm", "mkt", "mkt_o25", "best", "best_o25", "y_o25", "dc_o25",
            "dc_btts", "y_btts", "sig_dc", "sig_o25", "sig_btts", "known", "mq")
    out: dict[str, list] = {k: [] for k in keys}
    params: dc.DCParams | None = None
    boots: list[dc.DCParams] = []
    last_fit = None
    season = None
    for k, r in enumerate(rows):
        if r.season != season:
            elo.new_season(r.season)
            season = r.season
            if r.season in test_seasons:
                if len(lx) >= 200:
                    elo.fit_logit(lx, ly)
                if fb is not None:
                    lgbm = train_lgbm(np.array(X_hist), np.array(ly[: len(X_hist)]))
        x = elo.diff(r.home, r.away) / 400.0
        y = outcome(r.hg, r.ag)
        feats = fb.features(r) if fb is not None else None
        if r.season in test_seasons:
            out["season"].append(r.season)
            out["y"].append(y)
            out["elo"].append(ordered_logit_probs(x, *elo.logit))
            out["lgbm"].append(lgbm_predict(lgbm, feats[None, :])[0] if lgbm is not None else NAN3)
            if not elo_only:
                if params is None or (r.date - last_fit).days >= REFIT_DAYS:
                    lo = bisect.bisect_left(ords, ords[k] - train_days)
                    hi = bisect.bisect_left(ords, ords[k])
                    data = dc.prepare(rows[lo:hi], r.date, xi=p.xi, xg_weight=p.xg_weight, proxy=proxy)
                    params = dc.fit(data, l2=p.l2, init=_warm_start(params, data.teams))
                    boots = dc.bootstrap(data, params, boot, l2=p.l2) if boot else []
                    last_fit = r.date
                lam, mu = params.rates(r.home, r.away)
                m = dc.score_matrix(lam, mu, params.rho, max_goals)
                x12 = one_x_two(m)
                i, j = np.indices(m.shape)
                out["dc"].append([x12["home"], x12["draw"], x12["away"]])
                out["dc_o25"].append(float(m[i + j > 2.5].sum()))
                out["dc_btts"].append(float(m[1:, 1:].sum()))
                out["known"].append(r.home in params.index and r.away in params.index)
                if boots:
                    samples = []
                    for b in boots:
                        bl, bm = b.rates(r.home, r.away)
                        bmx = dc.score_matrix(bl, bm, b.rho, max_goals)
                        bx = one_x_two(bmx)
                        samples.append([bx["home"], bx["draw"], bx["away"], bmx[i + j > 2.5].sum(), bmx[1:, 1:].sum()])
                    sd = np.std(samples, axis=0, ddof=1)
                    out["sig_dc"].append(sd[:3])
                    out["sig_o25"].append(sd[3])
                    out["sig_btts"].append(sd[4])
                else:
                    out["sig_dc"].append(NAN3)
                    out["sig_o25"].append(math.nan)
                    out["sig_btts"].append(math.nan)
            mk, mo = market_close(r)
            bx, bo = best_close(r)
            out["mkt"].append(mk)
            out["mkt_o25"].append(mo)
            out["best"].append(bx)
            out["best_o25"].append(bo)
            out["mq"].append(market_quality_hist(r)["value"])
            out["y_o25"].append(int(r.hg + r.ag > 2.5))
            out["y_btts"].append(int(r.hg > 0 and r.ag > 0))
        if fb is not None:
            X_hist.append(feats)
            fb.update(r)
        lx.append(x)
        ly.append(y)
        elo.update(r.home, r.away, r.hg, r.ag)
    return {k: np.asarray(v) if k == "season" else np.asarray(v, float) for k, v in out.items()}


def _warm_start(prev: dc.DCParams | None, teams: list[str]) -> np.ndarray | None:
    """Initial vector for a refit: previous parameters by team name, zeros for newcomers."""
    if prev is None:
        return None
    att = np.array([prev.attack[prev.index[t]] if t in prev.index else 0.0 for t in teams])
    dfn = np.array([prev.defence[prev.index[t]] if t in prev.index else 0.0 for t in teams])
    return np.concatenate([att, dfn, [prev.home, prev.rho]])


def subset(res: dict[str, np.ndarray], mask: np.ndarray) -> dict[str, np.ndarray]:
    return {k: (v[mask] if len(v) == len(mask) else v) for k, v in res.items()}


# --------------------------------------------------------------------------- pipeline
class Identity:
    """Calibration that leaves probabilities unchanged (used when isotonic does not help)."""

    def apply(self, p: np.ndarray) -> np.ndarray:
        return np.atleast_2d(np.asarray(p, float))

    def to_json(self) -> dict | None:
        return None


def _cal_from_json(d: dict | None):
    return Identity() if d is None else Isotonic.from_json(d)


@dataclass
class Pipeline:
    weights: dict[str, float]
    iso: Isotonic | Identity
    w_market: float
    iso_o25: Isotonic | Identity
    w_market_o25: float
    iso_btts: Isotonic | Identity
    tables: dict[str, list[dict]]
    calibration_used: dict[str, bool] | None = None

    def to_json(self) -> dict:
        return {"weights": self.weights, "iso": self.iso.to_json(), "w_market": self.w_market,
                "iso_o25": self.iso_o25.to_json(), "w_market_o25": self.w_market_o25,
                "iso_btts": self.iso_btts.to_json(), "tables": self.tables,
                "calibration_used": self.calibration_used}

    @classmethod
    def from_json(cls, d: dict) -> Pipeline:
        return cls(d["weights"], _cal_from_json(d["iso"]), d["w_market"], _cal_from_json(d["iso_o25"]),
                   d["w_market_o25"], _cal_from_json(d["iso_btts"]), d["tables"], d.get("calibration_used"))


def _base(res) -> dict[str, np.ndarray]:
    preds = {"elo": res["elo"], "dc": res["dc"]}
    if not np.isnan(res["lgbm"]).any():
        preds["lgbm"] = res["lgbm"]
    return preds


def _calibrator(p: np.ndarray, y: np.ndarray, seasons: np.ndarray, loss) -> Isotonic | Identity:
    """Isotonic calibration only if it helps out of sample.

    Leave-one-season-out inside the fitting window: fit isotonic on the other seasons,
    apply it to the held-out one. If the pooled held-out loss beats the uncalibrated
    loss, fit on everything and use it; otherwise keep probabilities as they are.
    (Isotonic maps are flexible and overfit small samples, so this guard matters.)
    """
    uniq = sorted(set(seasons))
    if len(uniq) < 2 or len(y) < 300:
        return Identity()
    cv = np.zeros_like(p)
    for s in uniq:
        hold = seasons == s
        cv[hold] = Isotonic.fit(p[~hold], y[~hold]).apply(p[hold])
    return Isotonic.fit(p, y) if loss(cv, y) < loss(p, y) else Identity()


def fit_pipeline(res: dict[str, np.ndarray]) -> Pipeline:
    """Learn ensemble weights, (guarded) isotonic maps, market weights and reliability tables."""
    y = res["y"].astype(int)
    seasons = res["season"]
    preds = _base(res)
    w = tune_weights(preds, y)
    iso = _calibrator(combine(preds, w), y, seasons, M.rps)
    cal = iso.apply(combine(preds, w))
    w_mkt = tune_market_weight(cal, res["mkt"], y)
    final = _blend(cal, res["mkt"], w_mkt)
    y_o = (1 - res["y_o25"]).astype(int)         # column 0 = over
    iso_o = _calibrator(binary_to_2col(res["dc_o25"]), y_o, seasons, M.log_loss)
    cal_o = iso_o.apply(binary_to_2col(res["dc_o25"]))
    mo = np.where(np.isnan(res["mkt_o25"]), np.nan, res["mkt_o25"])
    w_mkt_o = tune_market_weight(cal_o, binary_to_2col(mo), y_o)
    final_o = _blend(cal_o, binary_to_2col(mo), w_mkt_o)
    iso_b = _calibrator(binary_to_2col(res["dc_btts"]), (1 - res["y_btts"]).astype(int), seasons, M.log_loss)
    tables = {"1x2": reliability_table(final, y), "totals": reliability_table(final_o, y_o),
              "btts": reliability_table(iso_b.apply(binary_to_2col(res["dc_btts"])), (1 - res["y_btts"]).astype(int))}
    used = {"1x2": isinstance(iso, Isotonic), "totals": isinstance(iso_o, Isotonic), "btts": isinstance(iso_b, Isotonic)}
    return Pipeline(w, iso, w_mkt, iso_o, w_mkt_o, iso_b, tables, used)


def _blend(p_model: np.ndarray, p_mkt: np.ndarray, w: float) -> np.ndarray:
    out = np.array(p_model, float, copy=True)
    has = ~np.isnan(p_mkt).any(axis=1)
    out[has] = w * p_model[has] + (1 - w) * p_mkt[has]
    return out


def apply_pipeline(pp: Pipeline, res: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Model (ensemble + isotonic) and final (blended with the market) probabilities."""
    preds = {k: v for k, v in _base(res).items() if k in pp.weights}
    model = pp.iso.apply(combine(preds, pp.weights))
    model_o = pp.iso_o25.apply(binary_to_2col(res["dc_o25"]))
    return {
        "ensemble_raw": combine(preds, pp.weights),
        "model": model,
        "final": _blend(model, res["mkt"], pp.w_market),
        "model_o25": model_o,
        "final_o25": _blend(model_o, binary_to_2col(res["mkt_o25"]), pp.w_market_o25),
        "btts": pp.iso_btts.apply(binary_to_2col(res["dc_btts"])),
    }


# --------------------------------------------------------------------------- betting replay
def simulate_bets(res: dict[str, np.ndarray], fin: dict[str, np.ndarray], pp: Pipeline,
                  min_score: float = 0.0, bankroll: float = 100.0) -> dict:
    """Replay the selection rule: every outcome with EV_low > 0 and score >= min_score is a bet.

    Flat stakes of 1 unit, and quarter-Kelly on p - sigma against a fixed 100-unit bankroll
    (no compounding, so seasons are comparable). sigma = Dixon-Coles bootstrap sd scaled by
    the Dixon-Coles share of the ensemble and the model's share of the market blend.
    """
    bets = []
    dq = B.data_quality(lineups=None, news_fresh=None, teams_known=True, trained_matches=1000,
                        xg_share=0.0, proxy=True)["value"]
    dq_unknown = B.data_quality(lineups=None, news_fresh=None, teams_known=False, trained_matches=1000,
                                xg_share=0.0, proxy=True)["value"]
    w_dc = pp.weights.get("dc", 0.0)
    for n in range(len(res["y"])):
        d_q = dq if res["known"][n] else dq_unknown
        mq = res["mq"][n]
        cands = []
        for c, name in enumerate(("home", "draw", "away")):
            cands.append(("1x2", name, fin["final"][n, c], res["sig_dc"][n, c] * w_dc * pp.w_market,
                          res["best"][n, c], res["mkt"][n, c], res["y"][n] == c, "1x2"))
        for c, name in enumerate(("over", "under")):
            cands.append(("totals", name, fin["final_o25"][n, c], res["sig_o25"][n] * pp.w_market_o25,
                          res["best_o25"][n, c], res["mkt_o25"][n] if c == 0 else 1 - res["mkt_o25"][n],
                          (res["y_o25"][n] == 1) == (c == 0), "totals"))
        for market, sel, p, sig, o, p_close, won, fam in cands:
            if any(np.isnan(v) for v in (p, sig, o)) or o <= 1:
                continue
            ev_low = (p - sig) * o - 1
            if ev_low <= 0:
                continue
            sc = B.score(ev_low, calibration_reliability(p, pp.tables.get(fam)), d_q, mq)["score"]
            if sc < min_score:
                continue
            stake_k = bankroll * B.kelly(max(0.0, p - sig), o)
            pl = (o - 1) if won else -1.0
            bets.append({"season": res["season"][n], "market": market, "p": p, "odds": o, "ev": p * o - 1,
                         "ev_low": ev_low, "score": sc, "won": bool(won), "pl": pl, "stake_k": stake_k,
                         "pl_k": stake_k * pl, "clv": (o * p_close - 1) if not np.isnan(p_close) else math.nan})
    return summarise_bets(bets)


def summarise_bets(bets: list[dict]) -> dict:
    """ROI, hit rate, CLV and Brier of the placed bets, overall and per market / score tier / season."""
    def agg(bs: list[dict]) -> dict:
        if not bs:
            return {"n": 0}
        clv = [b["clv"] for b in bs if not math.isnan(b["clv"])]
        staked_k = sum(b["stake_k"] for b in bs)
        return {
            "n": len(bs),
            "hit_rate": round(float(np.mean([b["won"] for b in bs])), 4),
            "avg_odds": round(float(np.mean([b["odds"] for b in bs])), 3),
            "pl_units": round(sum(b["pl"] for b in bs), 2),
            "roi": round(sum(b["pl"] for b in bs) / len(bs), 4),
            "roi_kelly": round(sum(b["pl_k"] for b in bs) / staked_k, 4) if staked_k else None,
            "avg_ev_low": round(float(np.mean([b["ev_low"] for b in bs])), 4),
            "avg_clv": round(float(np.mean(clv)), 4) if clv else None,
            "beat_close": round(float(np.mean([c > 0 for c in clv])), 4) if clv else None,
            "brier": round(float(np.mean([(b["p"] - b["won"]) ** 2 for b in bs])), 4),
        }
    tiers = {"score 75+": [b for b in bets if b["score"] >= 75],
             "score 60-75": [b for b in bets if 60 <= b["score"] < 75],
             "score 55-60": [b for b in bets if 55 <= b["score"] < 60],
             "score <55": [b for b in bets if b["score"] < 55]}
    return {
        "all": agg(bets),
        "by_market": {m: agg([b for b in bets if b["market"] == m]) for m in ("1x2", "totals")},
        "by_tier": {k: agg(v) for k, v in tiers.items()},
        "by_season": {s: agg([b for b in bets if b["season"] == s]) for s in sorted({b["season"] for b in bets})},
    }


def forecast_report(res: dict[str, np.ndarray], fin: dict[str, np.ndarray]) -> dict:
    """Scoring rules for every stage, on all matches and on those with closing prices."""
    y = res["y"].astype(int)
    stages = {"elo": res["elo"], "dixon_coles": res["dc"], "ensemble": fin["ensemble_raw"],
              "ensemble_calibrated": fin["model"], "final_with_market": fin["final"]}
    if not np.isnan(res["lgbm"]).any():
        stages["lightgbm"] = res["lgbm"]
    rep = {"n": int(len(y)), "models": {k: M.summary(v, y) for k, v in stages.items()}}
    has = ~np.isnan(res["mkt"]).any(axis=1)
    if has.sum():
        rep["vs_market"] = {"n": int(has.sum()), **{
            k: {m: round(f(v[has], y[has]), 5) for m, f in (("rps", M.rps), ("log_loss", M.log_loss))}
            for k, v in {**stages, "market_closing": res["mkt"]}.items()}}
    yo = res["y_o25"]
    o = ~np.isnan(res["mkt_o25"])
    rep["over_2_5"] = {
        "dixon_coles": round(M.binary_log_loss(res["dc_o25"], yo), 5),
        "calibrated": round(M.binary_log_loss(fin["model_o25"][:, 0], yo), 5),
        "final_with_market": round(M.binary_log_loss(fin["final_o25"][:, 0], yo), 5),
        **({"market_closing": round(M.binary_log_loss(res["mkt_o25"][o], yo[o]), 5)} if o.sum() else {}),
    }
    rep["by_season"] = {}
    for s in sorted(set(res["season"])):
        mask = res["season"] == s
        e = {"n": int(mask.sum()), "final_rps": round(M.rps(fin["final"][mask], y[mask]), 5),
             "model_rps": round(M.rps(fin["model"][mask], y[mask]), 5)}
        hm = mask & has
        if hm.sum():
            e["market_rps"] = round(M.rps(res["mkt"][hm], y[hm]), 5)
        rep["by_season"][s] = e
    return rep
