"""Normalised match-centre shapes shared by providers and the API.

These are pydantic models so providers can return them and FastAPI can
serialise them directly, with no second set of response classes.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

Side = Literal["home", "away"]
EventKind = Literal[
    "goal", "own_goal", "penalty", "missed_penalty", "yellow", "second_yellow", "red", "sub", "var", "other"
]


class MatchEvent(BaseModel):
    """One timeline entry. For substitutions `player` comes on and `related` goes off."""

    minute: int
    extra: int | None = None
    side: Side
    kind: EventKind
    player: str | None = None
    related: str | None = None  # assist for goals, player off for subs
    detail: str | None = None


class LineupPlayer(BaseModel):
    name: str
    number: int | None = None
    pos: str | None = None  # G / D / M / F
    # "row:col" from the provider: row 1 is the goalkeeper, columns run across the pitch.
    grid: str | None = None


class Lineup(BaseModel):
    side: Side
    formation: str | None = None
    coach: str | None = None
    start: list[LineupPlayer] = []
    subs: list[LineupPlayer] = []


class Injury(BaseModel):
    """A player listed as unavailable or doubtful for this fixture."""

    side: Side
    player: str
    status: Literal["out", "doubtful"] = "out"
    reason: str | None = None


class StatRow(BaseModel):
    key: str
    label: str
    home: float | None = None
    away: float | None = None
    fmt: Literal["num", "pct", "dec"] = "num"


class MatchCentre(BaseModel):
    """Everything behind the Overview, Lineups and Stats tabs."""

    events: list[MatchEvent] = []
    lineups: list[Lineup] = []
    stats: list[StatRow] = []
    injuries: list[Injury] = []
    referee: str | None = None
    available: bool = True  # False when the provider could not be reached and nothing was cached
    stale: bool = False


class H2HMatch(BaseModel):
    date: datetime
    competition: str | None = None
    home: str
    away: str
    home_score: int | None = None
    away_score: int | None = None
    # Which side of *this* fixture's home team played at home in that meeting.
    current_home_was_home: bool


class StandingRow(BaseModel):
    rank: int
    team_provider_id: str
    team: str
    logo_url: str | None = None
    played: int | None = None
    win: int | None = None
    draw: int | None = None
    lose: int | None = None
    goals_for: int | None = None
    goals_against: int | None = None
    points: int | None = None
    form: str | None = None
    description: str | None = None


class StandingGroup(BaseModel):
    name: str
    rows: list[StandingRow]


# Ordered statistics we show, keyed by API-Football's `type` strings.
FOOTBALL_STATS: list[tuple[str, str, str, str]] = [
    # (provider type, key, label, fmt)
    ("Ball Possession", "possession", "Possession", "pct"),
    ("expected_goals", "xg", "Expected goals (xG)", "dec"),
    ("Total Shots", "shots", "Total shots", "num"),
    ("Shots on Goal", "shots_on", "Shots on target", "num"),
    ("Shots insidebox", "shots_inside", "Shots inside box", "num"),
    ("Corner Kicks", "corners", "Corners", "num"),
    ("Total passes", "passes", "Passes", "num"),
    ("Passes %", "pass_acc", "Pass accuracy", "pct"),
    ("Fouls", "fouls", "Fouls", "num"),
    ("Offsides", "offsides", "Offsides", "num"),
    ("Goalkeeper Saves", "saves", "Saves", "num"),
    ("Yellow Cards", "yellow", "Yellow cards", "num"),
    ("Red Cards", "red", "Red cards", "num"),
]
