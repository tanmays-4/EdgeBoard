"""Background jobs (APScheduler on the app's asyncio loop). Cadence lives in config/providers.yaml.

* live_scores      every 30 s: poll each sport only if it has live candidates, through the
                   live fallback chain, then broadcast changed matches over /ws/live.
* live_events      every 30 s: refresh timeline/stats for live matches whose provider has
                   match-centre data; push changed timelines over /ws/live.
* fixtures_sync    every 6 h: refresh the date-strip window (yesterday .. +7 days, padded
                   one UTC day each side for time zones).
* news             every 15 min: RSS feeds + team searches for top fixtures in the next 36 h.
* news_prekickoff  every 5 min: one extra team-news pass ~90 min before each kick-off.
* odds_prematch    every 2 min: poll odds sources for upcoming matches at a per-match cadence
                   (30 min > 24 h out, 10 min < 24 h, 2 min in the final hour), then rescore.
* odds_live        every 60 s: in-play odds for live matches.
* value_refresh    every 5 min: rescore upcoming matches whose prediction was invalidated
                   (new lineups / injuries) or that have no candidates yet.
* settlement       every 10 min: log every eligible pick of matches that kicked off (pick log),
                   settle paper bets and logged picks on finished matches (closing odds, CLV).
* agent            every 2 h: the paper-betting agent (config/wallet.toml rules).
* agent_prekickoff every 5 min: extra agent runs 60 and 15 min before kick-off of matches
                   with an eligible bet (lineups are usually confirmed by then).
* parlays_build    Friday 18:00 (SCHEDULER_TIMEZONE): Safe / Medium / Risky weekend parlays.
* calibration      weekly: snapshot of the paper track record's calibration and scores.
* model_refit      nightly (models.toml cron): refresh this season's results, refit Elo +
                   Dixon-Coles (+ bootstrap) per league, recompute upcoming predictions.

Jobs that hit quota-limited providers ask the budget manager first, which stretches
their effective interval so the quota lasts the whole period. Every run is recorded
by the job tracker for the admin page. Later steps add odds snapshots, settlement,
nightly refit, the Friday parlay build and the paper-betting agent.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

from app.api.realtime import broadcast_events, broadcast_matches, broadcast_odds, broadcast_picks
from app.core.config import get_settings
from app.core.db import session_factory
from app.core.providers_config import providers_config
from app.core.time import utcnow
from app.data import service
from app.data.centre import get_centre
from app.data.providers.base import SPORTS
from app.data.registry import get_registry
from app.data.schema import Competition, Match, Team
from app.jobs.tracker import tracked
from app.news import service as news
from app.news.config import news_config

log = logging.getLogger(__name__)


@tracked("live_scores")
async def live_poll_job() -> str:
    """One live tick across all sports; a failure in one sport never stops the others."""
    summary = []
    for sport in SPORTS:
        try:
            async with session_factory()() as s:
                changed = await service.poll_live(s, sport)
                if changed:
                    summary.append(f"{sport}: {len(changed)} changed")
                    await broadcast_matches(changed)
        except Exception:  # noqa: BLE001 - keep the loop alive
            log.exception("live poll failed for %s", sport)
    return ", ".join(summary) or "no changes"


_events_digest: dict[int, str] = {}


@tracked("live_events")
async def live_events_job() -> str:
    """Refresh centre data for live matches (30 s TTL) and push timelines that changed."""
    pushed = 0
    async with session_factory()() as s:
        live = (await s.scalars(select(Match).where(
            Match.state == "live", Match.kickoff_utc >= utcnow() - timedelta(hours=5)))).unique().all()
        for m in live:
            try:
                c = await get_centre(s, m, job="live_events")
            except Exception:  # noqa: BLE001
                log.exception("live events failed for match %s", m.id)
                continue
            if c is None:
                continue
            events = [e.model_dump() for e in c.events]
            digest = hashlib.sha1(json.dumps(events, sort_keys=True).encode()).hexdigest()
            if _events_digest.get(m.id) != digest:
                _events_digest[m.id] = digest
                await broadcast_events(m.id, events)
                pushed += 1
    return f"{len(live)} live, {pushed} timelines pushed"


def _window_days():
    st = get_settings()
    today = utcnow().date()
    return [today + timedelta(days=d) for d in range(-st.sync_days_back - 1, st.sync_days_ahead + 2)]


@tracked("fixtures_sync")
async def fixtures_sync_job() -> str:
    """Refresh fixture lists for the visible date window (stale days only, budget-gated)."""
    for sport in SPORTS:
        try:
            async with session_factory()() as s:
                await service.ensure_days(s, sport, _window_days(), job="fixtures_sync")
        except Exception:  # noqa: BLE001
            log.exception("fixtures sync failed for %s", sport)
    return "ok"


async def _upcoming_teams(s, start: timedelta, end: timedelta, top_only: bool) -> list[Team]:
    """Teams in real (non-demo) matches kicking off between now+start and now+end."""
    now = utcnow()
    q = (select(Match).join(Competition, Competition.id == Match.competition_id)
         .where(Match.is_demo.is_(False), Match.kickoff_utc >= now + start, Match.kickoff_utc <= now + end))
    if top_only:
        q = q.where(Competition.priority < 500)
    teams: dict[int, Team] = {}
    for m in (await s.scalars(q.order_by(Competition.priority, Match.kickoff_utc))).unique():
        teams.setdefault(m.home_team.id, m.home_team)
        teams.setdefault(m.away_team.id, m.away_team)
    return list(teams.values())


@tracked("news")
async def news_job() -> str:
    """General feeds per sport, then team searches for top fixtures in the next 36 h."""
    provider = get_registry().news
    total = 0
    for sport in SPORTS:
        try:
            async with session_factory()() as s:
                total += await news.refresh_general(s, provider, sport)
        except Exception:  # noqa: BLE001
            log.exception("news refresh failed for %s", sport)
    async with session_factory()() as s:
        teams = await _upcoming_teams(s, timedelta(0), timedelta(hours=36), top_only=True)
        for team in teams[: news_config().max_teams_per_run]:
            total += await news.refresh_team(s, provider, team, ttl=timedelta(minutes=30))
    return f"{total} new articles"


_prekick_done: set[int] = set()


@tracked("news_prekickoff")
async def prekickoff_news_job() -> str:
    """Extra news pass ~90 min before kick-off, when team news and lineups break."""
    provider = get_registry().news
    done = 0
    async with session_factory()() as s:
        now = utcnow()
        q = select(Match).where(Match.is_demo.is_(False),
                                Match.kickoff_utc >= now + timedelta(minutes=85),
                                Match.kickoff_utc <= now + timedelta(minutes=95))
        for m in (await s.scalars(q)).unique():
            if m.id in _prekick_done:
                continue
            _prekick_done.add(m.id)
            for team in (m.home_team, m.away_team):
                await news.refresh_team(s, provider, team, ttl=timedelta(minutes=5))
            done += 1
    return f"{done} matches"


async def _after_odds(changed: set[int]) -> int:
    """Model hooks for matches with new prices: recompute prediction inputs, scores, and push."""
    from app.models import service as models
    from app.scoring.service import rescore

    if not changed:
        return 0
    async with session_factory()() as s:
        for mid in changed:
            m = await s.get(Match, mid)
            if m is None or m.state != "pre":
                continue
            await models.invalidate(s, mid)   # the odds-movement feature changed
            await s.commit()
            await rescore(s, m)
    await broadcast_odds(changed)
    return len(changed)


@tracked("odds_prematch")
async def odds_prematch_job() -> str:
    """Pre-match odds for every sport at the per-match cadence (budget-gated), then rescore."""
    from app.odds import service as odds

    total = 0
    for sport in SPORTS:
        try:
            async with session_factory()() as s:
                changed = await odds.refresh(s, sport, live=False, job="odds_prematch")
            total += await _after_odds(changed)
        except Exception:  # noqa: BLE001
            log.exception("pre-match odds failed for %s", sport)
    return f"{total} matches with new prices"


@tracked("odds_live")
async def odds_live_job() -> str:
    """In-play odds for live matches (stored for line-movement analysis; picks freeze at kick-off)."""
    from app.odds import service as odds

    total = 0
    for sport in SPORTS:
        try:
            async with session_factory()() as s:
                changed = await odds.refresh(s, sport, live=True, job="odds_live")
            total += len(changed)
            await broadcast_odds(changed)
        except Exception:  # noqa: BLE001
            log.exception("live odds failed for %s", sport)
    return f"{total} live matches with new prices"


async def _rescore_upcoming(force: bool) -> int:
    """Rescore upcoming priced matches: all of them (force, after a refit) or only those whose
    prediction was dropped (new lineups / injuries) or that were never scored."""
    from app.data.schema import BetCandidate, OddsSnapshot, PredictionRow
    from app.scoring.service import rescore

    done: set[int] = set()
    async with session_factory()() as s:
        now = utcnow()
        ids = (await s.scalars(select(OddsSnapshot.match_id).distinct().join(Match, Match.id == OddsSnapshot.match_id)
                               .where(Match.state == "pre", Match.kickoff_utc > now,
                                      Match.kickoff_utc <= now + timedelta(days=8)))).all()
        for mid in ids:
            if not force:
                has_pred = await s.get(PredictionRow, mid) is not None
                has_cands = await s.scalar(select(BetCandidate.id).where(BetCandidate.match_id == mid).limit(1))
                if has_pred and has_cands:
                    continue
            await rescore(s, await s.get(Match, mid))
            done.add(mid)
    await broadcast_odds(done)
    return len(done)


@tracked("value_refresh")
async def value_refresh_job() -> str:
    """Rescore matches whose inputs changed since they were last scored."""
    return f"{await _rescore_upcoming(force=False)} matches rescored"


@tracked("model_refit")
async def model_refit_job() -> str:
    """Nightly: current-season results from football-data.co.uk, refit all leagues, precompute predictions."""
    from app.data.http import ProviderUnavailable
    from app.data.schema import HistMatch
    from app.models import service as models
    from app.models.demo_history import LEAGUE as DEMO, ensure_demo_history
    from app.models.history import ingest_fd, season_of

    reg = get_registry()
    async with session_factory()() as s:
        await ensure_demo_history(s, utcnow().date())
        leagues = [lg for lg in (await s.scalars(select(HistMatch.league).distinct())).all() if lg != DEMO]
        start_year = int("20" + season_of(utcnow().date())[:2])
        for lg in leagues:
            try:
                await ingest_fd(s, reg.fetchers["football-data"], lg, start_year)
            except ProviderUnavailable as exc:
                log.info("history refresh %s unavailable: %s", lg, exc)
        fitted = await models.refit_all(s)
        from app.data.schema import BasketballGame
        from app.models import basketball as bb
        from app.models import basketball_service as bbs

        await bb.ensure_demo_history(s, utcnow().date())
        bb_leagues = (await s.scalars(select(BasketballGame.league).distinct())).all()
        if "NBA" in bb_leagues:
            try:
                await bbs.ingest_seasons(s, [utcnow().year if utcnow().month >= 8 else utcnow().year - 1])
            except Exception:  # noqa: BLE001 - a provider outage must not stop the refit
                log.exception("NBA season refresh failed")
        for lg in bb_leagues:
            if await bbs.fit_league(s, lg):
                fitted[f"BB:{lg}"] = 1
        n = await models.precompute_upcoming(s)
    await _rescore_upcoming(force=True)
    return f"fitted {', '.join(f'{k}({v})' for k, v in fitted.items()) or 'nothing'}; {n} predictions"


async def ensure_models() -> None:
    """Startup: demo histories, and a fit for every league (football, basketball, cricket) that has none."""
    from app.data.schema import BasketballGame, HistMatch
    from app.models import basketball as bb
    from app.models import basketball_service as bbs
    from app.models import cricket_service
    from app.models import service as models
    from app.models.demo_history import ensure_demo_history

    async with session_factory()() as s:
        await ensure_demo_history(s, utcnow().date())
        await bb.ensure_demo_history(s, utcnow().date())
        await cricket_service.ensure_demo_fit(s)
        for lg in (await s.scalars(select(HistMatch.league).distinct())).all():
            if not await models.has_fit(s, lg):
                await models.fit_league(s, lg)
        for lg in (await s.scalars(select(BasketballGame.league).distinct())).all():
            if not await bbs.has_fit(s, lg):
                await bbs.fit_league(s, lg)


@tracked("settlement")
async def settlement_job() -> str:
    """Settle paper bets whose matches have finished (or been called off)."""
    from app.wallet import picklog
    from app.wallet.settlement import settle_pending

    async with session_factory()() as s:
        logged = await picklog.log_kicked_off(s)
        settled = await settle_pending(s)
        picks_settled = await picklog.settle(s)
    if settled or picks_settled:
        await broadcast_picks({"type": "bets_settled", "n": len(settled) + picks_settled})
    return f"{len(settled)} bets settled · {logged} picks logged · {picks_settled} picks settled"


@tracked("agent")
async def agent_job(trigger: str = "schedule") -> str:
    """One run of the paper-betting agent."""
    from app.wallet import agent

    from app.wallet import ledger

    async with session_factory()() as s:
        users = await ledger.active_users(s, get_settings().wallet_active_days)
        placed, paused = 0, 0
        for user in users:                       # one pass per wallet seen recently
            out = await agent.run(s, trigger=trigger, user=user)
            placed += len(out.get("placed") or [])
            paused += bool(out.get("paused"))
    if placed:
        await broadcast_picks({"type": "agent_run", "placed": placed})
    return f"{placed} bets placed over {len(users)} wallets ({trigger})" + (f" · {paused} paused" if paused else "")


_prekick_agent: set[tuple[int, int]] = set()


@tracked("agent_prekickoff")
async def agent_prekickoff_job() -> str:
    """Run the agent 60 and 15 minutes before kick-off of matches with an eligible bet."""
    from app.wallet import agent

    async with session_factory()() as s:
        triggers = await agent.due_prekickoff(s, _prekick_agent)
    for t in triggers:
        await agent_job(t)
    return ", ".join(triggers) or "nothing due"


@tracked("parlays_build")
async def parlays_build_job() -> str:
    """Build the weekend's Safe / Medium / Risky parlays for every sport with candidates."""
    from app.wallet import parlays

    n = 0
    async with session_factory()() as s:
        for sport in SPORTS:
            n += len(await parlays.build(s, sport, demo=get_registry().demo_active(sport)))
    await broadcast_picks({"type": "parlays_built", "n": n})
    return f"{n} parlays built"


@tracked("calibration")
async def calibration_job() -> str:
    """Weekly snapshot of the track record's calibration (for the Brier / log-loss trend)."""
    from app.data.schema import CalibrationSnapshot
    from app.wallet import stats

    async with session_factory()() as s:
        tr = await stats.track_record(s)
        acc = tr["accuracy"]
        s.add(CalibrationSnapshot(n=acc.get("n", 0), brier=acc.get("brier"), log_loss=acc.get("log_loss"),
                                  bins=acc.get("calibration", [])))
        await s.commit()
    return f"snapshot of {acc.get('n', 0)} legs"


JOBS = {
    "settlement": settlement_job,
    "agent": agent_job,
    "agent_prekickoff": agent_prekickoff_job,
    "odds_prematch": odds_prematch_job,
    "odds_live": odds_live_job,
    "value_refresh": value_refresh_job,
    "live_scores": live_poll_job,
    "live_events": live_events_job,
    "fixtures_sync": fixtures_sync_job,
    "news": news_job,
    "news_prekickoff": prekickoff_news_job,
}


def build_scheduler() -> AsyncIOScheduler:
    """Create the scheduler with every job registered at its configured cadence (not yet started)."""
    cfg = providers_config()
    sched = AsyncIOScheduler(timezone=get_settings().scheduler_timezone)
    for job_id, fn in JOBS.items():
        sched.add_job(fn, "interval", seconds=cfg.job(job_id).interval_seconds, id=job_id,
                      max_instances=1, coalesce=True)
    from app.models.config import models_config

    tz = get_settings().scheduler_timezone
    sched.add_job(model_refit_job, CronTrigger.from_crontab(models_config().refit_cron, timezone=tz),
                  id="model_refit", max_instances=1, coalesce=True)
    from app.wallet.config import wallet_config

    sched.add_job(parlays_build_job, CronTrigger.from_crontab(wallet_config()["parlays"]["build_cron"], timezone=tz),
                  id="parlays_build", max_instances=1, coalesce=True)
    sched.add_job(calibration_job, CronTrigger(day_of_week="mon", hour=4, timezone=tz), id="calibration",
                  max_instances=1, coalesce=True)
    return sched
