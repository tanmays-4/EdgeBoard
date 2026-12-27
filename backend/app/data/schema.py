"""ORM tables for ingested sports data and the HTTP response cache.

Design notes
------------
* Every sport shares the same Competition / Team / Match tables; sport-specific
  detail lives in JSON columns so basketball and cricket need no new tables.
* Rows are keyed by (provider, provider_id) so the same real-world entity from
  two providers never collides, and re-ingestion is an idempotent upsert.
* Datetimes are stored as naive UTC (SQLite has no tz type); the API layer
  attaches tzinfo when serialising.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.time import utcnow


class Competition(Base):
    """A league, cup or series (e.g. a domestic league, a T20 series)."""

    __tablename__ = "competitions"
    __table_args__ = (UniqueConstraint("provider", "provider_id", name="uq_comp_provider"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    sport: Mapped[str] = mapped_column(String(16), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    provider_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(160))
    country: Mapped[str | None] = mapped_column(String(80))
    logo_url: Mapped[str | None] = mapped_column(String(300))
    flag_url: Mapped[str | None] = mapped_column(String(300))
    season: Mapped[str | None] = mapped_column(String(16))
    # Lower = shown first in the match list (top leagues before lower tiers).
    priority: Mapped[int] = mapped_column(Integer, default=500)


class Team(Base):
    """A club, franchise or national side."""

    __tablename__ = "teams"
    __table_args__ = (UniqueConstraint("provider", "provider_id", name="uq_team_provider"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    sport: Mapped[str] = mapped_column(String(16), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    provider_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(120), index=True)
    short_name: Mapped[str | None] = mapped_column(String(16))
    logo_url: Mapped[str | None] = mapped_column(String(300))
    country: Mapped[str | None] = mapped_column(String(80))


class Match(Base):
    """A single fixture/game in any sport, with its current live state."""

    __tablename__ = "matches"
    __table_args__ = (UniqueConstraint("provider", "provider_id", name="uq_match_provider"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    sport: Mapped[str] = mapped_column(String(16), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    provider_id: Mapped[str] = mapped_column(String(64))
    competition_id: Mapped[int] = mapped_column(ForeignKey("competitions.id"), index=True)
    home_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    away_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)

    kickoff_utc: Mapped[datetime] = mapped_column(DateTime, index=True)
    # Normalised lifecycle: pre | live | post | off (postponed/cancelled/abandoned).
    state: Mapped[str] = mapped_column(String(8), index=True, default="pre")
    status_short: Mapped[str] = mapped_column(String(12), default="NS")
    status_long: Mapped[str | None] = mapped_column(String(80))
    # Football minute / basketball quarter etc. `clock` is the display string ("67'", "Q3 4:12").
    minute: Mapped[int | None] = mapped_column(Integer)
    clock: Mapped[str | None] = mapped_column(String(24))

    home_score: Mapped[int | None] = mapped_column(Integer)
    away_score: Mapped[int | None] = mapped_column(Integer)
    # Display strings for sports whose score is not a single integer (cricket "245/6 (50)").
    home_score_text: Mapped[str | None] = mapped_column(String(40))
    away_score_text: Mapped[str | None] = mapped_column(String(40))
    # Half-time / quarter / innings breakdown and anything else sport-specific.
    details: Mapped[dict] = mapped_column(JSON, default=dict)

    venue: Mapped[str | None] = mapped_column(String(160))
    round: Mapped[str | None] = mapped_column(String(80))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    competition: Mapped[Competition] = relationship(lazy="joined")
    home_team: Mapped[Team] = relationship(foreign_keys=[home_team_id], lazy="joined")
    away_team: Mapped[Team] = relationship(foreign_keys=[away_team_id], lazy="joined")


class MatchLink(Base):
    """Every provider id a match is known by (its origin provider and any fallback).

    When a fallback provider reports a match the origin already created, the
    repository resolves it to the same row (same sport, kick-off within 90 min,
    matching team names) and records the link, so live updates from either
    provider land on one match instead of creating a duplicate.
    """

    __tablename__ = "match_links"

    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    provider_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)


class ApiCache(Base):
    """Raw JSON responses from external APIs, keyed by provider + request.

    Serves three purposes: avoids repeat calls inside the TTL, survives
    restarts, and provides stale-but-usable data when a provider is down.
    """

    __tablename__ = "api_cache"

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    cache_key: Mapped[str] = mapped_column(String(64), unique=True)  # sha256 of url+params
    url: Mapped[str] = mapped_column(String(400))
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    payload: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class ProviderHealth(Base):
    """Per-provider quota accounting and last error, surfaced on the admin page."""

    __tablename__ = "provider_health"

    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    # Start of the current quota period (UTC day or month) and calls made in it.
    period_start: Mapped[date | None] = mapped_column(Date)
    calls_in_period: Mapped[int] = mapped_column(Integer, default=0)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str | None] = mapped_column(String(400))


class SyncLog(Base):
    """When each (sport, date) fixture list was last pulled from its provider."""

    __tablename__ = "sync_log"
    __table_args__ = (UniqueConstraint("sport", "provider", "day", name="uq_sync_day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    sport: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(32))
    day: Mapped[date] = mapped_column(Date)
    synced_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    match_count: Mapped[int] = mapped_column(Integer, default=0)


# --------------------------------------------------------------------------- match centre
class EventRow(Base):
    """Timeline event (goal, card, substitution, VAR) for a match; replaced on each refresh."""

    __tablename__ = "match_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    minute: Mapped[int] = mapped_column(Integer)
    extra: Mapped[int | None] = mapped_column(Integer)
    side: Mapped[str] = mapped_column(String(4))
    kind: Mapped[str] = mapped_column(String(16))
    player: Mapped[str | None] = mapped_column(String(120))
    related: Mapped[str | None] = mapped_column(String(120))
    detail: Mapped[str | None] = mapped_column(String(80))


class LineupRow(Base):
    """One team's line-up for a match (players kept as JSON: XI with grid, bench)."""

    __tablename__ = "lineups"
    __table_args__ = (UniqueConstraint("match_id", "side", name="uq_lineup_side"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    side: Mapped[str] = mapped_column(String(4))
    formation: Mapped[str | None] = mapped_column(String(16))
    coach: Mapped[str | None] = mapped_column(String(120))
    start: Mapped[list] = mapped_column(JSON, default=list)
    subs: Mapped[list] = mapped_column(JSON, default=list)


class InjuryRow(Base):
    """A player out or doubtful for a match (feeds the news/injury adjustment in step 3-4)."""

    __tablename__ = "injuries"

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    side: Mapped[str] = mapped_column(String(4))
    player: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(10))
    reason: Mapped[str | None] = mapped_column(String(120))


class StatsRow(Base):
    """Team statistics for a match plus when the centre data was last synced."""

    __tablename__ = "match_stats"

    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), primary_key=True)
    stats: Mapped[list] = mapped_column(JSON, default=list)
    referee: Mapped[str | None] = mapped_column(String(120))
    synced_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# --------------------------------------------------------------------------- news
class NewsArticle(Base):
    """A news item from an RSS feed, deduplicated by canonical URL and title."""

    __tablename__ = "news_articles"

    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(String(800))
    url_hash: Mapped[str] = mapped_column(String(64), unique=True)
    title: Mapped[str] = mapped_column(String(400))
    title_key: Mapped[str] = mapped_column(String(400), index=True)
    summary: Mapped[str | None] = mapped_column(String(400))
    source: Mapped[str] = mapped_column(String(120))
    sport: Mapped[str] = mapped_column(String(16), index=True)
    published_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    tags: Mapped[list] = mapped_column(JSON, default=list)


class ArticleTeam(Base):
    """Which teams an article mentions (by name or alias)."""

    __tablename__ = "article_teams"

    article_id: Mapped[int] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"), primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True, index=True)


# --------------------------------------------------------------------------- modelling
class HistMatch(Base):
    """A finished historical match used for model fitting and backtesting.

    Source: football-data.co.uk season CSVs (results, shots, opening/closing odds),
    optionally enriched with Understat xG. Team names are football-data's spellings;
    `app.models.team_names` maps them to provider names.
    """

    __tablename__ = "hist_matches"
    __table_args__ = (UniqueConstraint("league", "date", "home", "away", name="uq_hist_match"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    league: Mapped[str] = mapped_column(String(8), index=True)   # football-data code, e.g. E0
    season: Mapped[str] = mapped_column(String(4), index=True)   # e.g. 2425
    date: Mapped[date] = mapped_column(Date, index=True)
    kickoff: Mapped[datetime | None] = mapped_column(DateTime)   # UK local time as given (approximate)
    home: Mapped[str] = mapped_column(String(60))
    away: Mapped[str] = mapped_column(String(60))
    hg: Mapped[int] = mapped_column(Integer)
    ag: Mapped[int] = mapped_column(Integer)
    hs: Mapped[int | None] = mapped_column(Integer)    # shots
    as_: Mapped[int | None] = mapped_column("as", Integer)
    hst: Mapped[int | None] = mapped_column(Integer)   # shots on target
    ast: Mapped[int | None] = mapped_column(Integer)
    home_xg: Mapped[float | None] = mapped_column()    # Understat xG when available
    away_xg: Mapped[float | None] = mapped_column()
    # {"open": {"pinnacle": [h, d, a], "avg": [...], "max": [...], "ou25_pinnacle": [over, under],
    #           "ah": {"line": -0.5, "pinnacle": [home, away]}}, "close": {...same keys...}}
    odds: Mapped[dict] = mapped_column(JSON, default=dict)


class ModelFit(Base):
    """A fitted model for one league: Elo ratings, Dixon-Coles parameters, bootstrap samples."""

    __tablename__ = "model_fits"

    id: Mapped[int] = mapped_column(primary_key=True)
    league: Mapped[str] = mapped_column(String(8), index=True)
    version: Mapped[str] = mapped_column(String(40))
    fitted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    trained_matches: Mapped[int] = mapped_column(Integer)
    params: Mapped[dict] = mapped_column(JSON)       # elo + dixon-coles point estimates
    bootstrap: Mapped[dict] = mapped_column(JSON)    # {"attack": [[...]...], "defence": ..., "home": [...], "rho": [...]}


class PredictionRow(Base):
    """Latest pre-match prediction per match (recomputed when inputs change)."""

    __tablename__ = "predictions"

    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), primary_key=True)
    model_version: Mapped[str] = mapped_column(String(40))
    fit_id: Mapped[int | None] = mapped_column(Integer)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    inputs_hash: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSON)


# --------------------------------------------------------------------------- odds & bets
class OddsSnapshot(Base):
    """One bookmaker price at one moment. Append-only: a row is written only when the
    price for (match, provider, bookmaker, market, selection, line) changes, so the
    series is the full line movement and the last row before kick-off is the closing price."""

    __tablename__ = "odds_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(32))          # the-odds-api, polymarket, demo
    bookmaker: Mapped[str] = mapped_column(String(48))         # pinnacle, bet365, polymarket, ...
    market: Mapped[str] = mapped_column(String(12))            # 1x2, totals, ah, btts
    selection: Mapped[str] = mapped_column(String(8))          # home/draw/away/over/under/yes/no
    line: Mapped[float | None] = mapped_column()               # totals point or handicap for this side
    price: Mapped[float] = mapped_column()                     # decimal odds (Polymarket: 1/probability)
    in_play: Mapped[bool] = mapped_column(Boolean, default=False)
    taken_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    meta: Mapped[dict | None] = mapped_column(JSON)            # e.g. Polymarket liquidity/volume


class BetCandidate(Base):
    """A scored market outcome for a match (recomputed when odds, lineups or injuries change,
    frozen at kick-off). Eligible only when the conservative edge EV_low is positive."""

    __tablename__ = "bet_candidates"

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    market: Mapped[str] = mapped_column(String(12))
    selection: Mapped[str] = mapped_column(String(8))
    line: Mapped[float | None] = mapped_column()
    label: Mapped[str] = mapped_column(String(80))
    p: Mapped[float] = mapped_column()                 # final probability (model blended with market)
    sigma: Mapped[float] = mapped_column()
    p_model: Mapped[float] = mapped_column()
    p_market: Mapped[float | None] = mapped_column()
    odds: Mapped[float] = mapped_column()              # best available price
    bookmaker: Mapped[str] = mapped_column(String(48))
    n_books: Mapped[int] = mapped_column(Integer)
    ev: Mapped[float] = mapped_column()
    ev_low: Mapped[float] = mapped_column()
    eligible: Mapped[bool] = mapped_column(Boolean, index=True)
    score: Mapped[float] = mapped_column(index=True)
    components: Mapped[dict] = mapped_column(JSON)     # edge / calibration / data / market parts
    kelly: Mapped[float] = mapped_column()             # quarter Kelly on p
    kelly_low: Mapped[float] = mapped_column()         # quarter Kelly on p - sigma (wallet rule, step 5)
    odds_at: Mapped[datetime | None] = mapped_column(DateTime)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# --------------------------------------------------------------------------- paper wallet (virtual P only)
class Wallet(Base):
    """A paper bankroll in virtual units (P). Never linked to real money or any betting account.

    A reset archives the wallet (archived_at) and opens a new one with the next epoch,
    so old history is kept, never deleted.
    """

    __tablename__ = "wallets"
    # At most one open (non-archived) wallet per user, even under concurrent first requests.
    __table_args__ = (Index("uq_wallet_open", "user_id", unique=True, sqlite_where=sql_text("archived_at IS NULL"),
                            postgresql_where=sql_text("archived_at IS NULL")),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # Anonymous per-browser id (X-EdgeBoard-User header), or "me" when none is sent.
    user_id: Mapped[str] = mapped_column(String(40), index=True, default="me")
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime)
    epoch: Mapped[int] = mapped_column(Integer, default=1)
    starting_balance: Mapped[float] = mapped_column(default=500.0)
    peak_bankroll: Mapped[float] = mapped_column(default=500.0)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    pause_reason: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime)


class LedgerEntry(Base):
    """Immutable money movement. The balance is always the sum of these, never stored or edited.
    SQLite triggers (app.core.db) reject UPDATE and DELETE on this table."""

    __tablename__ = "ledger_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id"), index=True)
    # deposit_initial | bet_placed | bet_won | bet_lost | bet_void | bet_half_won | bet_half_lost | bet_partial | reset
    kind: Mapped[str] = mapped_column(String(16))
    amount: Mapped[float] = mapped_column()          # signed change in available P
    bet_id: Mapped[int | None] = mapped_column(Integer, index=True)
    note: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class PaperBet(Base):
    """A paper bet: a single (one leg) or a parlay (several legs), placed by the agent."""

    __tablename__ = "paper_bets"

    id: Mapped[int] = mapped_column(primary_key=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id"), index=True)
    kind: Mapped[str] = mapped_column(String(8))                 # single | parlay
    tier: Mapped[str] = mapped_column(String(8))                 # single | safe | medium | risky
    status: Mapped[str] = mapped_column(String(10), index=True, default="pending")
    stake: Mapped[float] = mapped_column()
    odds: Mapped[float] = mapped_column()                        # product of leg odds for a parlay
    p: Mapped[float] = mapped_column()                           # model (blended) probability at placement
    p_low: Mapped[float] = mapped_column()                       # p - sigma (staking probability)
    ev: Mapped[float] = mapped_column()
    ev_low: Mapped[float] = mapped_column()
    score: Mapped[float | None] = mapped_column()
    sport: Mapped[str] = mapped_column(String(16), index=True)
    league: Mapped[str | None] = mapped_column(String(160))
    market: Mapped[str] = mapped_column(String(12))              # leg market, or "parlay"
    label: Mapped[str] = mapped_column(String(300))
    explanation: Mapped[str] = mapped_column(Text)
    placed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    payout: Mapped[float | None] = mapped_column()
    pl: Mapped[float | None] = mapped_column()
    clv: Mapped[float | None] = mapped_column()
    parlay_id: Mapped[int | None] = mapped_column(Integer)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class PaperBetLeg(Base):
    """One selection of a paper bet, settled from the match result at the odds taken."""

    __tablename__ = "paper_bet_legs"

    id: Mapped[int] = mapped_column(primary_key=True)
    bet_id: Mapped[int] = mapped_column(ForeignKey("paper_bets.id", ondelete="CASCADE"), index=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id"), index=True)
    market: Mapped[str] = mapped_column(String(12))
    selection: Mapped[str] = mapped_column(String(8))
    line: Mapped[float | None] = mapped_column()
    label: Mapped[str] = mapped_column(String(160))
    odds: Mapped[float] = mapped_column()
    bookmaker: Mapped[str] = mapped_column(String(48))
    odds_at: Mapped[datetime | None] = mapped_column(DateTime)
    p: Mapped[float] = mapped_column()
    sigma: Mapped[float] = mapped_column()
    score: Mapped[float | None] = mapped_column()
    kickoff: Mapped[datetime] = mapped_column(DateTime)
    # pending | won | lost | void | half_won | half_lost
    result: Mapped[str] = mapped_column(String(10), default="pending")
    closing_odds: Mapped[float | None] = mapped_column()
    closing_fair_p: Mapped[float | None] = mapped_column()
    clv: Mapped[float | None] = mapped_column()
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class Parlay(Base):
    """A parlay built by the engine (Friday 18:00 IST for the weekend). Legs are stored as JSON
    snapshots of the scored candidates at build time."""

    __tablename__ = "parlays"

    id: Mapped[int] = mapped_column(primary_key=True)
    tier: Mapped[str] = mapped_column(String(8), index=True)
    sport: Mapped[str] = mapped_column(String(16), default="football")
    built_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    window_start: Mapped[datetime] = mapped_column(DateTime)
    window_end: Mapped[datetime] = mapped_column(DateTime)
    legs: Mapped[list] = mapped_column(JSON)
    combined_p: Mapped[float] = mapped_column()
    combined_p_low: Mapped[float] = mapped_column()
    combined_odds: Mapped[float] = mapped_column()
    combined_ev: Mapped[float] = mapped_column()
    combined_ev_low: Mapped[float] = mapped_column()
    placed_bet_id: Mapped[int | None] = mapped_column(Integer)


class AgentRun(Base):
    """One run of the paper-betting agent: why it ran, what it placed and what it skipped."""

    __tablename__ = "agent_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    wallet_id: Mapped[int] = mapped_column(Integer, index=True)
    trigger: Mapped[str] = mapped_column(String(24))      # schedule | pre_kickoff_60 | pre_kickoff_15 | manual
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    placed: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)


class CalibrationSnapshot(Base):
    """Weekly snapshot of the paper track record's calibration and scoring rules (for trends)."""

    __tablename__ = "calibration_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    n: Mapped[int] = mapped_column(Integer)
    brier: Mapped[float | None] = mapped_column()
    log_loss: Mapped[float | None] = mapped_column()
    bins: Mapped[list] = mapped_column(JSON, default=list)


class BasketballGame(Base):
    """A finished basketball game for fitting the ratings model (NBA via API-Basketball /
    balldontlie, or the synthetic demo league)."""

    __tablename__ = "basketball_games"
    __table_args__ = (UniqueConstraint("league", "date", "home", "away", name="uq_bb_game"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    league: Mapped[str] = mapped_column(String(16), index=True)      # NBA, DEMO-BB
    season: Mapped[str] = mapped_column(String(9), index=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    home: Mapped[str] = mapped_column(String(80))
    away: Mapped[str] = mapped_column(String(80))
    home_pts: Mapped[int] = mapped_column(Integer)
    away_pts: Mapped[int] = mapped_column(Integer)
    odds: Mapped[dict] = mapped_column(JSON, default=dict)            # optional closing moneyline/spread/total


class PickLog(Base):
    """Every eligible pick, logged at kick-off with the odds and timestamp it had (the model's
    own record, independent of whether the agent staked it). Settled at a flat 1 unit.

    Columns mirror PaperBet where the track-record statistics need them (stake, status, pl,
    odds, clv, tier, kind, market, sport, league, settled_at)."""

    __tablename__ = "pick_log"
    __table_args__ = (UniqueConstraint("match_id", "market", "selection", "line", name="uq_pick"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id"), index=True)
    sport: Mapped[str] = mapped_column(String(16), index=True)
    league: Mapped[str | None] = mapped_column(String(160))
    market: Mapped[str] = mapped_column(String(12))
    selection: Mapped[str] = mapped_column(String(8))
    line: Mapped[float | None] = mapped_column()
    label: Mapped[str] = mapped_column(String(160))
    tier: Mapped[str] = mapped_column(String(10), default="eligible")   # safest | best | eligible
    kind: Mapped[str] = mapped_column(String(8), default="single")   # always one leg
    odds: Mapped[float] = mapped_column()
    bookmaker: Mapped[str] = mapped_column(String(48))
    odds_at: Mapped[datetime | None] = mapped_column(DateTime)
    p: Mapped[float] = mapped_column()
    sigma: Mapped[float] = mapped_column()
    ev: Mapped[float] = mapped_column()
    ev_low: Mapped[float] = mapped_column()
    score: Mapped[float] = mapped_column()
    stake: Mapped[float] = mapped_column(default=1.0)
    kickoff: Mapped[datetime] = mapped_column(DateTime)
    logged_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)   # leg result
    result: Mapped[str] = mapped_column(String(10), default="pending")
    pl: Mapped[float | None] = mapped_column()
    payout: Mapped[float | None] = mapped_column()
    closing_odds: Mapped[float | None] = mapped_column()
    closing_fair_p: Mapped[float | None] = mapped_column()
    clv: Mapped[float | None] = mapped_column()
    settled_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
