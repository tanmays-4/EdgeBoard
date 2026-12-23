"""Synthetic demo provider: fictional teams, deterministic, time-driven live state.

Used when a sport has no API key (DEMO_MODE=auto) or when DEMO_MODE=on, so the
app is explorable with zero configuration. Every match is a pure function of
(sport, UTC date, index, current time):

* Final scores are drawn once from a seeded RNG (Poisson goals for football,
  Normal points per quarter for basketball, Normal innings totals for cricket).
* The *displayed* score is the part of that final score that has "happened" by
  the current wall-clock time, so the normal live poller sees scores tick up
  and the WebSocket pipeline is exercised end to end without any API.

All teams and competitions are fictional and labelled "(Demo)" in the UI.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from app.core.time import utcnow
from app.data.centre_types import H2HMatch, MatchCentre, StandingGroup
from app.data.providers import demo_centre
from app.data.providers.base import NCompetition, NMatch, NTeam, Sport, SportsDataProvider
from app.data.schema import Match

FOOTBALL_TEAMS = [
    "Port Calder", "Harrowmere", "Redmarsh Athletic", "Kestrel City", "Vale of Orrin",
    "Brackwater United", "Saltcombe Rovers", "Fennick Town", "Westmoor Albion", "Lantern Hill",
    "Fallowmere FC", "Corran Bay", "Ashgrove Wanderers", "Northgate Rangers", "Silverlake",
    "Thornvale Celtic", "Marlow Heath", "Duncairn", "Eastholm", "Glenrock", "Quarry Lane",
    "Bellhaven", "Oakhurst", "Stormpoint",
]
BASKETBALL_TEAMS = [
    "Bayline Comets", "Granite Peaks", "Riverside Rockets", "Harbor Owls", "Summit Lynx",
    "Prairie Storm", "Neon District", "Copper Valley", "Lakeshore Waves", "Midtown Foxes",
]
CRICKET_TEAMS = [
    "Harbour Strikers", "Coral Coast Kings", "Desert Falcons", "Monsoon Riders",
    "Highland Tigers", "Island Mariners",
]


@dataclass(frozen=True, slots=True)
class _Slot:
    """One generated fixture slot: competition key, kickoff offset and team pair."""

    comp: str
    kickoff: datetime
    home: str
    away: str


COMPS: dict[str, NCompetition] = {
    "showcase": NCompetition("demo-showcase", "Global Showcase (Demo)", "Demoland", season="2026", priority=1),
    "atlantic": NCompetition("demo-atlantic", "Atlantic Premier (Demo)", "Demoland", season="2026", priority=2),
    "northern": NCompetition("demo-northern", "Northern Cup (Demo)", "Demoland", season="2026", priority=3),
    "hoops": NCompetition("demo-hoops", "Continental Hoops League (Demo)", "Demoland", season="2026-27", priority=1),
    "t20": NCompetition("demo-t20", "Coastal T20 Cup (Demo)", "Demoland", season="2026", priority=1),
}


def _pairs(rng: random.Random, teams: list[str], n: int) -> list[tuple[str, str]]:
    """Draw n disjoint (home, away) pairs from a shuffled team list."""
    pool = teams[:]
    rng.shuffle(pool)
    return [(pool[2 * i], pool[2 * i + 1]) for i in range(min(n, len(pool) // 2))]


def _poisson(rng: random.Random, lam: float) -> int:
    """Knuth's Poisson sampler: count uniforms until their product drops below e^-lambda."""
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


class DemoProvider(SportsDataProvider):
    """Deterministic fictional fixtures with simulated live progress for one sport."""

    name = "demo"
    is_demo = True

    def __init__(self, sport: Sport, clock=utcnow) -> None:
        self.sport = sport
        self._clock = clock
        self.capabilities = frozenset(
            {"football": {"centre", "h2h", "table"}, "basketball": {"h2h", "table"}}.get(sport, set())
        )

    # ---------------------------------------------------------------- slots
    def _slots(self, day: date) -> list[_Slot]:
        """Fixture list for a UTC date. Round-the-clock slots keep something live at all hours."""
        rng = random.Random(f"{self.sport}|{day.isoformat()}")
        base = datetime.combine(day, time.min)
        slots: list[_Slot] = []
        if self.sport == "football":
            # 12 showcase games at every even hour (a match lasts ~110 min, so one is nearly always live).
            for i, (h, a) in enumerate(_pairs(rng, FOOTBALL_TEAMS, 12)):
                slots.append(_Slot("showcase", base + timedelta(hours=2 * i), h, a))
            for comp in ("atlantic", "northern"):
                times = [12.5, 15.0, 17.5, 20.0]
                for (h, a), t in zip(_pairs(rng, FOOTBALL_TEAMS, 4), times, strict=False):
                    slots.append(_Slot(comp, base + timedelta(hours=t), h, a))
        elif self.sport == "basketball":
            for i, (h, a) in enumerate(_pairs(rng, BASKETBALL_TEAMS, 5)):
                slots.append(_Slot("hoops", base + timedelta(hours=1 + 5 * i), h, a))
        else:
            for i, (h, a) in enumerate(_pairs(rng, CRICKET_TEAMS, 3)):
                slots.append(_Slot("t20", base + timedelta(hours=1 + 8 * i), h, a))
        return slots

    # ------------------------------------------------------------ simulation
    def _build(self, day: date, idx: int, slot: _Slot, now: datetime) -> NMatch:
        """Turn a slot into an NMatch whose state reflects `now`."""
        rng = random.Random(f"{self.sport}|{day.isoformat()}|{idx}")
        m = NMatch(
            sport=self.sport,
            provider="demo",
            provider_id=f"demo-{self.sport}-{day.isoformat()}-{idx}",
            competition=COMPS[slot.comp],
            home=NTeam(f"demo-{slot.home}", slot.home, short_name=slot.home[:3].upper()),
            away=NTeam(f"demo-{slot.away}", slot.away, short_name=slot.away[:3].upper()),
            kickoff_utc=slot.kickoff,
            state="pre",
            status_short="NS",
            venue=f"{slot.home} Ground",
            round="Demo round",
            is_demo=True,
        )
        if rng.random() < 0.04:  # occasional postponement, as in real life
            m.state, m.status_short, m.status_long = "off", "PST", "Postponed"
            return m
        elapsed = (now - slot.kickoff).total_seconds() / 60.0
        if elapsed < 0:
            return m
        {"football": self._football, "basketball": self._basketball, "cricket": self._cricket}[self.sport](
            m, rng, elapsed
        )
        return m

    @staticmethod
    def _football(m: NMatch, rng: random.Random, elapsed: float) -> None:
        """Wall clock: 1H 0-47 min, HT 47-62, 2H 62-110, then FT.

        Goals ~ Poisson(1.5) home / Poisson(1.15) away, each at a uniform minute 1-90;
        the score shown is the number of goals at or before the current match minute.
        """
        goals = {
            "home": sorted(rng.randint(1, 90) for _ in range(_poisson(rng, 1.5))),
            "away": sorted(rng.randint(1, 90) for _ in range(_poisson(rng, 1.15))),
        }
        if elapsed < 47:
            minute, short = min(45, int(elapsed) + 1), "1H"
            clock = f"45+{int(elapsed) - 44}'" if elapsed >= 45 else f"{minute}'"
        elif elapsed < 62:
            minute, short, clock = 45, "HT", "HT"
        elif elapsed < 110:
            raw = 46 + int(elapsed - 62)
            minute, short = min(90, raw), "2H"
            clock = f"90+{raw - 90}'" if raw > 90 else f"{raw}'"
        else:
            minute, short, clock = 90, "FT", "FT"
        m.state = "post" if short == "FT" else "live"
        m.status_short, m.minute, m.clock = short, minute, clock
        m.status_long = {"1H": "First Half", "HT": "Halftime", "2H": "Second Half", "FT": "Match Finished"}[short]
        m.home_score = sum(g <= minute for g in goals["home"])
        m.away_score = sum(g <= minute for g in goals["away"])
        m.details = {"goal_minutes": {k: [g for g in v if g <= minute] for k, v in goals.items()},
                     "score": {"halftime": {"home": sum(g <= 45 for g in goals["home"]) if minute >= 45 else None,
                                            "away": sum(g <= 45 for g in goals["away"]) if minute >= 45 else None}}}

    @staticmethod
    def _basketball(m: NMatch, rng: random.Random, elapsed: float) -> None:
        """Four 12-min quarters; each takes 25 real minutes, 3-min breaks, 15-min half-time.

        Quarter points ~ Normal(28, 5). Inside the running quarter the score is
        floor(quarter_points * fraction_played), so it only ever increases.
        """
        pts = {s: [max(12, round(rng.gauss(28, 5))) for _ in range(4)] for s in ("home", "away")}
        starts = [0, 28, 68, 96]  # real-minute start of Q1..Q4
        q, frac, short = 4, 1.0, "FT"
        for i, st in enumerate(starts):
            if elapsed < st:  # in a break before quarter i
                q, frac, short = i, 1.0, "HT" if i == 2 else "BT"
                break
            if elapsed < st + 25:
                q, frac, short = i + 1, (elapsed - st) / 25.0, f"Q{i + 1}"
                break
        if short == "FT" and sum(pts["home"]) == sum(pts["away"]):
            pts["home"][3] += 1  # no overtime in the demo; avoid a tie
        full = q - 1 if short.startswith("Q") else q

        def score(side: str) -> int:
            done = sum(pts[side][:full])
            return done + (math.floor(pts[side][full] * frac) if short.startswith("Q") else 0)

        m.home_score, m.away_score = score("home"), score("away")
        m.state = "post" if short == "FT" else "live"
        m.status_short = short
        if short.startswith("Q"):
            remaining = 12 * (1 - frac)
            m.clock = f"{short} {int(remaining)}:{int((remaining % 1) * 60):02d}"
        else:
            m.clock = {"HT": "HT", "BT": "Break", "FT": "FT"}[short]
        m.details = {"quarters": {s: pts[s][:full] + ([math.floor(pts[s][full] * frac)] if short.startswith("Q") else [])
                                  for s in ("home", "away")}}

    @staticmethod
    def _cricket(m: NMatch, rng: random.Random, elapsed: float) -> None:
        """T20: each innings takes 85 real minutes (20 overs), 15-min break between.

        Innings totals ~ Normal(165, 25), wickets ~ Binomial(10, 0.6). Runs accrue
        as total * f^1.15 (slower start, faster death overs) for overs fraction f.
        The chasing side stops when it passes the target.
        """
        first = max(90, round(rng.gauss(165, 25)))
        second = max(90, round(rng.gauss(160, 25)))
        wk = [sum(rng.random() < 0.6 for _ in range(10)) for _ in range(2)]
        chased = second > first
        if chased:  # winning chase ends early once target (first + 1) is reached
            second = first + rng.randint(1, 5)
            chase_frac = min(0.98, max(0.6, rng.uniform(0.75, 0.97)))
        else:
            chase_frac = 1.0

        def overs(f: float) -> str:
            balls = round(120 * f)
            return f"{balls // 6}.{balls % 6}" if balls % 6 else f"{balls // 6}"

        def text(total: int, wickets: int, f: float) -> str:
            r, w = math.floor(total * f**1.15), math.floor(wickets * f)
            return f"{r}/{w} ({overs(f)})" if w < 10 else f"{r} ({overs(f)})"

        if elapsed < 85:
            f1 = elapsed / 85
            m.home_score_text, m.away_score_text = text(first, wk[0], f1), None
            m.state, m.status_short, m.clock = "live", "INN1", f"{overs(f1)} ov"
            m.status_long = f"{m.home.name} batting"
        elif elapsed < 100:
            m.home_score_text = text(first, wk[0], 1.0)
            m.state, m.status_short, m.clock, m.status_long = "live", "BRK", "Innings break", "Innings break"
        elif elapsed < 100 + 85 * chase_frac:
            f2 = (elapsed - 100) / 85
            m.home_score_text = text(first, wk[0], 1.0)
            m.away_score_text = text(second, wk[1], f2)
            m.state, m.status_short, m.clock = "live", "INN2", f"{overs(f2)} ov"
            m.status_long = f"{m.away.name} need {first + 1 - math.floor(second * f2**1.15)} runs"
        else:
            m.home_score_text = text(first, wk[0], 1.0)
            m.away_score_text = text(second, wk[1], chase_frac)
            m.state, m.status_short = "post", "RES"
            m.status_long = (f"{m.away.name} won by {10 - math.floor(wk[1] * chase_frac)} wkts" if chased
                             else f"{m.home.name} won by {first - second} runs")
        m.details = {"format": "t20"}

    # -------------------------------------------------------------- provider
    async def fixtures_for_date(self, day: date) -> list[NMatch]:
        now = self._clock()
        return [self._build(day, i, s, now) for i, s in enumerate(self._slots(day))]

    async def live_matches(self) -> list[NMatch]:
        """Live games from today's and yesterday's slates (late games cross UTC midnight)."""
        today = self._clock().date()
        out: list[NMatch] = []
        for d in (today - timedelta(days=1), today):
            out.extend(m for m in await self.fixtures_for_date(d) if m.state == "live")
        return out

    async def matches_by_ids(self, provider_ids: list[str]) -> list[NMatch]:
        """Rebuild specific matches from their id: demo-<sport>-<YYYY-MM-DD>-<idx>."""
        now, out = self._clock(), []
        for pid in provider_ids:
            try:
                *_, y, mo, d, idx = pid.split("-")
                day = date(int(y), int(mo), int(d))
                slot = self._slots(day)[int(idx)]
            except (ValueError, IndexError):
                continue
            out.append(self._build(day, int(idx), slot, now))
        return out

    # ------------------------------------------------------------ match centre
    async def match_centre(self, m: Match) -> MatchCentre:
        return demo_centre.centre(m)

    async def head_to_head(self, m: Match, last: int = 10) -> list[H2HMatch]:
        return demo_centre.head_to_head(m, last)

    async def standings(self, m: Match) -> list[StandingGroup]:
        """Demo leagues draw from the sport's whole fictional team pool."""
        pool = FOOTBALL_TEAMS if self.sport == "football" else BASKETBALL_TEAMS
        return demo_centre.standings(m, pool)

    async def player_shares(self, m: Match, side: str) -> dict[str, dict[str, float]]:
        """Fictional but stable shares for every demo player name (including injured ones)."""
        return demo_centre.player_shares(m, side)
