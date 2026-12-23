"""Repository upserts, change detection and the live poll loop (with the demo provider)."""

from datetime import datetime, timedelta

from app.data import repository as repo
from app.data import service
from app.data.providers.demo import DemoProvider
from app.data.registry import get_registry


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


async def test_upsert_reports_only_changes(sessions):
    clock = Clock(datetime(2026, 12, 5, 10, 30))
    p = DemoProvider("football", clock=clock)
    items = await p.fixtures_for_date(clock.t.date())
    async with sessions() as s:
        first = await repo.upsert_matches(s, items)
        await s.commit()
        again = await repo.upsert_matches(s, items)
        await s.commit()
    assert len(first) == len(items) and again == []


async def test_poll_live_tracks_a_match_to_full_time(sessions, monkeypatch):
    clock = Clock(datetime(2026, 12, 5, 9, 55))  # 5 min before the 10:00 showcase game
    reg = get_registry()
    reg.demo["football"] = DemoProvider("football", clock=clock)
    monkeypatch.setattr("app.data.repository.utcnow", clock)
    async with sessions() as s:
        await service.sync_day(s, "football", clock.t.date(), force=True)
        clock.t += timedelta(minutes=10)  # kick-off happened
        changed = await service.poll_live(s, "football")
        assert any(m.state == "live" for m in changed)
        target = next(m for m in changed if m.kickoff_utc == datetime(2026, 12, 5, 10, 0))
        clock.t += timedelta(hours=2)  # long after the final whistle
        await service.poll_live(s, "football")
        await s.refresh(target)
        assert target.state == "post" and target.clock == "FT"


async def test_poll_skips_provider_when_nothing_live(sessions, monkeypatch):
    calls = {"n": 0}

    class Spy(DemoProvider):
        async def live_matches(self):
            calls["n"] += 1
            return await super().live_matches()

    reg = get_registry()
    reg.demo["basketball"] = Spy("basketball")
    async with sessions() as s:
        assert await service.poll_live(s, "basketball") == []
    assert calls["n"] == 0


async def test_live_events_job_pushes_only_changed_timelines(sessions, monkeypatch):
    from app.jobs import scheduler

    clock = Clock(datetime(2026, 12, 5, 10, 40))  # 10:00 showcase game in the first half
    reg = get_registry()
    reg.demo["football"] = DemoProvider("football", clock=clock)
    monkeypatch.setattr("app.data.repository.utcnow", clock)
    monkeypatch.setattr("app.jobs.scheduler.utcnow", clock)
    pushed: list[int] = []

    async def capture(match_id, events):
        pushed.append(match_id)

    monkeypatch.setattr(scheduler, "broadcast_events", capture)
    scheduler._events_digest.clear()
    async with sessions() as s:
        await service.sync_day(s, "football", clock.t.date(), force=True)
    await scheduler.live_events_job()
    first = list(pushed)
    assert first, "a live demo match should push its timeline"
    await scheduler.live_events_job()
    assert pushed == first  # nothing changed, nothing re-sent
