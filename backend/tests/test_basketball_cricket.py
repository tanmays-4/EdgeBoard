"""Basketball ratings model and cricket Monte Carlo: maths, recovery, settlement grids, service output."""

from datetime import date
from types import SimpleNamespace as NS

import numpy as np
import pytest

from app.models import basketball as bb
from app.models.cricket import CricketModel, default_tables, parse_score, simulate_match


# ----------------------------------------------------------------------------- basketball
def test_discrete_normal_and_win_prob():
    p = bb.discrete(0.0, 12.5, bb.GRID)
    assert p.sum() == pytest.approx(1) and bb.win_prob(0.0, 12.5) == pytest.approx(0.5)
    assert bb.win_prob(5.0, 12.5) > 0.6 and bb.win_prob(-5.0, 12.5) < 0.4


def test_spread_and_total_settlements():
    s = bb.spread_settle(3.0, 12.5, "home", -3.0)          # whole line -> push mass
    assert s["push"] > 0.02 and sum(s.values()) == pytest.approx(1)
    h = bb.spread_settle(3.0, 12.5, "home", -3.5)
    a = bb.spread_settle(3.0, 12.5, "away", 3.5)
    assert h["win"] == pytest.approx(a["lose"]) and h["push"] == 0
    o = bb.total_settle(220.0, 18.0, "over", 220.5)
    u = bb.total_settle(220.0, 18.0, "under", 220.5)
    assert o["win"] + u["win"] == pytest.approx(1) and o["win"] < 0.5


def test_ratings_fit_recovers_demo_truth():
    rows = [NS(**r) for r in bb.simulate_demo(date(2026, 12, 23))]
    p = bb.fit(rows, date(2026, 12, 23))
    assert p.h == pytest.approx(2.5, abs=1.5) and p.m == pytest.approx(111, abs=2)
    assert p.sigma_m == pytest.approx(12.5, abs=1.5)
    true = [bb.demo_strength(t) for t in p.teams]
    assert np.corrcoef(true, p.o + p.d)[0, 1] > 0.9


def test_basketball_live_and_clock():
    assert bb.minutes_from_clock("Q3", "Q3 7:12") == pytest.approx(24 + 4.8)
    assert bb.minutes_from_clock("HT", "HT") == 24
    lead = bb.live(0.0, 220.0, 12.5, 18.0, 46.0, 110, 100)
    assert lead["ml"]["home"] > 0.95
    assert bb.live(0.0, 220.0, 12.5, 18.0, 48.0, 100, 101)["ml"]["home"] == 0.0


async def test_basketball_service_prediction(sessions):
    from app.models import basketball_service as svc

    async with sessions() as s:
        await bb.ensure_demo_history(s, date(2026, 12, 23))
        fit = await svc.fit_league(s, "DEMO-BB", today=date(2026, 12, 23))
        assert fit is not None and len(fit.bootstrap["m"]) == svc.BOOT
        teams = fit.params["bb"]["teams"]
        pay = svc.predict(fit, teams[0], teams[1])
        assert pay["markets"]["ml"]["home"] + pay["markets"]["ml"]["away"] == pytest.approx(1)
        assert pay["sigma"]["ml.home"] > 0 and len(pay["model"]["samples"]) == svc.BOOT
        assert pay["expected"]["total"] > 180


def test_scoring_prices_basketball_at_any_line():
    from app.scoring.service import _model_side

    md = {"type": "normal", "mu": 4.0, "mu_t": 224.0, "sigma_m": 12.5, "sigma_t": 18.0,
          "samples": [[4.0 + d, 224.0 + d] for d in np.linspace(-1, 1, 21)]}
    pay = {"model": md, "markets": {}, "sigma": {}}
    ml = _model_side(pay, "ml", "home", None)
    assert ml["p"] == pytest.approx(bb.win_prob(4.0, 12.5)) and ml["sigma"] > 0
    sp = _model_side(pay, "spread", "away", 5.5)
    assert sum(sp["settle"].values()) == pytest.approx(1) and sp["settle_sigma"]["win"] > 0
    tot = _model_side(pay, "totals", "over", 223.0)
    assert tot["settle"]["push"] > 0


# ----------------------------------------------------------------------------- cricket
def test_cricket_tables_and_score_parsing():
    t = default_tables("t20")
    assert t.shape == (2, 3, 3, 7) and np.allclose(t.sum(axis=-1), 1)
    assert np.allclose(default_tables("odi").sum(axis=-1), 1)
    assert parse_score("181/7 (19.3)") == (181, 7, 117)
    assert parse_score("99 (17.2)") == (99, 10, 104)
    assert parse_score(None) is None


def test_cricket_simulation_is_sane_and_responds_to_strength():
    m = CricketModel()
    out = simulate_match(m, "A", "B", n=6000)
    assert 0.45 < out["p_home"] < 0.55
    first = out["home_batting_first"]
    assert 135 < first["mean"] < 180 and first["p10"] < first["p50"] < first["p90"]
    strong = CricketModel(teams={"A": {"bat_r": 1.1, "bat_w": 0.9, "bowl_r": 0.92, "bowl_w": 1.1, "n": 9}})
    assert simulate_match(strong, "A", "B", n=6000)["p_home"] > 0.65


def test_cricket_live_conditioning():
    m = CricketModel()
    easy = simulate_match(m, "A", "B", n=5000, state={"innings": 2, "batting_first": "home", "runs": 158,
                                                      "wkts": 2, "balls": 100, "first_innings_runs": 160})
    hard = simulate_match(m, "A", "B", n=5000, state={"innings": 2, "batting_first": "home", "runs": 100,
                                                      "wkts": 8, "balls": 100, "first_innings_runs": 160})
    assert easy["p_home"] < 0.1 and hard["p_home"] > 0.9    # home batted first: away chasing


def test_cricsheet_fit_counts_deliveries():
    from app.models.cricsheet import fit

    def delivery(runs=0, wicket=False, wide=False):
        d = {"batter": "x", "bowler": "y", "runs": {"batter": runs, "extras": 1 if wide else 0, "total": runs}}
        if wicket:
            d["wickets"] = [{"player_out": "x", "kind": "bowled"}]
        if wide:
            d["extras"] = {"wides": 1}
        return d

    overs = [{"over": i, "deliveries": [delivery(4), delivery(1), delivery(0), delivery(6), delivery(0, wicket=True),
                                         delivery(wide=True), delivery(2)]} for i in range(20)]
    match = {"info": {"dates": ["2025-04-01"], "teams": ["A", "B"], "venue": "Ground", "match_type": "T20",
                      "toss": {"winner": "A", "decision": "field"}, "outcome": {"winner": "B"}},
             "innings": [{"team": "A", "overs": overs}, {"team": "B", "overs": overs}]}
    model = fit([match] * 5, "t20", today=date(2025, 6, 1))
    assert model.source == "cricsheet" and model.matches == 5
    assert model.p_extra == pytest.approx(1 / 6, abs=0.01)
    assert np.allclose(model.tables.sum(axis=-1), 1)
    assert model.toss["field_rate"] == 1.0 and model.toss["toss_winner_won"] == 0.0


async def test_cricket_service_demo_prediction(sessions):
    from app.models import cricket_service as svc
    from app.data.providers.demo import CRICKET_TEAMS

    async with sessions() as s:
        await svc.ensure_demo_fit(s)
        fit = await svc.latest_fit(s, "DEMO")
        pay = svc.predict(fit, CRICKET_TEAMS[0], CRICKET_TEAMS[1], venue=None, first=None)
        assert pay["markets"]["ml"]["home"] + pay["markets"]["ml"]["away"] == pytest.approx(1)
        assert 0 < pay["sigma"]["ml.home"] < 0.2 and pay["simulation"]["sims"] == svc.SIMS
        assert "home_batting_first" in pay["simulation"]
