"""Paper wallet: stake sizing, exposure caps, stop-loss, settlement of every market (incl. split
handicaps and voided parlay legs), ledger consistency and immutability, parlay engine."""

from datetime import timedelta
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import func, select, text

from app.core.time import utcnow
from app.data.schema import BetCandidate, LedgerEntry, Match, PaperBet, PaperBetLeg
from app.wallet import agent, ledger, parlays
from app.wallet.settlement import bet_status, factor, leg_result, settle_pending


def M(h, a, state="post", sport="football", details=None, status_long=None, home="Home FC", away="Away FC"):
    return NS(state=state, sport=sport, home_score=h, away_score=a, details=details or {},
              status_long=status_long, home_team=NS(name=home), away_team=NS(name=away))


# ----------------------------------------------------------------------------- settlement rules
@pytest.mark.parametrize("market,sel,line,h,a,expected", [
    ("1x2", "home", None, 2, 1, "won"), ("1x2", "draw", None, 1, 1, "won"), ("1x2", "away", None, 2, 1, "lost"),
    ("totals", "over", 2.5, 2, 1, "won"), ("totals", "under", 2.5, 2, 1, "lost"),
    ("totals", "over", 3.0, 2, 1, "void"),                  # whole line: push
    ("totals", "over", 2.75, 2, 1, "half_won"),             # 3 goals: win on 2.5, push on 3.0
    ("totals", "under", 2.25, 1, 1, "half_won"),            # 2 goals: push on 2.0, win on 2.5
    ("btts", "yes", None, 1, 1, "won"), ("btts", "no", None, 2, 0, "won"),
    ("ah", "home", -0.5, 1, 0, "won"), ("ah", "home", -1.0, 1, 0, "void"),
    ("ah", "home", -0.25, 1, 1, "half_lost"),               # draw: lose on -0.5, push on 0
    ("ah", "home", -0.75, 1, 0, "half_won"),                # 1-goal win: win on -0.5, push on -1
    ("ah", "away", 0.25, 1, 1, "half_won"),                 # draw: push on 0, win on +0.5
    ("ah", "away", 1.25, 2, 0, "lost"),                     # 0-2: loses on both +1.0 and +1.5
    ("ah", "away", 1.75, 2, 0, "half_lost"),                # 0-2: push on +2.0, lose on +1.5
    ("spread", "home", -4.5, 100, 95, "won"), ("ml", "away", None, 100, 95, "lost"),
])
def test_leg_results(market, sel, line, h, a, expected):
    assert leg_result(market, sel, line, M(h, a)) == expected


def test_settlement_uses_90_minutes_void_when_called_off_and_waits_otherwise():
    et = M(3, 2, details={"score": {"fulltime": {"home": 2, "away": 2}}})
    assert leg_result("1x2", "draw", None, et) == "won"          # draw after 90', home won in extra time
    assert leg_result("1x2", "home", None, M(None, None, state="off")) == "void"
    assert leg_result("1x2", "home", None, M(1, 0, state="live")) is None
    cricket = M(None, None, sport="cricket", status_long="Home FC won by 5 wkts")
    assert leg_result("ml", "home", None, cricket) == "won"
    assert leg_result("ml", "home", None, M(None, None, sport="cricket", status_long="Match tied")) == "void"


def test_payout_factors_and_parlay_status():
    assert factor("won", 2.0) == 2.0 and factor("lost", 2.0) == 0.0 and factor("void", 2.0) == 1.0
    assert factor("half_won", 2.0) == pytest.approx(1.5) and factor("half_lost", 2.0) == 0.5
    assert bet_status(["won", "void", "won"], 4.0, 1.0) == "won"
    assert bet_status(["won", "lost"], 0.0, 1.0) == "lost"
    assert bet_status(["void", "void"], 1.0, 1.0) == "void"
    assert bet_status(["won", "half_lost"], 1.0, 1.0) == "partial"


# ----------------------------------------------------------------------------- wallet + agent integration
async def _demo_world(s, n_days=2):
    """Demo fixtures, odds, a fitted model and scored candidates."""
    from app.data import service
    from app.models import service as models
    from app.models.demo_history import ensure_demo_history
    from app.odds import service as odds
    from app.scoring.service import rescore

    for d in range(n_days):
        await service.sync_day(s, "football", utcnow().date() + timedelta(days=d), force=True)
    await ensure_demo_history(s, utcnow().date())
    await models.fit_league(s, "DEMO", n_boot=6)
    changed = await odds.refresh(s, "football", live=False)
    for mid in sorted(changed):
        await rescore(s, await s.get(Match, mid))


async def test_agent_rules_ledger_and_settlement(sessions):
    async with sessions() as s:
        await _demo_world(s)
        w = await ledger.active_wallet(s)
        assert (await ledger.state(s, w))["balance"] == 500.0
        out = await agent.run(s, trigger="test")
        assert out["placed"], out
        st = await ledger.state(s, w)
        # Exposure cap and per-bet cap
        assert st["pending_exposure"] <= 0.25 * 500 + 1e-6
        bets = (await s.scalars(select(PaperBet).where(PaperBet.wallet_id == w.id))).all()
        singles = [b for b in bets if b.kind == "single"]
        assert all(1.0 <= b.stake <= 0.05 * 500 + 1e-6 for b in singles)
        # Stake = quarter Kelly on p - sigma (capped)
        for b in singles:
            assert b.stake == pytest.approx(round(500 * min(b.meta["kelly_low"], 0.05), 2))
        # One bet per market per match, never both sides
        legs = (await s.scalars(select(PaperBetLeg))).all()
        pairs = [(lg.match_id, lg.market) for lg in legs if lg.bet_id in {b.id for b in singles}]
        assert len(pairs) == len(set(pairs))
        # Ledger consistency: available = 500 - stakes; balance = available + exposure
        total = await s.scalar(select(func.sum(LedgerEntry.amount)).where(LedgerEntry.wallet_id == w.id))
        assert total == pytest.approx(500 - sum(b.stake for b in bets))
        assert st["balance"] == pytest.approx(500.0)
        # A second run places nothing new on the same markets
        again = await agent.run(s, trigger="test")
        assert all(p["bet_id"] not in {b.id for b in bets} for p in again["placed"])

        # Finish every match: settle, check payouts land in the ledger
        for lg in legs:
            m = await s.get(Match, lg.match_id)
            m.state, m.home_score, m.away_score = "post", 2, 1
        await s.commit()
        settled = await settle_pending(s)
        assert settled
        for b in settled:
            exp = b.stake * {"won": b.odds, "lost": 0, "void": 1}.get(b.status, b.payout / b.stake)
            assert b.payout == pytest.approx(round(exp, 2), abs=0.01)
        total = await s.scalar(select(func.sum(LedgerEntry.amount)).where(LedgerEntry.wallet_id == w.id))
        st = await ledger.state(s, w)
        assert st["available"] == pytest.approx(total)
        assert st["balance"] == pytest.approx(st["available"] + st["pending_exposure"])


async def test_ledger_is_append_only(sessions):
    async with sessions() as s:
        w = await ledger.active_wallet(s)
        eid = await s.scalar(select(LedgerEntry.id).where(LedgerEntry.wallet_id == w.id))
        with pytest.raises(Exception, match="append-only"):
            await s.execute(text(f"UPDATE ledger_entries SET amount = 999 WHERE id = {eid}"))
        await s.rollback()
        with pytest.raises(Exception, match="append-only"):
            await s.execute(text(f"DELETE FROM ledger_entries WHERE id = {eid}"))
        await s.rollback()


async def test_stop_loss_pauses_and_resume(sessions):
    async with sessions() as s:
        w = await ledger.active_wallet(s)
        await ledger.append(s, w, "bet_lost", -250.0, note="test loss")   # bankroll 250 vs peak 500
        await s.commit()
        out = await agent.run(s, trigger="test")
        assert "Stop-loss" in out["paused"]
        assert (await agent.run(s, trigger="test"))["paused"]            # stays paused
        w = await ledger.resume(s)
        assert not w.paused and w.peak_bankroll == pytest.approx(250.0)


async def test_reset_archives_history(sessions):
    async with sessions() as s:
        w1 = await ledger.active_wallet(s)
        w2 = await ledger.reset(s)
        assert w2.id != w1.id and w2.epoch == w1.epoch + 1
        assert (await ledger.state(s, w2))["balance"] == 500.0
        kinds = (await s.scalars(select(LedgerEntry.kind).where(LedgerEntry.wallet_id == w1.id))).all()
        assert "reset" in kinds and "deposit_initial" in kinds          # old ledger kept


async def test_voided_parlay_leg_is_recalculated_without_it(sessions):
    async with sessions() as s:
        await _demo_world(s, n_days=1)
        w = await ledger.active_wallet(s)
        ms = (await s.scalars(select(Match).where(Match.state == "pre").limit(2))).unique().all()
        bet = PaperBet(wallet_id=w.id, kind="parlay", tier="safe", stake=10.0, odds=2.0 * 3.0, p=0.3, p_low=0.25,
                       ev=0.8, ev_low=0.5, score=None, sport="football", league="x", market="parlay",
                       label="Safe parlay (2 legs)", explanation="test")
        s.add(bet)
        await s.flush()
        for m, o in zip(ms, (2.0, 3.0), strict=True):
            s.add(PaperBetLeg(bet_id=bet.id, match_id=m.id, market="1x2", selection="home", line=None,
                              label="home", odds=o, bookmaker="b", p=0.5, sigma=0.01, score=80, kickoff=m.kickoff_utc))
        await ledger.append(s, w, "bet_placed", -10.0, bet_id=bet.id)
        ms[0].state, ms[0].home_score, ms[0].away_score = "post", 1, 0      # won @ 2.0
        ms[1].state = "off"                                                 # postponed -> void
        await s.commit()
        (settled,) = await settle_pending(s)
        assert settled.status == "won" and settled.payout == pytest.approx(20.0)   # 10 * 2.0 * 1


# ----------------------------------------------------------------------------- parlay engine
def test_parlay_choice_respects_tier_rules():
    pool = [{"match_id": i, "score": sc, "p": p, "sigma": 0.02, "odds": o, "label": f"L{i}", "ev_low": 0.05}
            for i, (sc, p, o) in enumerate([(90, 0.8, 1.35), (85, 0.75, 1.45), (80, 0.72, 1.5), (78, 0.71, 1.52),
                                             (65, 0.55, 2.0), (62, 0.52, 2.1), (55, 0.4, 2.8), (52, 0.35, 3.2)])]
    pool.append({**pool[0], "label": "same match, other market", "score": 95})   # must not double up a match
    safe = parlays.choose(pool, {"min_score": 75, "min_p": 0.7, "min_legs": 2, "max_legs": 3, "min_combined_p": 0.4}, 14)
    assert safe and 2 <= len(safe) <= 3
    assert all(lg["score"] >= 75 and lg["p"] >= 0.7 for lg in safe)
    assert len({lg["match_id"] for lg in safe}) == len(safe)
    assert parlays.combine(safe)["combined_p"] >= 0.4
    risky = parlays.choose(pool, {"min_score": 50, "min_p": 0, "min_legs": 4, "max_legs": 6, "min_combined_p": 0}, 14)
    assert risky and 4 <= len(risky) <= 6
    assert parlays.combine(risky)["combined_ev_low"] > 0
    # The most likely valid 4-leg combination wins, not the longest odds.
    assert len(risky) == 4 and {lg["match_id"] for lg in risky} == {0, 1, 2, 3}
    assert parlays.choose(pool, {"min_score": 99, "min_p": 0, "min_legs": 2, "max_legs": 3, "min_combined_p": 0}, 14) is None
    c = parlays.combine([{"p": 0.5, "sigma": 0.1, "odds": 2.0}, {"p": 0.5, "sigma": 0.1, "odds": 2.2}])
    assert c["combined_p"] == pytest.approx(0.25) and c["combined_odds"] == pytest.approx(4.4)
    assert c["combined_ev"] == pytest.approx(0.25 * 4.4 - 1) and c["combined_ev_low"] == pytest.approx(0.16 * 4.4 - 1)


def test_weekend_window_ends_monday_morning():
    from datetime import datetime

    start, end = parlays.weekend_window(datetime(2026, 12, 25, 12, 30))   # Friday 18:00 IST
    assert end > start and end.weekday() == 0 and end.hour == 0 and end.minute == 30   # Mon 06:00 IST = 00:30 UTC


async def test_wallet_api(sessions):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app()) as c:
        w = c.get("/api/wallet").json()
        assert w["balance"] == 500.0 and w["currency"] == "P"
        assert c.post("/api/wallet/reset", json={}).status_code == 400
        assert c.post("/api/wallet/reset", json={"confirm": True}).json()["epoch"] == w["epoch"] + 1
        assert c.get("/api/track-record").json()["honesty_note"].startswith("Small sample")
        assert c.get("/api/parlays").status_code == 200


async def test_pick_log_records_every_eligible_pick_and_settles_flat(sessions):
    from app.data.schema import PickLog
    from app.wallet import picklog, stats

    async with sessions() as s:
        await _demo_world(s)
        eligible = (await s.scalars(select(BetCandidate).where(BetCandidate.eligible.is_(True)))).all()
        assert eligible
        mids = {c.match_id for c in eligible}
        for mid in mids:                       # kick everything off now
            (await s.get(Match, mid)).kickoff_utc = utcnow() - timedelta(minutes=5)
        await s.commit()
        n = await picklog.log_kicked_off(s)
        assert n == len(eligible)
        assert await picklog.log_kicked_off(s) == 0          # idempotent
        rows = (await s.scalars(select(PickLog))).all()
        assert sum(r.tier == "best" for r in rows) >= 1
        for mid in mids:
            m = await s.get(Match, mid)
            m.state, m.home_score, m.away_score = "post", 2, 1
        await s.commit()
        assert await picklog.settle(s) == len(rows)
        for r in (await s.scalars(select(PickLog))).all():
            assert r.pl == pytest.approx(picklog.PL[r.result](r.odds), abs=1e-4)
        rec = await stats.picks_record(s)
        assert rec["settled"] == len(rows) and rec["money"]["staked"] == len(rows)
        assert rec["weekly"] and "best" in rec["by_tier"]


async def test_each_browser_gets_its_own_wallet(sessions):
    from fastapi.testclient import TestClient

    from app.main import create_app

    a = {"X-EdgeBoard-User": "11111111-aaaa-4bbb-8ccc-000000000001"}
    b = {"X-EdgeBoard-User": "22222222-aaaa-4bbb-8ccc-000000000002"}
    with TestClient(create_app()) as c:
        wa, wb, shared = c.get("/api/wallet", headers=a).json(), c.get("/api/wallet", headers=b).json(), c.get("/api/wallet").json()
        assert len({wa["wallet_id"], wb["wallet_id"], shared["wallet_id"]}) == 3
        assert c.post("/api/wallet/reset", json={"confirm": True}, headers=a).json()["epoch"] == 2
        assert c.get("/api/wallet", headers=b).json()["epoch"] == 1               # b untouched
        # Another browser's wallet (even archived) is not readable
        assert c.get(f"/api/wallet/history?wallet_id={wa['wallet_id']}", headers=b).status_code == 404
        assert c.get(f"/api/wallet/history?wallet_id={wa['wallet_id']}", headers=a).status_code == 200
        # A malformed id falls back to the shared default wallet
        assert c.get("/api/wallet", headers={"X-EdgeBoard-User": "x; drop"}).json()["wallet_id"] == shared["wallet_id"]
    async with sessions() as s:
        assert set(await ledger.active_users(s, 14)) == {"me", a["X-EdgeBoard-User"], b["X-EdgeBoard-User"]}


async def test_admin_token_guards_admin_endpoints(sessions, monkeypatch):
    from fastapi.testclient import TestClient

    from app.core import config
    from app.main import create_app

    with TestClient(create_app()) as c:
        assert c.get("/api/admin/status").status_code == 200                 # no token configured: open
    monkeypatch.setenv("ADMIN_TOKEN", "test-admin-token-123")
    config.get_settings.cache_clear()
    with TestClient(create_app()) as c:
        assert c.get("/api/admin/status").status_code == 401
        assert c.get("/api/admin/status", headers={"X-Admin-Token": "wrong"}).status_code == 401
        assert c.get("/api/admin/status", headers={"X-Admin-Token": "test-admin-token-123"}).status_code == 200
        assert c.post("/api/parlays/build").status_code == 401
        assert "test-admin-token-123" not in c.get("/api/health").text


async def test_concurrent_first_requests_open_one_wallet(sessions):
    import asyncio

    from app.data.schema import Wallet

    async def first_visit():
        async with sessions() as s:
            return (await ledger.active_wallet(s, "33333333-aaaa-4bbb-8ccc-000000000003")).id

    ids = await asyncio.gather(*(first_visit() for _ in range(6)))
    assert len(set(ids)) == 1
    async with sessions() as s:
        n = await s.scalar(select(func.count()).select_from(Wallet).where(Wallet.user_id.like("3333%")))
        assert n == 1
