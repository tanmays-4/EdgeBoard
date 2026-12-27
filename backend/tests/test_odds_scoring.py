"""Odds maths, de-vig, Kelly, bet scoring, calibration guard, odds adapters, snapshots, picks."""

from datetime import timedelta

import numpy as np
import pytest

from app.core.time import utcnow
from app.models.ensemble import Isotonic, calibration_reliability, tune_market_weight, tune_weights
from app.odds import polymarket, the_odds_api
from app.scoring import bets as B
from app.scoring.odds import (
    american_to_decimal,
    booksum,
    decimal_to_american,
    devig_multiplicative,
    devig_power,
    devig_shin,
    ev,
    fractional_to_decimal,
    kelly,
    kelly_settlements,
    shin_z,
)


# ----------------------------------------------------------------------------- conversion
def test_odds_format_conversion():
    assert american_to_decimal(150) == pytest.approx(2.5)
    assert american_to_decimal(-200) == pytest.approx(1.5)
    assert decimal_to_american(2.5) == pytest.approx(150)
    assert decimal_to_american(1.5) == pytest.approx(-200)
    assert fractional_to_decimal(5, 2) == pytest.approx(3.5)
    assert booksum([1.9, 1.9]) == pytest.approx(2 / 1.9)
    with pytest.raises(ValueError):
        american_to_decimal(0)


# ----------------------------------------------------------------------------- de-vig
ODDS = [1.9, 3.6, 4.2]


@pytest.mark.parametrize("fn", [devig_multiplicative, devig_power, devig_shin])
def test_devig_sums_to_one_and_keeps_order(fn):
    p = fn(ODDS)
    assert p.sum() == pytest.approx(1)
    assert p[0] > p[1] > p[2]


def test_power_and_shin_take_more_margin_from_longshots():
    mult, power, shin = devig_multiplicative(ODDS), devig_power(ODDS), devig_shin(ODDS)
    assert power[0] > mult[0] and power[2] < mult[2]
    assert shin[0] > mult[0] and shin[2] < mult[2]


def test_shin_z_zero_without_margin_and_positive_with():
    fair = [1 / 0.5, 1 / 0.3, 1 / 0.2]
    assert shin_z(fair) == 0.0
    assert devig_shin(fair) == pytest.approx([0.5, 0.3, 0.2])
    assert 0 < shin_z(ODDS) < 0.1


def test_shin_reproduces_known_two_way_case():
    # Symmetric two-way market: every method must give 50/50.
    for fn in (devig_multiplicative, devig_power, devig_shin):
        assert fn([1.91, 1.91]) == pytest.approx([0.5, 0.5])


# ----------------------------------------------------------------------------- staking
def test_ev_and_kelly():
    assert ev(0.55, 2.0) == pytest.approx(0.10)
    assert kelly(0.55, 2.0, fraction=1.0) == pytest.approx(0.10)       # (b*p - q)/b = (0.55 - 0.45)/1
    assert kelly(0.55, 2.0) == pytest.approx(0.025)                     # quarter Kelly
    assert kelly(0.40, 2.0) == 0.0                                      # no edge -> no bet
    assert kelly(0.5, 1.0) == 0.0


def test_kelly_settlements_matches_closed_form_and_handles_half_losses():
    simple = {"win": 0.55, "half_win": 0, "push": 0, "half_lose": 0, "lose": 0.45}
    assert kelly_settlements(simple, 2.0) == pytest.approx(kelly(0.55, 2.0), abs=1e-4)
    quarter = {"win": 0.262, "half_win": 0, "push": 0, "half_lose": 0.27, "lose": 0.468}
    assert kelly_settlements(quarter, 4.23) > 0.01   # the old two-outcome shortcut said 0
    assert kelly_settlements({"win": 0.3, "half_win": 0, "push": 0, "half_lose": 0.2, "lose": 0.5}, 2.0) == 0.0


# ----------------------------------------------------------------------------- scoring
def test_hard_gate_and_score_formula():
    i = B.Inputs(market="1x2", selection="home", line=None, label="x", p_model=0.55, sigma=0.02, odds=2.0,
                 bookmaker="b", p_market=0.50, market_weight=0.5)
    v = B.value(i)
    assert v["p"] == pytest.approx(0.525)                 # 0.5*0.55 + 0.5*0.50
    assert v["sigma"] == pytest.approx(0.01)              # model share of sigma
    assert v["ev"] == pytest.approx(0.05) and v["ev_low"] == pytest.approx(0.03)
    sc = B.score(v["ev_low"], reliability=0.8, data_quality=0.6, market_quality=1.0)
    assert sc["eligible"]
    assert sc["score"] == pytest.approx(45 * 0.3 + 25 * 0.8 + 15 * 0.6 + 15 * 1.0)
    gated = B.score(-0.001, 1.0, 1.0, 1.0)
    assert not gated["eligible"] and gated["parts"]["edge"] == 0
    assert B.score(0.5, 0, 0, 0)["parts"]["edge"] == 45   # edge capped at 10%


def test_asian_value_uses_settlements_and_pessimistic_shift():
    settle = {"win": 0.45, "half_win": 0.0, "push": 0.0, "half_lose": 0.25, "lose": 0.30}
    i = B.Inputs(market="ah", selection="home", line=-0.25, label="x", p_model=0, sigma=0, odds=2.2,
                 bookmaker="b", settle=settle, settle_sigma={"win": 0.03})
    v = B.value(i)
    assert v["ev"] == pytest.approx(0.45 * 1.2 - 0.125 - 0.30)
    assert v["ev_low"] == pytest.approx(0.42 * 1.2 - 0.125 - 0.33)
    assert v["p"] == pytest.approx(0.45)


def test_quality_components():
    dq = B.data_quality(lineups=True, news_fresh=None, teams_known=True, trained_matches=1000, xg_share=0, proxy=True)
    assert dq["value"] == pytest.approx((1 + 0.5 + 1 + 0.7) / 4)
    mq = B.market_quality(n_books=4, spread=0.015, sharp=True)
    assert mq["value"] == pytest.approx(0.4 * 0.5 + 0.4 * 0.5 + 0.2)


# ----------------------------------------------------------------------------- ensemble & calibration
def test_tune_weights_prefers_the_informative_model():
    rng = np.random.default_rng(0)
    y = rng.integers(0, 3, 600)
    good = np.full((600, 3), 0.1)
    good[np.arange(600), y] = 0.8
    noise = rng.dirichlet([1, 1, 1], 600)
    w = tune_weights({"good": good, "noise": noise}, y)
    assert w["good"] >= 0.9


def test_isotonic_roundtrip_and_reliability():
    rng = np.random.default_rng(1)
    p = rng.uniform(0.05, 0.9, 2000)
    y = (rng.uniform(size=2000) < p * 0.8).astype(int)    # systematically over-confident
    two = np.column_stack([p, 1 - p])
    iso = Isotonic.fit(two, 1 - y)
    cal = iso.apply(two)
    assert np.allclose(cal.sum(axis=1), 1)
    assert abs(cal[:, 0].mean() - y.mean()) < abs(p.mean() - y.mean())
    assert np.allclose(Isotonic.from_json(iso.to_json()).apply(two), cal)
    table = [{"bin": [0.4, 0.5], "n": 400, "predicted": 0.45, "observed": 0.47}]
    assert calibration_reliability(0.42, table) == pytest.approx((1 - 0.02 / 0.10) * 400 / 500)
    assert calibration_reliability(0.42, None) == 0.5


def test_market_weight_tuning():
    rng = np.random.default_rng(2)
    y = rng.integers(0, 3, 800)
    market = np.full((800, 3), 0.15)
    market[np.arange(800), y] = 0.7
    model = rng.dirichlet([1, 1, 1], 800)
    assert tune_market_weight(model, market, y) <= 0.1   # the informative market should dominate


# ----------------------------------------------------------------------------- adapters
def test_the_odds_api_parsing():
    ko = (utcnow() + timedelta(days=1)).replace(microsecond=0).isoformat() + "Z"
    payload = [{"home_team": "Arsenal", "away_team": "Chelsea", "commence_time": ko, "bookmakers": [
        {"key": "pinnacle", "markets": [
            {"key": "h2h", "outcomes": [{"name": "Arsenal", "price": 2.1}, {"name": "Chelsea", "price": 3.6},
                                        {"name": "Draw", "price": 3.4}]},
            {"key": "totals", "outcomes": [{"name": "Over", "price": 1.95, "point": 2.5},
                                           {"name": "Under", "price": 1.9, "point": 2.5}]},
            {"key": "spreads", "outcomes": [{"name": "Arsenal", "price": 2.0, "point": -0.5},
                                            {"name": "Chelsea", "price": 1.85, "point": 0.5}]}]}]}]
    (ev_,) = the_odds_api.parse_events(payload)
    got = {(q.market, q.selection, q.line): q.price for q in ev_.quotes}
    assert got[("1x2", "home", None)] == 2.1 and got[("1x2", "draw", None)] == 3.4
    assert got[("totals", "over", 2.5)] == 1.95
    assert got[("ah", "home", -0.5)] == 2.0 and got[("ah", "away", 0.5)] == 1.85
    assert not ev_.in_play


def test_polymarket_parsing_and_liquidity_filter():
    def mk(q, yes, liq=1000):
        return {"question": q, "outcomes": '["Yes", "No"]', "outcomePrices": f'["{yes}", "{1 - yes:.3f}"]',
                "sportsMarketType": "moneyline", "gameStartTime": "2026-12-30 15:00:00+00", "liquidity": liq}
    ev = {"title": "Arsenal vs. Chelsea", "markets": [mk("Will Arsenal win on 2026-12-30?", 0.5),
                                                       mk("Will Arsenal vs. Chelsea end in a draw?", 0.27),
                                                       mk("Will Chelsea win on 2026-12-30?", 0.26)]}
    (e,) = polymarket.parse_events([ev], min_liquidity=500)
    probs = {q.selection: 1 / q.price for q in e.quotes}
    assert probs == pytest.approx({"home": 0.5, "draw": 0.27, "away": 0.26}, abs=1e-3)
    assert polymarket.parse_events([ev], min_liquidity=10_000) == []
    assert polymarket.parse_events([{"title": "Who wins the league?", "markets": []}]) == []


# ----------------------------------------------------------------------------- snapshots, board, picks
async def test_demo_odds_ingest_dedupe_board_and_rescore(sessions):
    from app.data import service
    from app.models import service as models
    from app.models.demo_history import ensure_demo_history
    from app.odds import service as odds
    from app.scoring.service import picks, rescore

    async with sessions() as s:
        for d in range(0, 2):
            await service.sync_day(s, "football", utcnow().date() + timedelta(days=d), force=True)
        changed = await odds.refresh(s, "football", live=False)
        assert changed
        assert await odds.refresh(s, "football", live=False) == set()    # nothing new within the cadence
        odds._last_fetch.clear()
        assert await odds.refresh(s, "football", live=False) == set()    # same prices -> no new snapshots

        mid = sorted(changed)[0]
        b = await odds.board(s, mid)
        best, fair = b.best_prices(), b.market_probs()
        assert ("1x2", "home", None) in best
        f = fair[("1x2", "home", None)]
        assert f["source"] == "demo-sharp" and 0 < f["p"] < 1
        assert sum(fair[("1x2", sel, None)]["p"] for sel in ("home", "draw", "away")) == pytest.approx(1, abs=1e-6)

        await ensure_demo_history(s, utcnow().date())
        await models.fit_league(s, "DEMO", n_boot=6)
        from app.data.schema import Match

        m = await s.get(Match, mid)
        rows = await rescore(s, m)
        assert rows and all((r.ev_low > 0) == r.eligible for r in rows)
        assert all(0 <= r.score <= 100 for r in rows)
        start = m.kickoff_utc - timedelta(hours=1)
        out = await picks(s, "football", start, start + timedelta(days=2), demo=True)
        # Only this match has been scored, so the day's eligible count is exactly its eligible rows.
        assert out["counts"]["eligible"] == sum(r.eligible for r in rows)
        upcoming = [b for b in out["bets"] if b["match"]["state"] == "pre"]
        if upcoming:     # Best Bet = highest score among picks that have not kicked off yet
            assert out["best"]["score"] == max(b["score"] for b in upcoming)
        else:            # the demo clock may already have this match in play
            assert out["best"] is None and out["safest"] is None


def test_events_pair_one_to_one_by_closest_kickoff():
    from datetime import datetime
    from types import SimpleNamespace as NS

    from app.data.providers.base import EventOdds
    from app.odds.service import pair_events

    t = datetime(2026, 12, 28, 15, 0)
    team = lambda n: NS(name=n)  # noqa: E731
    m15 = NS(id=1, kickoff_utc=t, home_team=team("Port Calder"), away_team=team("Silverlake"))
    m16 = NS(id=2, kickoff_utc=t + timedelta(hours=1), home_team=team("Port Calder"), away_team=team("Silverlake"))
    e16 = EventOdds(home="Port Calder", away="Silverlake", commence_utc=t + timedelta(hours=1), quotes=[])
    e15 = EventOdds(home="Port Calder", away="Silverlake", commence_utc=t, quotes=[])
    pairs = pair_events([m15, m16], [e16, e15])
    assert {(m.id, e.commence_utc) for m, e in pairs} == {(1, t), (2, t + timedelta(hours=1))}
    assert len(pair_events([m15], [e16, e15])) == 1 and pair_events([m15], [e16, e15])[0][1] is e15
