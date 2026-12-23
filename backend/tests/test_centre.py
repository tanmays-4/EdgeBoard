"""Match centre: API-Football parsers, H2H orientation, persistence/staleness, demo consistency."""

from datetime import date, datetime, timedelta

from app.api.centre import summarise_h2h
from app.core.time import utcnow
from app.data import repository as repo
from app.data.centre import get_centre, tabs_for
from app.data.centre_types import H2HMatch, MatchCentre
from app.data.http import ProviderUnavailable
from app.data.providers import api_basketball, api_football
from app.data.providers.demo import DemoProvider
from app.data.registry import get_registry

HOME = "42"
EVENTS = [
    {"time": {"elapsed": 12, "extra": None}, "team": {"id": 42}, "player": {"name": "B. Saka"},
     "assist": {"name": "M. Odegaard"}, "type": "Goal", "detail": "Normal Goal"},
    {"time": {"elapsed": 45, "extra": 2}, "team": {"id": 49}, "player": {"name": "C. Palmer"},
     "assist": {}, "type": "Goal", "detail": "Penalty"},
    {"time": {"elapsed": 60}, "team": {"id": 49}, "player": {"name": "X"}, "type": "Card", "detail": "Second Yellow card"},
    {"time": {"elapsed": 70}, "team": {"id": 42}, "player": {"name": "In"}, "assist": {"name": "Out"},
     "type": "subst", "detail": "Substitution 1"},
]


def test_parse_events():
    ev = api_football.parse_events(EVENTS, HOME)
    assert [(e.side, e.kind) for e in ev] == [("home", "goal"), ("away", "penalty"), ("away", "second_yellow"), ("home", "sub")]
    assert ev[0].related == "M. Odegaard" and ev[1].extra == 2
    assert (ev[3].player, ev[3].related) == ("In", "Out")


def test_parse_lineups_and_stats_and_injuries():
    lu = api_football.parse_lineups([{
        "team": {"id": 42}, "formation": "4-3-3", "coach": {"name": "Coach"},
        "startXI": [{"player": {"name": "GK", "number": 1, "pos": "G", "grid": "1:1"}}],
        "substitutes": [{"player": {"name": "Sub", "number": 30, "pos": "M", "grid": None}}]}], HOME)
    assert lu[0].side == "home" and lu[0].start[0].grid == "1:1" and lu[0].subs[0].name == "Sub"
    stats = api_football.parse_statistics([
        {"team": {"id": 42}, "statistics": [{"type": "Ball Possession", "value": "61%"},
                                             {"type": "expected_goals", "value": "1.84"},
                                             {"type": "Total Shots", "value": 14}]},
        {"team": {"id": 49}, "statistics": [{"type": "Ball Possession", "value": "39%"},
                                             {"type": "expected_goals", "value": "0.40"},
                                             {"type": "Total Shots", "value": None}]}], HOME)
    by = {s.key: s for s in stats}
    assert (by["possession"].home, by["possession"].away) == (61, 39)
    assert by["xg"].home == 1.84 and by["shots"].away is None
    inj = api_football.parse_injuries([{"team": {"id": 49}, "player": {"name": "R. James", "type": "Missing Fixture",
                                                                       "reason": "Hamstring"}},
                                       {"team": {"id": 42}, "player": {"name": "Q", "type": "Questionable"}}], HOME)
    assert [(i.side, i.status) for i in inj] == [("away", "out"), ("home", "doubtful")]


def test_parse_standings_football_and_basketball():
    fb = api_football.parse_standings({"response": [{"league": {"standings": [[
        {"rank": 1, "team": {"id": 42, "name": "Arsenal"}, "points": 30, "group": "Premier League",
         "all": {"played": 12, "win": 9, "draw": 3, "lose": 0, "goals": {"for": 25, "against": 7}}, "form": "WWDWW"}]]}}]})
    assert fb[0].name == "Premier League" and fb[0].rows[0].points == 30
    bb = api_basketball.parse_standings({"response": [[
        {"position": 1, "team": {"id": 1, "name": "A"}, "group": {"name": "East"},
         "games": {"played": 20, "win": {"total": 15}, "lose": {"total": 5}}, "points": {"for": 2300, "against": 2150}}]]})
    assert bb[0].name == "East" and bb[0].rows[0].win == 15 and bb[0].rows[0].draw is None


def test_h2h_summary_is_oriented_to_todays_teams():
    t = datetime(2026, 1, 1)
    meetings = [
        H2HMatch(date=t, home="A", away="B", home_score=2, away_score=0, current_home_was_home=True),   # A win
        H2HMatch(date=t, home="B", away="A", home_score=3, away_score=1, current_home_was_home=False),  # B win
        H2HMatch(date=t, home="B", away="A", home_score=1, away_score=1, current_home_was_home=False),  # draw
    ]
    s = summarise_h2h(meetings)
    assert (s.home_wins, s.draws, s.away_wins, s.home_goals, s.away_goals) == (1, 1, 1, 4, 4)


async def _demo_match(s, clock):
    p = DemoProvider("football", clock=clock)
    get_registry().demo["football"] = p
    items = await p.fixtures_for_date(clock().date())
    await repo.upsert_matches(s, items)
    await s.commit()
    rows = await repo.matches_between(s, "football", datetime.combine(clock().date(), datetime.min.time()),
                                      datetime.combine(clock().date(), datetime.min.time()) + timedelta(days=1))
    return p, next(m for m in rows if m.state == "live")


async def test_centre_is_persisted_then_served_from_db_and_stale_on_failure(sessions, monkeypatch):
    now = utcnow()
    # Demo clock pinned to 10:30 UTC, when the 10:00 showcase game is always in play.
    demo_now = datetime.combine(now.date(), datetime.min.time()) + timedelta(hours=10, minutes=30)
    async with sessions() as s:
        p, m = await _demo_match(s, lambda: demo_now)
        assert tabs_for(m)[:3] == ["overview", "lineups", "stats"]
        calls = {"n": 0}
        real = p.match_centre

        async def spy(match):
            calls["n"] += 1
            return await real(match)

        monkeypatch.setattr(p, "match_centre", spy)
        first = await get_centre(s, m)
        second = await get_centre(s, m)
        assert calls["n"] == 1  # second read came from the DB (30 s TTL while live)
        assert [e.model_dump() for e in first.events] == [e.model_dump() for e in second.events]
        assert len(second.lineups) == 2 and second.lineups[0].side == "home"

        async def boom(match):
            raise ProviderUnavailable("down")

        monkeypatch.setattr(p, "match_centre", boom)
        monkeypatch.setattr("app.data.centre.utcnow", lambda: now + timedelta(minutes=5))
        stale = await get_centre(s, m)
        assert stale.stale and len(stale.lineups) == 2


async def test_demo_centre_only_grows_and_stays_consistent():
    from types import SimpleNamespace as NS

    from app.data.providers import demo_centre

    day = date(2026, 12, 5)
    seen: list[set] = []
    for minute in range(0, 100, 10):
        now = datetime(2026, 12, 5, 10, 0) + timedelta(minutes=minute + (15 if minute > 45 else 0))
        n = next(x for x in await DemoProvider("football", clock=lambda now=now: now).fixtures_for_date(day)
                 if x.kickoff_utc == datetime(2026, 12, 5, 10, 0))
        row = NS(provider_id=n.provider_id, state=n.state, minute=n.minute, details=n.details,
                 home_score=n.home_score, away_score=n.away_score, sport="football",
                 home_team=NS(name=n.home.name), away_team=NS(name=n.away.name))
        c: MatchCentre = demo_centre.centre(row)
        evs = {(e.minute, e.side, e.kind, e.player) for e in c.events}
        if seen:
            assert seen[-1] <= evs  # earlier events never change or vanish
        seen.append(evs)
        goals = {s: sum(e.side == s and e.kind in ("goal", "penalty", "own_goal") for e in c.events) for s in ("home", "away")}
        assert (goals["home"], goals["away"]) == (n.home_score or 0, n.away_score or 0)
        stats = {r.key: r for r in c.stats}
        if stats:
            assert stats["shots_on"].home >= goals["home"] and stats["shots"].home >= stats["shots_on"].home
        booked = [e.player for e in c.events if e.kind == "yellow" and e.side == "home"]
        assert len(booked) == len(set(booked))
