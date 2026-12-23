"""Provider-neutral data shapes and the interface every fixtures provider implements."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from app.data.centre_types import H2HMatch, MatchCentre, StandingGroup
    from app.data.http import CachedFetcher
    from app.data.schema import Match

Sport = Literal["football", "basketball", "cricket"]
State = Literal["pre", "live", "post", "off"]
SPORTS: tuple[Sport, ...] = ("football", "basketball", "cricket")


@dataclass(slots=True)
class NCompetition:
    """Normalised competition as returned by a provider."""

    provider_id: str
    name: str
    country: str | None = None
    logo_url: str | None = None
    flag_url: str | None = None
    season: str | None = None
    priority: int = 500


@dataclass(slots=True)
class NTeam:
    """Normalised team as returned by a provider."""

    provider_id: str
    name: str
    short_name: str | None = None
    logo_url: str | None = None
    country: str | None = None


@dataclass(slots=True)
class NMatch:
    """Normalised match; the repository upserts these into the `matches` table."""

    sport: Sport
    provider: str
    provider_id: str
    competition: NCompetition
    home: NTeam
    away: NTeam
    kickoff_utc: datetime  # naive UTC
    state: State
    status_short: str
    status_long: str | None = None
    minute: int | None = None
    clock: str | None = None
    home_score: int | None = None
    away_score: int | None = None
    home_score_text: str | None = None
    away_score_text: str | None = None
    details: dict[str, Any] = field(default_factory=dict)
    venue: str | None = None
    round: str | None = None
    is_demo: bool = False


class Provider(ABC):
    """Common base: a named data source for one sport, optionally backed by a CachedFetcher."""

    sport: Sport
    name: str
    is_demo: bool = False
    fetcher: CachedFetcher | None = None

    @property
    def available(self) -> bool:
        """Configured (has a key) and enabled. Demo providers are always available."""
        return self.fetcher.enabled if self.fetcher is not None else True

    @property
    def usable(self) -> bool:
        """Available and not refused by an open circuit breaker."""
        return self.fetcher.usable if self.fetcher is not None else True


class FixturesProvider(Provider):
    """Interface: the fixture list for a date."""

    @abstractmethod
    async def fixtures_for_date(self, day: date) -> list[NMatch]:
        """All matches on UTC calendar date `day`."""


class LiveScoresProvider(Provider):
    """Interface: in-play scores and states."""

    @abstractmethod
    async def live_matches(self) -> list[NMatch]:
        """Matches currently in play. Called every live-poll tick while any are live."""

    async def matches_by_ids(self, provider_ids: list[str]) -> list[NMatch]:
        """Refresh specific matches (e.g. ones that just dropped out of the live feed).

        Default: no targeted lookup available; adapters override when the API supports it.
        """
        return []


class MatchCentreProvider(Provider):
    """Interface: events/lineups/stats/injuries, head-to-head and standings.

    `capabilities` lists which of "centre", "h2h", "table" the adapter implements.
    """

    capabilities: frozenset[str] = frozenset()

    async def match_centre(self, m: Match) -> MatchCentre:
        """Events, lineups, statistics and injuries for one match (capability "centre")."""
        raise NotImplementedError

    async def head_to_head(self, m: Match, last: int = 10) -> list[H2HMatch]:
        """Previous meetings of the two teams, newest first (capability "h2h")."""
        raise NotImplementedError

    async def standings(self, m: Match) -> list[StandingGroup]:
        """League table(s) for the match's competition and season (capability "table")."""
        raise NotImplementedError

    async def player_shares(self, m: Match, side: str) -> dict[str, dict[str, float]]:
        """Per player: share of the team's goal involvement (goals + 0.5 * assists, a stand-in
        for xG share) and of its minutes this season. Used to size absence adjustments."""
        return {}


@dataclass(slots=True)
class OddsQuote:
    """One bookmaker's price for one selection at one moment (stored append-only from step 4)."""

    provider: str
    bookmaker: str
    market: str        # e.g. "1x2", "totals", "btts", "asian_handicap"
    selection: str     # e.g. "home", "draw", "over"
    price: float       # decimal odds
    line: float | None = None
    in_play: bool = False
    taken_at: datetime | None = None
    meta: dict[str, Any] | None = None   # e.g. prediction-market liquidity / volume


@dataclass(slots=True)
class EventOdds:
    """All quotes for one event from an odds source, before it is matched to a fixture."""

    home: str
    away: str
    commence_utc: datetime  # naive UTC
    quotes: list[OddsQuote]
    in_play: bool = False


class OddsProvider(Provider):
    """Interface: bookmaker or market prices. Data only: never places or routes bets.

    `board` returns every event the source prices for a sport (one call usually covers a
    whole competition); the odds service matches events to fixtures by kick-off and names.
    """

    cost_per_call: int = 1

    @abstractmethod
    async def board(self, sport: Sport, competition_ids: list[str], *, ttl_seconds: float) -> list[EventOdds]:
        """Current prices for events in these competitions (provider competition ids)."""


# Every fixtures adapter in this project also serves live scores and (optionally) match centre data.
class SportsDataProvider(FixturesProvider, LiveScoresProvider, MatchCentreProvider):
    """Convenience base for adapters implementing all three match-data interfaces."""
