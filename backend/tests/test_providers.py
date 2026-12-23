"""Parsing of provider payloads and the deterministic demo simulation."""

from datetime import date, datetime, timedelta

from app.data.providers import api_basketball, api_football, cricapi
from app.data.providers.demo import DemoProvider

FIXTURE = {
    "fixture": {"id": 1035037, "date": "2026-12-05T15:00:00+00:00",
                "venue": {"name": "Riverside"}, "status": {"long": "Second Half", "short": "2H",
                                                           "elapsed": 90, "extra": 3}},
    "league": {"id": 39, "name": "Premier League", "country": "England", "season": 2026, "round": "R15"},
    "teams": {"home": {"id": 1, "name": "Home FC"}, "away": {"id": 2, "name": "Away FC"}},
    "goals": {"home": 2, "away": 1},
    "score": {"halftime": {"home": 1, "away": 0}},
}


def test_api_football_fixture_parse():
    m = api_football.parse_fixture(FIXTURE)
    assert (m.state, m.status_short, m.clock) == ("live", "2H", "90+3'")
    assert (m.home_score, m.away_score) == (2, 1)
    assert m.kickoff_utc == datetime(2026, 12, 5, 15, 0)
    assert m.competition.priority == 2


def test_api_football_status_map_covers_lifecycle():
    s = api_football.STATUS_STATE
    assert s["NS"] == "pre" and s["HT"] == "live" and s["PEN"] == "post" and s["PST"] == "off"


def test_api_basketball_parse():
    g = {"id": 7, "date": "2026-12-05T01:00:00+00:00", "status": {"short": "Q3", "timer": "5"},
         "league": {"id": 12, "name": "NBA", "season": "2026-2027"}, "country": {"name": "USA"},
         "teams": {"home": {"id": 1, "name": "A"}, "away": {"id": 2, "name": "B"}},
         "scores": {"home": {"quarter_1": 30, "total": 75}, "away": {"quarter_1": 25, "total": 70}}}
    m = api_basketball.parse_game(g)
    assert (m.state, m.clock, m.home_score) == ("live", "Q3 5'", 75)


def test_cricapi_parse_innings_text():
    item = {"id": "abc", "name": "India vs Australia, 2nd ODI, Australia tour of India 2026",
            "matchType": "odi", "status": "India won by 5 wkts", "dateTimeGMT": "2026-12-05T08:00:00",
            "teams": ["India", "Australia"], "matchStarted": True, "matchEnded": True,
            "score": [{"r": 280, "w": 10, "o": 49.2, "inning": "Australia Inning 1"},
                      {"r": 281, "w": 5, "o": 47.1, "inning": "India Inning 1"}]}
    m = cricapi.parse_match(item)
    assert m.state == "post"
    assert m.home_score_text == "281/5 (47.1)"
    assert m.away_score_text == "280 (49.2)"
    assert m.competition.name == "Australia tour of India 2026"


async def test_demo_is_deterministic_and_scores_never_decrease():
    day = date(2026, 12, 5)
    times = [datetime(2026, 12, 5, 0, 0) + timedelta(minutes=5 * i) for i in range(0, 300)]
    for sport in ("football", "basketball"):
        history: dict[str, list[tuple]] = {}
        for t in times:
            p = DemoProvider(sport, clock=lambda t=t: t)
            for m in await p.fixtures_for_date(day):
                history.setdefault(m.provider_id, []).append((m.home_score or 0, m.away_score or 0, m.state))
        for seq in history.values():
            hs = [h for h, _, _ in seq]
            aws = [a for _, a, _ in seq]
            assert hs == sorted(hs) and aws == sorted(aws)
        a = await DemoProvider(sport, clock=lambda: times[100]).fixtures_for_date(day)
        b = await DemoProvider(sport, clock=lambda: times[100]).fixtures_for_date(day)
        assert [(m.provider_id, m.home_score) for m in a] == [(m.provider_id, m.home_score) for m in b]


async def test_demo_always_has_something_live_in_football():
    for hour in range(0, 24, 3):
        now = datetime(2026, 12, 5, hour, 30)
        live = await DemoProvider("football", clock=lambda now=now: now).live_matches()
        assert live, f"nothing live at {now}"


async def test_demo_cricket_reaches_result():
    day = date(2026, 12, 5)
    p = DemoProvider("cricket", clock=lambda: datetime(2026, 12, 6, 12, 0))
    ms = [m for m in await p.fixtures_for_date(day) if m.state != "off"]
    assert ms and all(m.state == "post" and "won by" in (m.status_long or "") for m in ms)


async def test_demo_matches_by_ids_roundtrip():
    now = datetime(2026, 12, 5, 13, 0)
    p = DemoProvider("football", clock=lambda: now)
    ms = await p.fixtures_for_date(date(2026, 12, 5))
    again = await p.matches_by_ids([ms[3].provider_id])
    assert again[0].home.name == ms[3].home.name
