"""Elo, Dixon-Coles, markets, in-play, metrics, history parsing, registry gate, backtest leakage."""

from datetime import date, datetime, timedelta
from types import SimpleNamespace as NS

import numpy as np
import pytest
from scipy.optimize import approx_fprime

from app.models import dixon_coles as dc
from app.models import metrics as M
from app.models.elo import EloModel, fit_ordered_logit, ordered_logit_probs
from app.models.history import parse_fd_csv, parse_understat, season_code, season_of
from app.models.inplay import live_probabilities, remaining_share
from app.models.markets import _distribution, all_markets, asian, expected_return, one_x_two
from app.models.model_registry import ModelParams, better, load, record


# ----------------------------------------------------------------------------- Elo
def test_elo_expected_and_zero_sum_update():
    e = EloModel(k=20, home_advantage=0)
    assert e.expected(0) == 0.5 and e.expected(400) == pytest.approx(10 / 11)
    delta = e.update("A", "B", 2, 0)
    assert delta > 0 and e.rating("A") + e.rating("B") == pytest.approx(3000)


def test_mov_multiplier_grows_with_margin_and_damps_favourites():
    assert EloModel.mov_multiplier(0, 0) == 1
    assert EloModel.mov_multiplier(3, 0) > EloModel.mov_multiplier(1, 0)
    assert EloModel.mov_multiplier(3, 300) < EloModel.mov_multiplier(3, -300)  # favourite winning big moves less


def test_season_regression_and_promoted_teams():
    e = EloModel(season_regression=0.5)
    e.new_season("2324")
    e.ratings = {"A": 1600.0, "B": 1400.0}
    e.new_season("2425")
    assert e.ratings == {"A": 1550.0, "B": 1450.0}
    assert e.rating("Newcomer") == e.promoted_rating


def test_ordered_logit_valid_and_recoverable():
    p = ordered_logit_probs(np.array([-1.0, 0.0, 1.0]), 1.8, -0.9, 0.35)
    assert np.allclose(p.sum(axis=1), 1) and p[2, 0] > p[0, 0]
    rng = np.random.default_rng(1)
    x = rng.normal(0, 0.4, 6000)
    probs = ordered_logit_probs(x, 2.0, -0.8, 0.4)
    y = np.array([rng.choice(3, p=pp / pp.sum()) for pp in probs])
    b, c1, c2 = fit_ordered_logit(x, y)
    assert b == pytest.approx(2.0, abs=0.2) and c1 == pytest.approx(-0.8, abs=0.1) and c2 == pytest.approx(0.4, abs=0.1)


# ----------------------------------------------------------------------------- Dixon-Coles
def _sim(seed=0, rounds=6, n=16):
    rng = np.random.default_rng(seed)
    att, dfn = rng.normal(0, 0.3, n), rng.normal(0, 0.25, n)
    H = np.array([i for _ in range(rounds) for i in range(n) for j in range(n) if i != j])
    A = np.array([j for _ in range(rounds) for i in range(n) for j in range(n) if i != j])
    lam, mu = np.exp(att[H] + dfn[A] + 0.25), np.exp(att[A] + dfn[H])
    hg, ag = rng.poisson(lam), rng.poisson(mu)
    d = dc.MatchData([f"T{i}" for i in range(n)], H, A, hg, ag, hg.astype(float), ag.astype(float), np.ones(len(H)))
    return d, att, dfn


def test_tau_correction_values():
    hg, ag = np.array([0, 0, 1, 1, 2]), np.array([0, 1, 0, 1, 2])
    lam, mu = np.full(5, 1.5), np.full(5, 1.2)
    t = dc.tau(hg, ag, lam, mu, -0.1)
    assert t == pytest.approx([1 + 1.5 * 1.2 * 0.1, 1 - 0.15, 1 - 0.12, 1.1, 1.0])


def test_likelihood_gradient_matches_numeric():
    d, _, _ = _sim(rounds=2, n=8)
    theta = np.concatenate([np.random.default_rng(3).normal(0, 0.2, 16), [0.2, -0.05]])
    num = approx_fprime(theta, lambda t: dc.neg_log_likelihood(t, d, 0.05)[0], 1e-6)
    assert np.allclose(num, dc.neg_log_likelihood(theta, d, 0.05)[1], rtol=1e-3, atol=1e-3)


def test_fit_recovers_simulated_strengths_and_bootstrap_spreads():
    d, att, dfn = _sim()
    p = dc.fit(d, l2=0.01)
    assert np.corrcoef(att, p.attack)[0, 1] > 0.9 and np.corrcoef(dfn, p.defence)[0, 1] > 0.85
    assert p.home == pytest.approx(0.25, abs=0.06)
    boots = dc.bootstrap(d, p, 20, l2=0.01)
    assert np.std([b.home for b in boots]) > 0


def test_score_matrix_and_unknown_team_prior():
    m = dc.score_matrix(1.4, 1.1, -0.1)
    assert m.sum() == pytest.approx(1) and m.shape == (11, 11)
    p = dc.DCParams(["A", "B", "C", "D"], np.array([0.3, 0.1, -0.1, -0.3]), np.array([-0.2, 0, 0.1, 0.3]), 0.2, -0.05)
    a, d, known = p.team("Promoted FC")
    assert not known and a < 0 and d > 0     # weak-team prior


def test_prepare_xg_precedence_and_decay():
    r = lambda **k: NS(**{"home": "A", "away": "B", "hg": 2, "ag": 0, "date": date(2026, 1, 1), "home_xg": None,
                          "away_xg": None, "hs": None, "as_": None, "hst": None, "ast": None, **k})
    rows = [r(home_xg=1.5, away_xg=0.5), r(hs=10, hst=4, as_=5, ast=1), r()]
    d = dc.prepare(rows, date(2026, 1, 11), xi=0.1, xg_weight=1.0, proxy=(0.3, 0.02))
    assert d.h_target == pytest.approx([1.5, 0.3 * 4 + 0.02 * 6, 2.0])
    assert d.weight[0] == pytest.approx(np.exp(-1.0))


def test_shot_proxy_fit():
    rng = np.random.default_rng(0)
    rows = []
    for _ in range(400):
        on, off = rng.integers(0, 10), rng.integers(0, 10)
        rows.append(NS(hst=on, hs=on + off, hg=rng.poisson(0.3 * on + 0.03 * off), ast=None, as_=None, ag=0))
    a, b = dc.fit_shot_proxy(rows)
    assert a == pytest.approx(0.3, abs=0.06) and b < 0.1


# ----------------------------------------------------------------------------- markets
def test_one_x_two_and_totals_and_btts():
    m = np.zeros((11, 11))
    m[1, 0], m[1, 1], m[0, 2], m[2, 1] = 0.4, 0.2, 0.3, 0.1
    assert one_x_two(m) == pytest.approx({"home": 0.5, "draw": 0.2, "away": 0.3})
    mk = all_markets(m)
    assert mk["totals"]["2.5"] == pytest.approx({"over": 0.1, "under": 0.9, "push": 0.0})
    assert mk["btts"]["yes"] == pytest.approx(0.3)
    two = asian(*_distribution(m, "total"), -2.0)   # over 2.0: totals 1,2,2,3 -> lose, push, push, win
    assert two["win"] == pytest.approx(0.1) and two["push"] == pytest.approx(0.5) and two["lose"] == pytest.approx(0.4)


def test_quarter_handicaps_split_the_stake():
    m = np.zeros((11, 11))
    m[1, 0], m[1, 1], m[0, 1], m[2, 0] = 0.3, 0.3, 0.2, 0.2   # diffs: +1, 0, -1, +2
    v, p = _distribution(m, "diff")
    q = asian(v, p, -0.25)          # home -0.25: draw -> half loss
    assert q["win"] == pytest.approx(0.5) and q["half_lose"] == pytest.approx(0.3) and q["lose"] == pytest.approx(0.2)
    q = asian(v, p, -1.25)          # +1 margin -> half loss (push on -1, lose on -1.5); +2 -> win
    assert q["win"] == pytest.approx(0.2) and q["half_lose"] == pytest.approx(0.3)
    q = asian(v, p, +0.75)          # draw -> win; -1 -> half loss
    assert q["win"] == pytest.approx(0.8) and q["half_lose"] == pytest.approx(0.2)
    for line in np.arange(-2.5, 2.51, 0.25):
        assert sum(asian(v, p, float(line)).values()) == pytest.approx(1)


def test_expected_return():
    s = {"win": 0.5, "half_win": 0.0, "push": 0.0, "half_lose": 0.3, "lose": 0.2}
    assert expected_return(s, 2.0) == pytest.approx(0.5 * 1 - 0.15 - 0.2)


# ----------------------------------------------------------------------------- in-play
def test_inplay_behaviour():
    assert remaining_share(0) > 1 and remaining_share(95) == 0
    start = live_probabilities(1.5, 1.1, 0, 0, 0)["1x2"]
    assert start["home"] > start["away"]
    late = live_probabilities(1.5, 1.1, 89, 1, 0)["1x2"]
    assert late["home"] > 0.9
    red = live_probabilities(1.5, 1.1, 30, 0, 0, home_reds=1)["1x2"]
    assert red["home"] < live_probabilities(1.5, 1.1, 30, 0, 0)["1x2"]["home"]
    assert sum(late.values()) == pytest.approx(1)


# ----------------------------------------------------------------------------- metrics
def test_scoring_rules_known_values():
    y = np.array([0, 2])
    perfect = np.array([[1.0, 0, 0], [0, 0, 1.0]])
    assert M.rps(perfect, y) == 0 and M.brier(perfect, y) == 0
    uniform = np.full((2, 3), 1 / 3)
    assert M.log_loss(uniform, y) == pytest.approx(np.log(3))
    # home win predicted as [0.5, 0.3, 0.2]: cumulative (0.5, 0.8) vs (1, 1) -> (0.25 + 0.04) / 2
    assert M.rps(np.array([[0.5, 0.3, 0.2]]), np.array([0])) == pytest.approx(0.145)
    assert M.rps(np.array([[0.2, 0.3, 0.5]]), np.array([0])) > M.rps(np.array([[0.2, 0.5, 0.3]]), np.array([0]))


# ----------------------------------------------------------------------------- history parsing
CSV = """﻿Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR,HS,AS,HST,AST,PSH,PSD,PSA,AvgH,AvgD,AvgA,P>2.5,P<2.5,AHh,PAHH,PAHA,PSCH,PSCD,PSCA,PC>2.5,PC<2.5,AHCh,PCAHH,PCAHA
E0,16/08/2024,20:00,Man United,Fulham,1,0,H,14,10,5,2,1.63,4.38,5.3,1.62,4.36,5.15,1.8,2.1,-1,1.95,1.95,1.6,4.5,5.5,1.85,2.05,-1.25,2.0,1.9
E0,17/08/2024,,Ipswich,Liverpool,,,,,,,,,,,,,,,,,,,,,,,,,,
"""


def test_parse_football_data_csv():
    rows = parse_fd_csv(CSV, "E0", "2425")
    assert len(rows) == 1  # unplayed fixture skipped
    r = rows[0]
    assert (r["home"], r["hg"], r["hst"], r["kickoff"]) == ("Man United", 1, 5, datetime(2024, 8, 16, 20, 0))
    assert r["odds"]["open"]["pinnacle"] == [1.63, 4.38, 5.3]
    assert r["odds"]["close"]["pinnacle"] == [1.6, 4.5, 5.5]
    assert r["odds"]["close"]["ah"] == {"line": -1.25, "pinnacle": [2.0, 1.9]}
    assert r["odds"]["open"]["ou25_pinnacle"] == [1.8, 2.1]


def test_season_codes():
    assert season_code(2024) == "2425" and season_of(date(2025, 3, 1)) == "2425" and season_of(date(2025, 8, 1)) == "2526"


def test_parse_understat_embedded_json():
    blob = '[{"isResult":true,"datetime":"2024-08-16 19:00:00","h":{"title":"Manchester United"},' \
           '"a":{"title":"Fulham"},"xG":{"h":"2.04","a":"0.43"}},{"isResult":false}]'
    escaped = "".join(f"\\x{ord(c):02x}" if c in '"{}:,' else c for c in blob)
    html = f"<script>var datesData = JSON.parse('{escaped}');</script>"
    g = parse_understat(html)
    assert g == [{"date": date(2024, 8, 16), "home": "Manchester United", "away": "Fulham", "home_xg": 2.04, "away_xg": 0.43}]
    with pytest.raises(ValueError):
        parse_understat("<h1>We will come back soon</h1>")


# ----------------------------------------------------------------------------- registry gate
def test_promotion_gate(tmp_path):
    path = tmp_path / "reg.json"
    p = ModelParams(20, 65, 0.8, 0.002, 0.6, 0.05, 0.6)
    assert better({"rps": 0.198, "log_loss": 0.97}, {"rps": 0.199, "log_loss": 0.97})
    assert not better({"rps": 0.198, "log_loss": 0.99}, {"rps": 0.199, "log_loss": 0.97})
    assert not record(p, {"rps": 0.2, "log_loss": 1.0}, {"rps": 0.19, "log_loss": 0.9}, {}, True, path)
    assert load(path)["active"] is None
    assert record(p, {"rps": 0.18, "log_loss": 0.9}, {"rps": 0.19, "log_loss": 0.95}, {}, True, path)
    assert load(path)["active"]["version"] == p.version and len(load(path)["history"]) == 2


# ----------------------------------------------------------------------------- backtest leakage
def test_walk_forward_never_uses_future_results():
    from app.models.backtest import walk_forward
    from app.models.demo_history import simulate

    rows = [NS(**r, home_xg=None, away_xg=None) for r in simulate(date(2026, 12, 5))]
    rows.sort(key=lambda r: r.date)
    test = {"2526"}
    p = ModelParams(20, 65, 0.8, 0.002, 0.6, 0.05, 0.6)
    a = walk_forward(rows, test, p, proxy=None, train_days=700)
    # Change every result after the first test week: predictions for that first week must not move.
    first = min(r.date for r in rows if r.season in test)
    for r in rows:
        if r.date > first + timedelta(days=6):
            r.hg, r.ag = r.ag + 3, r.hg
    b = walk_forward(rows, test, p, proxy=None, train_days=700)
    k = sum(1 for r in rows if r.season in test and r.date <= first + timedelta(days=6))
    assert k > 0
    assert np.allclose(a["dc"][:k], b["dc"][:k]) and np.allclose(a["elo"][:k], b["elo"][:k])
