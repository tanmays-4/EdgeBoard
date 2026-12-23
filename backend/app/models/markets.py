"""Every betting market derived from one score matrix M[i, j] = P(home = i, away = j).

Asian-style lines (handicaps and totals) are settled on a value v and a line L:
the bet wins if v + L > 0, pushes (stake back) if v + L = 0, loses if v + L < 0.
Quarter lines (e.g. -0.25) split the stake in two half-bets on the neighbouring
lines (-0 and -0.5), which produces half-wins and half-losses. Every line therefore
returns the probabilities of five settlements:

    win, half_win, push, half_lose, lose        (summing to 1)

  * Asian handicap on the home side:  v = home - away,   line = handicap
  * Over L goals:                     v = total,          line = -L
  * Under L goals:                    v = -total,         line = +L

Expected return per unit staked at decimal odds o:

    E = win*(o - 1) + half_win*(o - 1)/2 - half_lose/2 - lose
"""

from __future__ import annotations

from typing import Any

import numpy as np

SETTLEMENTS = ("win", "half_win", "push", "half_lose", "lose")


def one_x_two(m: np.ndarray) -> dict[str, float]:
    """Home win = below the diagonal, draw = diagonal, away win = above."""
    return {"home": float(np.tril(m, -1).sum()), "draw": float(np.trace(m)), "away": float(np.triu(m, 1).sum())}


def _distribution(m: np.ndarray, kind: str) -> tuple[np.ndarray, np.ndarray]:
    """(values, probabilities) of goal difference ('diff') or total goals ('total')."""
    i, j = np.indices(m.shape)
    v = (i - j) if kind == "diff" else (i + j)
    vals = np.unique(v)
    return vals, np.array([m[v == x].sum() for x in vals])


def asian(vals: np.ndarray, probs: np.ndarray, line: float) -> dict[str, float]:
    """Five-way settlement probabilities for an Asian line (quarter lines split the stake).

    For a quarter line each half-stake settles on line -/+ 0.25; the sum of the two half
    results (+1 win, 0 push, -1 lose) gives +2 win, +1 half win, 0 push, -1 half loss, -2 loss.
    A whole or half line is the single-bet case (counted twice so the same mapping applies).
    """
    vals = np.asarray(vals, float)
    probs = np.asarray(probs, float)
    quarter = round(abs(line) * 4) % 4 in (1, 3)
    offsets = (-0.25, 0.25) if quarter else (0.0, 0.0)
    r = sum(np.sign(np.round(vals + line + o, 9)) for o in offsets)
    return {"win": float(probs[r == 2].sum()), "half_win": float(probs[r == 1].sum()),
            "push": float(probs[r == 0].sum()), "half_lose": float(probs[r == -1].sum()),
            "lose": float(probs[r == -2].sum())}


def expected_return(settle: dict[str, float], odds: float) -> float:
    """E = win*(o-1) + half_win*(o-1)/2 - half_lose/2 - lose (per unit stake)."""
    return (settle["win"] * (odds - 1) + settle["half_win"] * (odds - 1) / 2
            - settle["half_lose"] / 2 - settle["lose"])


def all_markets(m: np.ndarray, *, total_lines=(0.5, 1.5, 2.5, 3.5, 4.5),
                ah_lines=tuple(np.arange(-2.5, 2.51, 0.25).round(2))) -> dict[str, Any]:
    """1X2, double chance, draw-no-bet, totals, BTTS, Asian handicaps, correct scores, expected goals."""
    x = one_x_two(m)
    i, j = np.indices(m.shape)
    diff_v, diff_p = _distribution(m, "diff")
    tot_v, tot_p = _distribution(m, "total")
    btts = float(m[1:, 1:].sum())
    totals = {}
    for line in total_lines:
        over = asian(tot_v, tot_p, -line)
        totals[f"{line:g}"] = {"over": over["win"], "under": over["lose"], "push": over["push"]}
    ah = {}
    for line in ah_lines:
        home = asian(diff_v, diff_p, float(line))
        away = asian(-diff_v, diff_p, float(-line))
        ah[f"{line:+g}"] = {"home": home, "away": away}
    flat = [(float(m[a, b]), int(a), int(b)) for a in range(min(6, m.shape[0])) for b in range(min(6, m.shape[1]))]
    flat.sort(reverse=True)
    return {
        "1x2": x,
        "double_chance": {"1X": x["home"] + x["draw"], "X2": x["draw"] + x["away"], "12": x["home"] + x["away"]},
        "draw_no_bet": {"home": x["home"] / (x["home"] + x["away"]), "away": x["away"] / (x["home"] + x["away"])},
        "totals": totals,
        "btts": {"yes": btts, "no": 1 - btts},
        "asian_handicap": ah,
        "correct_score": [{"home": a, "away": b, "p": p} for p, a, b in flat[:10]],
        "grid": m[:6, :6].round(5).tolist(),
        "expected_goals": {"home": float((i * m).sum()), "away": float((j * m).sum())},
    }
