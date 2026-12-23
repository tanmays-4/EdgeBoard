"""Probability-forecast scoring rules for 1X2 (outcome order: home, draw, away).

For predicted probabilities p and one-hot outcome y over r = 3 ordered outcomes:

    Brier    = sum_k (p_k - y_k)^2                                   (0 best, 2 worst)
    RPS      = 1/(r-1) * sum_{k=1}^{r-1} (P_k - Y_k)^2,  P_k, Y_k cumulative sums
               (ranked probability score: rewards being 'close', e.g. draw vs away)
    Log loss = -log p_outcome

Calibration groups every individual outcome probability into bins and compares the
mean prediction with the observed frequency; ECE is the count-weighted mean gap.
"""

from __future__ import annotations

import numpy as np


def _onehot(outcomes: np.ndarray, k: int = 3) -> np.ndarray:
    y = np.zeros((len(outcomes), k))
    y[np.arange(len(outcomes)), outcomes] = 1
    return y


def brier(p: np.ndarray, outcomes: np.ndarray) -> float:
    return float(((p - _onehot(outcomes, p.shape[1])) ** 2).sum(axis=1).mean())


def rps(p: np.ndarray, outcomes: np.ndarray) -> float:
    y = _onehot(outcomes, p.shape[1])
    cp, cy = np.cumsum(p, axis=1)[:, :-1], np.cumsum(y, axis=1)[:, :-1]
    return float(((cp - cy) ** 2).sum(axis=1).mean() / (p.shape[1] - 1))


def log_loss(p: np.ndarray, outcomes: np.ndarray) -> float:
    return float(-np.log(np.clip(p[np.arange(len(outcomes)), outcomes], 1e-12, 1)).mean())


def binary_log_loss(p: np.ndarray, y: np.ndarray) -> float:
    p = np.clip(p, 1e-12, 1 - 1e-12)
    return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())


def binary_brier(p: np.ndarray, y: np.ndarray) -> float:
    return float(((p - y) ** 2).mean())


def accuracy(p: np.ndarray, outcomes: np.ndarray) -> float:
    return float((p.argmax(axis=1) == outcomes).mean())


def calibration(p: np.ndarray, y: np.ndarray, bins: int = 10) -> dict:
    """Reliability table over all individual probabilities (flattened) vs 0/1 results."""
    p, y = np.asarray(p).ravel(), np.asarray(y).ravel()
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(p, edges) - 1, 0, bins - 1)
    rows, ece = [], 0.0
    for b in range(bins):
        mask = idx == b
        n = int(mask.sum())
        if not n:
            continue
        mp, fy = float(p[mask].mean()), float(y[mask].mean())
        rows.append({"bin": [round(edges[b], 2), round(edges[b + 1], 2)], "n": n,
                     "predicted": round(mp, 4), "observed": round(fy, 4)})
        ece += n * abs(mp - fy)
    return {"bins": rows, "ece": round(ece / max(1, len(p)), 4)}


def summary(p: np.ndarray, outcomes: np.ndarray) -> dict:
    """All 1X2 metrics plus a calibration table."""
    return {
        "n": int(len(outcomes)),
        "rps": round(rps(p, outcomes), 5),
        "brier": round(brier(p, outcomes), 5),
        "log_loss": round(log_loss(p, outcomes), 5),
        "accuracy": round(accuracy(p, outcomes), 4),
        "calibration": calibration(p, _onehot(outcomes, p.shape[1])),
    }
