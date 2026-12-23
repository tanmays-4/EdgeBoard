"""LightGBM model, three-model ensemble, isotonic calibration and the market blend.

Pipeline for 1X2 (every step fitted on out-of-sample predictions only):

  1. Base models: Elo (ordered logit), Dixon-Coles (score matrix), LightGBM (features).
  2. Ensemble:   p_ens = w_elo*p_elo + w_dc*p_dc + w_lgbm*p_lgbm, weights on a 0.1 grid
                 over the simplex, chosen to minimise RPS.
  3. Calibrate:  one isotonic (monotone, piecewise-constant) map per outcome fitted on
                 p_ens vs the 0/1 result, then each row renormalised to sum to 1.
  4. Market:     p = w * p_model + (1 - w) * p_market, w on a 0.05 grid minimising RPS,
                 with p_market the de-vigged price available *at bet time*.

Binary markets (over/under 2.5, BTTS) come from Dixon-Coles only and get the same
isotonic + market-blend treatment where market prices exist.
"""

from __future__ import annotations

import itertools
import warnings
from dataclasses import dataclass

import numpy as np
from sklearn.isotonic import IsotonicRegression

from app.models import metrics as M

LGBM_PARAMS = dict(objective="multiclass", num_class=3, n_estimators=300, learning_rate=0.03, num_leaves=15,
                   min_child_samples=40, subsample=0.8, subsample_freq=1, colsample_bytree=0.8,
                   reg_lambda=1.0, verbose=-1, random_state=7)


# --------------------------------------------------------------------------- LightGBM
def train_lgbm(X: np.ndarray, y: np.ndarray):
    """Multiclass gradient-boosted trees on pre-match features (None if too little data)."""
    import lightgbm as lgb

    if len(y) < 300 or len(set(y)) < 3:
        return None
    model = lgb.LGBMClassifier(**LGBM_PARAMS)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        model.fit(X, y)
    return model


def lgbm_predict(model, X: np.ndarray) -> np.ndarray:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return model.predict_proba(X)


def lgbm_to_string(model) -> str:
    return model.booster_.model_to_string()


def lgbm_from_string(text: str):
    """A Booster whose predict() returns class probabilities like predict_proba."""
    import lightgbm as lgb

    return lgb.Booster(model_str=text)


# --------------------------------------------------------------------------- ensemble
def tune_weights(preds: dict[str, np.ndarray], y: np.ndarray, step: float = 0.1) -> dict[str, float]:
    """Simplex grid search over model weights minimising RPS."""
    names = list(preds)
    grid = np.round(np.arange(0, 1 + 1e-9, step), 4)
    best = None
    for combo in itertools.product(grid, repeat=len(names) - 1):
        last = round(1 - sum(combo), 4)
        if last < -1e-9:
            continue
        w = dict(zip(names, [*combo, max(0.0, last)], strict=True))
        p = sum(w[n] * preds[n] for n in names)
        score = M.rps(p, y)
        if best is None or score < best[0]:
            best = (score, w)
    return best[1]


def combine(preds: dict[str, np.ndarray], w: dict[str, float]) -> np.ndarray:
    return sum(w.get(n, 0.0) * p for n, p in preds.items())


@dataclass
class Isotonic:
    """Per-outcome isotonic calibration; stored as breakpoints and applied with np.interp."""

    xs: list[list[float]]
    ys: list[list[float]]

    @classmethod
    def fit(cls, p: np.ndarray, y: np.ndarray) -> Isotonic:
        p = np.atleast_2d(p)
        k = p.shape[1]
        Y = np.zeros_like(p)
        Y[np.arange(len(y)), y] = 1
        xs, ys = [], []
        for c in range(k):
            iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(p[:, c], Y[:, c])
            xs.append(iso.X_thresholds_.round(6).tolist())
            ys.append(iso.y_thresholds_.round(6).tolist())
        return cls(xs, ys)

    def apply(self, p: np.ndarray) -> np.ndarray:
        p = np.atleast_2d(np.asarray(p, float))
        out = np.column_stack([np.interp(p[:, c], self.xs[c], self.ys[c]) for c in range(p.shape[1])])
        out = np.clip(out, 1e-4, None)
        return out / out.sum(axis=1, keepdims=True)

    def to_json(self) -> dict:
        return {"xs": self.xs, "ys": self.ys}

    @classmethod
    def from_json(cls, d: dict) -> Isotonic:
        return cls(d["xs"], d["ys"])


def binary_to_2col(p: np.ndarray) -> np.ndarray:
    p = np.asarray(p, float)
    return np.column_stack([p, 1 - p])


def tune_market_weight(p_model: np.ndarray, p_market: np.ndarray, y: np.ndarray) -> float:
    """w in [0, 1] (0.05 grid) minimising RPS of w*model + (1-w)*market on rows with prices."""
    has = ~np.isnan(p_market).any(axis=1)
    if has.sum() < 100:
        return 1.0
    grid = np.round(np.arange(0, 1.0001, 0.05), 2)
    return float(min(grid, key=lambda w: M.rps(w * p_model[has] + (1 - w) * p_market[has], y[has])))


def blend_market(p_model: np.ndarray, p_market: np.ndarray | None, w: float) -> np.ndarray:
    """p = w * model + (1 - w) * market where a market price exists, else the model alone."""
    if p_market is None:
        return p_model
    p_market = np.asarray(p_market, float)
    out = np.array(p_model, float, copy=True)
    has = ~np.isnan(p_market).any(axis=-1)
    out[has] = w * p_model[has] + (1 - w) * p_market[has]
    return out


def reliability_table(p: np.ndarray, y: np.ndarray, bins: int = 10) -> list[dict]:
    """Calibration table used by the bet score: per probability bin, predicted vs observed."""
    Y = np.zeros_like(p)
    Y[np.arange(len(y)), y] = 1
    return M.calibration(p, Y, bins)["bins"]


def calibration_reliability(p: float, table: list[dict] | None, prior_n: float = 100.0) -> float:
    """How trustworthy probabilities near `p` have been, in [0, 1].

    For the backtest bin containing p:  r = max(0, 1 - |predicted - observed| / 0.10) * n / (n + prior_n)
    (a 10-point miscalibration scores 0; few samples shrink toward 0). 0.5 when no table exists.
    """
    if not table:
        return 0.5
    for b in table:
        lo, hi = b["bin"]
        if lo <= p < hi or (hi >= 1.0 and p >= lo):
            gap = abs(b["predicted"] - b["observed"])
            return max(0.0, 1 - gap / 0.10) * b["n"] / (b["n"] + prior_n)
    return 0.0
