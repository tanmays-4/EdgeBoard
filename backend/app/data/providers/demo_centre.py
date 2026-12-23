"""Deterministic match-centre data for demo fixtures (fictional players and tables).

Same rule as the demo scores: every random draw for the *whole* match happens
up front from a seed, then we reveal only what has happened by the current
minute. So refreshing never reshuffles events, and the timeline only grows.
"""

from __future__ import annotations

import math
import random
from datetime import timedelta

from app.data.centre_types import (
    FOOTBALL_STATS,
    H2HMatch,
    Injury,
    Lineup,
    LineupPlayer,
    MatchCentre,
    MatchEvent,
    StandingGroup,
    StandingRow,
    StatRow,
)
from app.data.schema import Match

FIRST = ["Aldo", "Bram", "Cael", "Dario", "Emil", "Finn", "Gael", "Hugo", "Ivo", "Jonas", "Kai", "Luca",
         "Milo", "Nico", "Otto", "Pavel", "Quin", "Rafe", "Sami", "Teo", "Ulf", "Vito", "Wim", "Yann", "Zeno"]
LAST = ["Ardent", "Brask", "Corvin", "Dahlberg", "Esker", "Fenwick", "Garrow", "Holm", "Ilves", "Jarrow",
        "Kestel", "Lindqvist", "Marlowe", "Norrell", "Ostrander", "Pellow", "Quarry", "Rennick", "Stroud",
        "Tamsin", "Ulverston", "Varga", "Wexley", "Yarrow", "Zeller"]
FORMATIONS = ["4-3-3", "4-4-2", "4-2-3-1", "3-5-2", "4-1-4-1"]
COACHES = ["M. Calloway", "R. Strand", "J. Okafor-Lind", "P. Varela", "T. Brannigan", "S. Achterberg"]


def _poisson(rng: random.Random, lam: float) -> int:
    """Knuth's Poisson sampler (see demo.py)."""
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def squad(team: str) -> Lineup:
    """A fixed fictional squad per team name: formation, XI with grid positions, 7 subs."""
    rng = random.Random(f"squad|{team}")
    formation = rng.choice(FORMATIONS)
    numbers = rng.sample(range(2, 40), 25)
    names = set()

    def name() -> str:
        while True:
            n = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            if n not in names:
                names.add(n)
                return n

    start = [LineupPlayer(name=name(), number=1, pos="G", grid="1:1")]
    lines = [int(x) for x in formation.split("-")]
    for r, count in enumerate(lines):
        pos = "D" if r == 0 else "F" if r == len(lines) - 1 else "M"
        for c in range(count):
            start.append(LineupPlayer(name=name(), number=numbers.pop(), pos=pos, grid=f"{r + 2}:{c + 1}"))
    subs = [LineupPlayer(name=name(), number=numbers.pop(), pos=p) for p in ("G", "D", "D", "M", "M", "F", "F")]
    return Lineup(side="home", formation=formation, coach=rng.choice(COACHES), start=start, subs=subs)


def _current_minute(m: Match) -> int:
    """How much of the match has happened: 0 before kick-off, 90 after full time."""
    if m.state == "post":
        return 90
    if m.state == "live":
        return m.minute or 0
    return 0


def centre(m: Match) -> MatchCentre:
    """Events, lineups and stats for a demo football match, revealed up to the current minute."""
    lus = {"home": squad(m.home_team.name), "away": squad(m.away_team.name)}
    lus["home"].side, lus["away"].side = "home", "away"
    minute = _current_minute(m)
    goal_minutes = (m.details or {}).get("goal_minutes") or {"home": [], "away": []}

    events: list[MatchEvent] = []
    for side in ("home", "away"):
        # Separate seeds per section, so a new goal never changes earlier cards or subs.
        rng = random.Random(f"centre|{m.provider_id}|{side}")
        other = "away" if side == "home" else "home"
        xi = lus[side].start
        attackers = [p for p in xi if p.pos != "G"]
        weights = [{"F": 3.0, "M": 1.5, "D": 0.3}[p.pos or "M"] for p in attackers]
        # Goals: the minutes come from the score simulation; who scored is drawn here.
        for gi, gm in enumerate(sorted(goal_minutes.get(side, []))):
            grng = random.Random(f"goal|{m.provider_id}|{side}|{gi}")
            roll = grng.random()
            if roll < 0.04:
                defender = grng.choice([p for p in lus[other].start if p.pos == "D"])
                events.append(MatchEvent(minute=gm, side=side, kind="own_goal", player=defender.name))
                continue
            scorer = grng.choices(attackers, weights)[0]
            kind = "penalty" if roll < 0.12 else "goal"
            assist = None
            if kind == "goal" and grng.random() < 0.7:
                assist = grng.choice([p for p in attackers if p is not scorer]).name
            events.append(MatchEvent(minute=gm, side=side, kind=kind, player=scorer.name, related=assist))
        # Cards: yellows ~ Poisson(1.7), a red 4% of the time; drawn for 90 minutes, then filtered.
        # Distinct players per booking keeps the demo free of unpunished double yellows.
        for p in rng.sample(xi, min(len(xi), _poisson(rng, 1.7))):
            events.append(MatchEvent(minute=rng.randint(8, 90), side=side, kind="yellow", player=p.name))
        if rng.random() < 0.04:
            events.append(MatchEvent(minute=rng.randint(30, 89), side=side, kind="red", player=rng.choice(attackers).name))
        # Substitutions: 3-5 changes, the first at half-time or after the hour.
        outs = rng.sample([p for p in xi if p.pos != "G"], 5)
        ins = [p for p in lus[side].subs if p.pos != "G"]
        for i in range(rng.randint(3, 5)):
            events.append(MatchEvent(minute=46 if i == 0 and rng.random() < 0.3 else rng.randint(56, 88),
                                     side=side, kind="sub", player=ins[i].name, related=outs[i].name))
    events = sorted((e for e in events if e.minute <= minute), key=lambda e: (e.minute, e.side))

    stats = _stats(m, random.Random(f"stats|{m.provider_id}"), events, minute) if minute > 0 else []
    return MatchCentre(events=events, lineups=list(lus.values()), stats=stats, injuries=_injuries(m),
                       referee="A. Demo-Referee")


def _injuries(m: Match) -> list[Injury]:
    """0-2 absentees per side (fictional names outside the matchday squad)."""
    rng = random.Random(f"injuries|{m.provider_id}")
    reasons = ["Hamstring", "Knee injury", "Ankle sprain", "Suspended", "Illness", "Calf strain"]
    out = []
    for side in ("home", "away"):
        for _ in range(rng.randint(0, 2)):
            reason = rng.choice(reasons)
            out.append(Injury(side=side, player=f"{rng.choice(FIRST)} {rng.choice(LAST)}",
                              status="doubtful" if reason == "Illness" else "out", reason=reason))
    return out


def _stats(m: Match, rng: random.Random, events: list[MatchEvent], minute: int) -> list[StatRow]:
    """Team stats consistent with the score: full-match totals drawn once, scaled by minute/90.

    xG is built from the visible shots (≈0.09 per shot, more for shots on target), so it
    tracks chances rather than goals, as real xG does.
    """
    f = minute / 90
    poss = min(70.0, max(30.0, rng.gauss(52, 7)))
    rows: dict[str, tuple[float, float]] = {}
    goals = {"home": m.home_score or 0, "away": m.away_score or 0}
    out: dict[str, dict[str, float]] = {"home": {}, "away": {}}
    for side in ("home", "away"):
        shots_full = max(4, round(rng.gauss(12, 4)))
        on_full = max(1, round(shots_full * rng.uniform(0.28, 0.45)))
        on = max(goals[side], round(on_full * f))
        shots = max(on, round(shots_full * f))
        inside = max(0, min(shots, round(shots * rng.uniform(0.5, 0.75))))
        out[side] = {
            "shots": shots, "shots_on": on, "shots_inside": inside,
            "xg": round(0.05 * (shots - on) + 0.16 * on + rng.uniform(-0.1, 0.15) * f, 2),
            "corners": round(rng.uniform(2, 9) * f),
            "passes": round(rng.uniform(320, 560) * f * ((poss if side == "home" else 100 - poss) / 50)),
            "pass_acc": round(rng.uniform(74, 89)),
            "fouls": round(rng.uniform(7, 15) * f),
            "offsides": round(rng.uniform(0, 4) * f),
        }
        out[side]["xg"] = max(0.02 * shots, out[side]["xg"])
    for side, other in (("home", "away"), ("away", "home")):
        out[side]["saves"] = max(0, out[other]["shots_on"] - goals[other])
        out[side]["yellow"] = sum(e.side == side and e.kind in ("yellow", "second_yellow") for e in events)
        out[side]["red"] = sum(e.side == side and e.kind in ("red", "second_yellow") for e in events)
    rows["possession"] = (round(poss), 100 - round(poss))
    for k in ("xg", "shots", "shots_on", "shots_inside", "corners", "passes", "pass_acc",
              "fouls", "offsides", "saves", "yellow", "red"):
        rows[k] = (out["home"][k], out["away"][k])
    return [StatRow(key=key, label=label, home=rows[key][0], away=rows[key][1], fmt=fmt)  # type: ignore[arg-type]
            for _, key, label, fmt in FOOTBALL_STATS if key in rows]


def head_to_head(m: Match, last: int = 10) -> list[H2HMatch]:
    """Six fictional past meetings for a team pair, the same whichever side hosts today."""
    a, b = sorted([m.home_team.name, m.away_team.name])
    rng = random.Random(f"h2h|{m.sport}|{a}|{b}")
    out = []
    when = m.kickoff_utc
    for _ in range(6):
        when -= timedelta(days=rng.randint(90, 200))
        home, away = (a, b) if rng.random() < 0.5 else (b, a)
        if m.sport == "basketball":
            hs, as_ = round(rng.gauss(112, 10)), round(rng.gauss(108, 10))
            if hs == as_:
                hs += 1
        else:
            hs, as_ = _poisson(rng, 1.45), _poisson(rng, 1.1)
        out.append(H2HMatch(date=when, competition=m.competition.name, home=home, away=away,
                            home_score=hs, away_score=as_, current_home_was_home=home == m.home_team.name))
    return out[:last]


def standings(m: Match, teams: list[str]) -> list[StandingGroup]:
    """A fictional mid-season table for the competition, stable per competition + season.

    Each team gets a hidden strength s ~ N(0, 1). Football: win/draw/loss
    probabilities shift with s; points = 3W + D. Basketball: wins ~ Binomial(20, sigmoid(s)).
    """
    comp = m.competition
    rng = random.Random(f"table|{comp.provider_id}|{comp.season}")
    rows = []
    for t in teams:
        s = rng.gauss(0, 1)
        if m.sport == "basketball":
            played = 20
            p = 1 / (1 + math.exp(-s))
            w = sum(rng.random() < p for _ in range(played))
            pf = round(played * rng.gauss(110 + 4 * s, 2))
            pa = round(played * rng.gauss(110 - 4 * s, 2))
            rows.append(StandingRow(rank=0, team_provider_id=f"demo-{t}", team=t, played=played, win=w,
                                    lose=played - w, goals_for=pf, goals_against=pa,
                                    form="".join("W" if rng.random() < p else "L" for _ in range(5))))
        else:
            played = 15
            pw = 0.38 + 0.12 * s
            pd = 0.27
            res = ["W" if (r := rng.random()) < pw else "D" if r < pw + pd else "L" for _ in range(played)]
            w, d = res.count("W"), res.count("D")
            gf = max(0, round(w * 1.9 + d * 0.9 + (played - w - d) * 0.6 + rng.gauss(0, 2)))
            ga = max(0, round((played - w - d) * 2.0 + d * 0.9 + w * 0.5 + rng.gauss(0, 2)))
            rows.append(StandingRow(rank=0, team_provider_id=f"demo-{t}", team=t, played=played, win=w, draw=d,
                                    lose=played - w - d, goals_for=gf, goals_against=ga, points=3 * w + d,
                                    form="".join(res[-5:])))
    if m.sport == "basketball":
        rows.sort(key=lambda r: (-(r.win or 0), -((r.goals_for or 0) - (r.goals_against or 0))))
    else:
        rows.sort(key=lambda r: (-(r.points or 0), -((r.goals_for or 0) - (r.goals_against or 0)), -(r.goals_for or 0)))
    n = len(rows)
    for i, r in enumerate(rows, 1):
        r.rank = i
        if i <= 4:
            r.description = "Continental qualification"
        elif m.sport == "football" and i > n - 3:
            r.description = "Relegation"
    return [StandingGroup(name=comp.name, rows=rows)]


def player_shares(m: Match, side: str) -> dict[str, dict[str, float]]:
    """Deterministic goal-involvement / minutes shares for a demo team's squad and absentees.

    Forwards and absentees can be key players (up to ~25% of goal involvement); every
    regular has roughly a 1/14 share of minutes.
    """
    team = m.home_team.name if side == "home" else m.away_team.name
    lu = squad(team)
    names = [(p.name, p.pos) for p in lu.start + lu.subs]
    names += [(i.player, "F") for i in _injuries(m) if i.side == side]
    out = {}
    for name, pos in names:
        rng = random.Random(f"share|{team}|{name}")
        g = {"F": rng.uniform(0.08, 0.25), "M": rng.uniform(0.03, 0.12), "D": rng.uniform(0.0, 0.04),
             "G": 0.0}.get(pos or "M", 0.05)
        out[name] = {"goal_share": round(g, 4), "minutes_share": round(rng.uniform(0.04, 0.08), 4)}
    return out
