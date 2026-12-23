"""Dixon-Coles (1997) bivariate Poisson model with time decay, xG targets and bootstrap.

Goals in a match between home team h and away team a:

    X ~ Poisson(lambda),  lambda = exp(attack_h + defence_a + home)
    Y ~ Poisson(mu),      mu     = exp(attack_a + defence_h)

`attack` is scoring strength and `defence` is *conceding* tendency (higher = leakier),
`home` is the home-advantage log-multiplier. Independent Poissons misprice low
scores, so Dixon-Coles multiply by a correction tau that only touches 0-0, 1-0,
0-1 and 1-1:

    tau(0,0) = 1 - lambda*mu*rho     tau(0,1) = 1 + lambda*rho
    tau(1,0) = 1 + mu*rho            tau(1,1) = 1 - rho          tau = 1 otherwise

Fitting maximises the time-weighted log-likelihood

    LL = sum_k w_k [ x_k log(lambda_k) - lambda_k + y_k log(mu_k) - mu_k + log tau_k ]
         - l2 * (sum attack^2 + sum defence^2)

with w_k = exp(-xi * days_ago_k) (recent matches count more). The Poisson part uses
a *target* that blends expected goals and actual goals,

    x_k = w_xg * xG_home + (1 - w_xg) * goals_home      (likewise y_k),

because xG is a less noisy measure of chance quality than goals; the log-likelihood
is well defined for non-integer targets (the dropped lgamma term is constant). tau
always uses the actual integer score. The ridge penalty identifies the model (adding
c to every attack and subtracting it from every defence leaves lambda, mu unchanged)
and shrinks teams with little data toward average.

Gradients are analytic, so L-BFGS-B converges in milliseconds; bootstrap refits
warm-start from the point estimate.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import minimize
from scipy.stats import poisson

RHO_BOUNDS = (-0.25, 0.25)


@dataclass
class MatchData:
    """Training data as arrays (one entry per match)."""

    teams: list[str]
    home_idx: np.ndarray
    away_idx: np.ndarray
    hg: np.ndarray          # integer goals (for tau)
    ag: np.ndarray
    h_target: np.ndarray    # blended xG/goals target (for the Poisson part)
    a_target: np.ndarray
    weight: np.ndarray      # time-decay weights

    @property
    def n_teams(self) -> int:
        return len(self.teams)

    def subset(self, idx: np.ndarray) -> MatchData:
        """Rows `idx` (with repetition, for bootstrap resamples)."""
        return MatchData(self.teams, self.home_idx[idx], self.away_idx[idx], self.hg[idx], self.ag[idx],
                         self.h_target[idx], self.a_target[idx], self.weight[idx])


@dataclass
class DCParams:
    teams: list[str]
    attack: np.ndarray
    defence: np.ndarray
    home: float
    rho: float
    index: dict[str, int] = field(init=False)

    def __post_init__(self) -> None:
        self.index = {t: i for i, t in enumerate(self.teams)}

    def vector(self) -> np.ndarray:
        return np.concatenate([self.attack, self.defence, [self.home, self.rho]])

    def team(self, name: str) -> tuple[float, float, bool]:
        """(attack, defence, known). Unknown teams (e.g. promoted) get a weak-team prior:
        the mean attack of the 3 weakest attacks and mean defence of the 3 leakiest defences."""
        i = self.index.get(name)
        if i is not None:
            return float(self.attack[i]), float(self.defence[i]), True
        k = min(3, len(self.attack))
        return float(np.sort(self.attack)[:k].mean()), float(np.sort(self.defence)[-k:].mean()), False

    def rates(self, home: str, away: str) -> tuple[float, float]:
        """(lambda, mu): expected home and away goals."""
        ah, dh, _ = self.team(home)
        aa, da, _ = self.team(away)
        return float(np.exp(ah + da + self.home)), float(np.exp(aa + dh))

    def to_json(self) -> dict:
        return {"teams": self.teams, "attack": self.attack.round(5).tolist(),
                "defence": self.defence.round(5).tolist(), "home": round(self.home, 5), "rho": round(self.rho, 5)}

    @classmethod
    def from_json(cls, d: dict) -> DCParams:
        return cls(list(d["teams"]), np.asarray(d["attack"], float), np.asarray(d["defence"], float),
                   float(d["home"]), float(d["rho"]))


def tau(hg: np.ndarray, ag: np.ndarray, lam: np.ndarray, mu: np.ndarray, rho: float) -> np.ndarray:
    """Dixon-Coles low-score correction factor per match (1 for scores above 1-1)."""
    t = np.ones_like(lam)
    m00 = (hg == 0) & (ag == 0)
    m01 = (hg == 0) & (ag == 1)
    m10 = (hg == 1) & (ag == 0)
    m11 = (hg == 1) & (ag == 1)
    t[m00] = 1 - lam[m00] * mu[m00] * rho
    t[m01] = 1 + lam[m01] * rho
    t[m10] = 1 + mu[m10] * rho
    t[m11] = 1 - rho
    return t


def neg_log_likelihood(theta: np.ndarray, d: MatchData, l2: float) -> tuple[float, np.ndarray]:
    """Penalised negative log-likelihood and its gradient (see module docstring)."""
    n = d.n_teams
    att, dfn, home, rho = theta[:n], theta[n:2 * n], theta[2 * n], theta[2 * n + 1]
    log_lam = att[d.home_idx] + dfn[d.away_idx] + home
    log_mu = att[d.away_idx] + dfn[d.home_idx]
    lam, mu = np.exp(log_lam), np.exp(log_mu)
    t = np.maximum(tau(d.hg, d.ag, lam, mu, rho), 1e-10)
    w = d.weight
    ll = w * (d.h_target * log_lam - lam + d.a_target * log_mu - mu + np.log(t))

    # d log(tau) / d log(lambda), d log(tau) / d log(mu), d log(tau) / d rho
    m00 = (d.hg == 0) & (d.ag == 0)
    m01 = (d.hg == 0) & (d.ag == 1)
    m10 = (d.hg == 1) & (d.ag == 0)
    m11 = (d.hg == 1) & (d.ag == 1)
    dt_lam = np.zeros_like(lam)
    dt_mu = np.zeros_like(lam)
    dt_rho = np.zeros_like(lam)
    dt_lam[m00] = -lam[m00] * mu[m00] * rho / t[m00]
    dt_mu[m00] = dt_lam[m00]
    dt_rho[m00] = -lam[m00] * mu[m00] / t[m00]
    dt_lam[m01] = lam[m01] * rho / t[m01]
    dt_rho[m01] = lam[m01] / t[m01]
    dt_mu[m10] = mu[m10] * rho / t[m10]
    dt_rho[m10] = mu[m10] / t[m10]
    dt_rho[m11] = -1 / t[m11]

    g_lam = w * (d.h_target - lam + dt_lam)   # dLL / d log(lambda)
    g_mu = w * (d.a_target - mu + dt_mu)      # dLL / d log(mu)
    g_att = np.bincount(d.home_idx, g_lam, n) + np.bincount(d.away_idx, g_mu, n)
    g_def = np.bincount(d.away_idx, g_lam, n) + np.bincount(d.home_idx, g_mu, n)
    g_home = g_lam.sum()
    g_rho = (w * dt_rho).sum()

    penalty = l2 * (np.dot(att, att) + np.dot(dfn, dfn))
    grad = -np.concatenate([g_att, g_def, [g_home, g_rho]])
    grad[:n] += 2 * l2 * att
    grad[n:2 * n] += 2 * l2 * dfn
    return float(-ll.sum() + penalty), grad


def fit(d: MatchData, *, l2: float = 0.05, init: np.ndarray | None = None, maxiter: int = 500) -> DCParams:
    """Maximum-likelihood fit with L-BFGS-B (rho bounded so tau stays positive in practice)."""
    n = d.n_teams
    x0 = init if init is not None and len(init) == 2 * n + 2 else np.concatenate([np.zeros(2 * n), [0.25, -0.05]])
    bounds = [(None, None)] * (2 * n) + [(-1.0, 1.0), RHO_BOUNDS]
    res = minimize(neg_log_likelihood, x0, args=(d, l2), jac=True, method="L-BFGS-B", bounds=bounds,
                   options={"maxiter": maxiter})
    th = res.x
    return DCParams(d.teams, th[:n].copy(), th[n:2 * n].copy(), float(th[2 * n]), float(th[2 * n + 1]))


def bootstrap(d: MatchData, base: DCParams, n_samples: int, *, l2: float = 0.05,
              seed: int = 7) -> list[DCParams]:
    """Refit on `n_samples` resamples (matches drawn with replacement), warm-started at `base`.

    The spread of predictions across these fits is the parameter uncertainty sigma
    used by the bet score (EV_low = (p - sigma) * odds - 1).
    """
    rng = np.random.default_rng(seed)
    N = len(d.hg)
    x0 = base.vector()
    return [fit(d.subset(rng.integers(0, N, N)), l2=l2, init=x0, maxiter=200) for _ in range(n_samples)]


def score_matrix(lam: float, mu: float, rho: float, max_goals: int = 10) -> np.ndarray:
    """P(home = i, away = j) for i, j in 0..max_goals with the tau correction, renormalised."""
    g = np.arange(max_goals + 1)
    m = np.outer(poisson.pmf(g, lam), poisson.pmf(g, mu))
    m[0, 0] *= 1 - lam * mu * rho
    m[0, 1] *= 1 + lam * rho
    m[1, 0] *= 1 + mu * rho
    m[1, 1] *= 1 - rho
    m = np.clip(m, 0, None)
    return m / m.sum()


def prepare(rows: list, ref_date, *, xi: float, xg_weight: float,
            proxy: tuple[float, float] | None = None, teams: list[str] | None = None) -> MatchData:
    """Turn history rows (objects with home/away/hg/ag/date and optional xG/shots) into MatchData.

    xG source per match: Understat xG if present, else the shot-based proxy
    (alpha * shots on target + beta * other shots) if shots are present, else goals.
    """
    teams = teams or sorted({r.home for r in rows} | {r.away for r in rows})
    idx = {t: i for i, t in enumerate(teams)}
    hg = np.array([r.hg for r in rows], int)
    ag = np.array([r.ag for r in rows], int)

    def xg(r, side):
        val = r.home_xg if side == "h" else r.away_xg
        if val is not None:
            return float(val)
        on, tot = (r.hst, r.hs) if side == "h" else (r.ast, r.as_)
        if proxy and on is not None and tot is not None:
            return proxy[0] * on + proxy[1] * max(0, tot - on)
        return float(r.hg if side == "h" else r.ag)

    hx = np.array([xg(r, "h") for r in rows])
    ax = np.array([xg(r, "a") for r in rows])
    days = np.array([(ref_date - r.date).days for r in rows], float)
    return MatchData(
        teams=teams,
        home_idx=np.array([idx[r.home] for r in rows], int),
        away_idx=np.array([idx[r.away] for r in rows], int),
        hg=hg, ag=ag,
        h_target=xg_weight * hx + (1 - xg_weight) * hg,
        a_target=xg_weight * ax + (1 - xg_weight) * ag,
        weight=np.exp(-xi * np.maximum(days, 0)),
    )


def fit_shot_proxy(rows: list) -> tuple[float, float] | None:
    """Least-squares goals ~ alpha * shots_on_target + beta * off_target_shots (no intercept, >= 0).

    A transparent stand-in for xG when no xG source is reachable: typically
    alpha ~ 0.3 goals per shot on target and beta ~ 0.02-0.05 per other shot.
    """
    X, y = [], []
    for r in rows:
        for on, tot, goals in ((r.hst, r.hs, r.hg), (r.ast, r.as_, r.ag)):
            if on is not None and tot is not None:
                X.append([on, max(0, tot - on)])
                y.append(goals)
    if len(y) < 200:
        return None
    from scipy.optimize import nnls

    coef, _ = nnls(np.asarray(X, float), np.asarray(y, float))
    return float(coef[0]), float(coef[1])
