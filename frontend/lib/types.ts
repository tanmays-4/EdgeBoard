/** API shapes mirrored from backend/app/api/schemas.py. */

export type Sport = "football" | "basketball" | "cricket";
export type MatchState = "pre" | "live" | "post" | "off";

export interface Competition {
  id: number;
  name: string;
  country: string | null;
  logo_url: string | null;
  flag_url: string | null;
  priority: number;
}

export interface Team {
  id: number;
  name: string;
  short_name: string | null;
  logo_url: string | null;
}

export interface Match {
  id: number;
  sport: Sport;
  competition: Competition;
  home: Team;
  away: Team;
  kickoff: string; // ISO, UTC
  state: MatchState;
  status_short: string;
  status_long: string | null;
  minute: number | null;
  clock: string | null;
  home_score: number | null;
  away_score: number | null;
  home_score_text: string | null;
  away_score_text: string | null;
  venue: string | null;
  round: string | null;
  is_demo: boolean;
}

export type TabId = "overview" | "lineups" | "stats" | "h2h" | "table" | "news" | "prediction";

export interface MatchDetail extends Match {
  details: {
    score?: { halftime?: { home: number | null; away: number | null } };
    quarters?: { home: (number | null)[]; away: (number | null)[] };
    innings?: { r: number; w: number; o: number; inning: string }[];
    format?: string;
    [k: string]: unknown;
  };
  tabs: TabId[];
}

export type Side = "home" | "away";

export interface MatchEvent {
  minute: number;
  extra: number | null;
  side: Side;
  kind: "goal" | "own_goal" | "penalty" | "missed_penalty" | "yellow" | "second_yellow" | "red" | "sub" | "var" | "other";
  player: string | null;
  related: string | null;
  detail: string | null;
}

export interface LineupPlayer {
  name: string;
  number: number | null;
  pos: string | null;
  grid: string | null;
}

export interface Lineup {
  side: Side;
  formation: string | null;
  coach: string | null;
  start: LineupPlayer[];
  subs: LineupPlayer[];
}

export interface StatRow {
  key: string;
  label: string;
  home: number | null;
  away: number | null;
  fmt: "num" | "pct" | "dec";
}

export interface Injury {
  side: Side;
  player: string;
  status: "out" | "doubtful";
  reason: string | null;
}

export interface MatchCentre {
  events: MatchEvent[];
  lineups: Lineup[];
  stats: StatRow[];
  injuries: Injury[];
  referee: string | null;
  available: boolean;
  stale: boolean;
}

export interface H2HMatch {
  date: string;
  competition: string | null;
  home: string;
  away: string;
  home_score: number | null;
  away_score: number | null;
  current_home_was_home: boolean;
}

export interface H2H {
  available: boolean;
  summary: { played: number; home_wins: number; draws: number; away_wins: number; home_goals: number; away_goals: number } | null;
  matches: H2HMatch[];
}

export interface StandingRow {
  rank: number;
  team_provider_id: string;
  team: string;
  logo_url: string | null;
  played: number | null;
  win: number | null;
  draw: number | null;
  lose: number | null;
  goals_for: number | null;
  goals_against: number | null;
  points: number | null;
  form: string | null;
  description: string | null;
}

export interface Table {
  available: boolean;
  format: Sport;
  groups: { name: string; rows: StandingRow[] }[];
  home_provider_id: string;
  away_provider_id: string;
}

export type NewsTag = "injury" | "suspension" | "lineup" | "transfer" | "manager" | "other";

export interface Article {
  id: number;
  title: string;
  url: string;
  summary: string | null;
  source: string;
  published_at: string;
  tags: NewsTag[];
  sides: Side[];
}

export interface News {
  is_demo: boolean;
  articles: Article[];
}

export interface MatchList {
  sport: Sport;
  date: string;
  tz: string;
  provider: string;
  is_demo: boolean;
  live: Match[];
  groups: { competition: Competition; matches: Match[] }[];
  total: number;
}

export type LiveMessage =
  | { type: "snapshot" | "update"; matches: Match[] }
  | { type: "events"; match_id: number; events: MatchEvent[] }
  | { type: "ping" };

export interface AdminProvider {
  provider: string;
  status: "up" | "degraded" | "down" | "not configured" | "disabled";
  configured: boolean;
  key_env: string | null;
  breaker: { state: "closed" | "open" | "half_open"; consecutive_failures: number; trips: number; open_until: string | null };
  error_rate_1h: number | null;
  attempts_1h: number;
  rate_per_minute: number;
  quota: { period: "day" | "month"; limit: number; used: number; remaining: number; resets_at: string; reserve: number } | null;
  last_call_at: string | null;
  last_success_at: string | null;
  last_error_at: string | null;
  last_error: string | null;
}

export interface AdminJob {
  job: string;
  interval_seconds: number;
  next_run: string | null;
  runs: number;
  failures: number;
  last_start: string | null;
  last_duration_ms: number | null;
  last_result: string | null;
  last_error: string | null;
  budget: { provider: string; effective_interval: number | null; exhausted: boolean; permitted: number; throttled: number; last_permitted: string | null }[];
}

export interface AdminStatus {
  time: string;
  demo_mode: string;
  scheduler_running: boolean;
  websocket_clients: number;
  providers: AdminProvider[];
  chains: Record<string, { demo: boolean; serving: string; fixtures: string[]; live: string[]; centre: string[] }>;
  news: string[];
  jobs: AdminJob[];
}


export type Settle = { win: number; half_win: number; push: number; half_lose: number; lose: number };
export type Three = { home: number; draw: number; away: number };

export interface Prediction {
  league: string;
  model_version: string;
  fitted_at: string;
  trained_matches: number;
  xg_source: { understat_share: number; shot_proxy: [number, number] | null; xg_weight: number };
  teams: Record<"home" | "away", { model_name: string | null; known: boolean; elo: number; attack: number; defence: number }>;
  expected_goals: { home: number; away: number };
  "1x2": { blend: Three; dc_weight: number; weights?: Record<string, number>; calibrated?: boolean; dixon_coles: Three; elo: Three; lightgbm?: Three };
  market_weights?: Record<string, number>;
  absences?: Record<"home" | "away", { players: { player: string; goal_share: number; minutes_share: number }[]; attack_change: number; conceding_change: number }>;
  markets: {
    "1x2": Three;
    double_chance: Record<"1X" | "X2" | "12", number>;
    totals: Record<string, { over: number; under: number; push: number }>;
    btts: { yes: number; no: number };
    asian_handicap: Record<string, { home: Settle; away: Settle }>;
    correct_score: { home: number; away: number; p: number }[];
    grid: number[][];
  };
  sigma: Record<string, number>;
  bootstrap_samples: number;
  warnings: string[];
  backtest: {
    test_seasons: string[];
    n: number;
    blend: { rps: number; log_loss: number; brier: number; accuracy: number };
    market: { rps: number; log_loss: number } | null;
  } | null;
}

export interface LiveProb {
  minute: number;
  "1x2": Three;
  next_goal: { home: number; none: number; away: number };
  totals: Record<string, number>;
  score: { home: number; away: number };
  red_cards: { home: number; away: number };
}

export interface PredictionResponse {
  available: boolean;
  reason?: string;
  frozen_at_kickoff?: boolean;
  prediction?: Prediction;
  live?: LiveProb | null;
  odds?: OddsSummary;
}

export interface Candidate {
  id: number;
  match_id: number;
  market: "1x2" | "totals" | "ah" | "btts" | "ml" | "spread";
  selection: string;
  line: number | null;
  label: string;
  p: number;
  sigma: number;
  p_model: number;
  p_market: number | null;
  fair_odds: number | null;
  odds: number;
  bookmaker: string;
  n_books: number;
  ev: number;
  ev_low: number;
  eligible: boolean;
  score: number;
  components: { edge: number; calibration: number; data: number; market: number; reliability: number; market_weight: number };
  kelly: number;
  kelly_low: number;
  band90: [number, number];
  odds_at: string | null;
  match?: { id: number; home: string; away: string; competition: string; kickoff: string; state: string; is_demo: boolean };
}

export interface OddsSummary {
  match_id: number;
  books: string[];
  updated_at: string | null;
  outcomes: { market: string; selection: string; line: number | null; best: number; bookmaker: string; fair_p: number | null; source: string | null; n_books: number | null }[];
  polymarket: { probs: Record<string, number>; liquidity: number | null } | null;
  candidates: Candidate[];
}

export interface Picks {
  date: string;
  tz: string;
  sport: Sport;
  is_demo: boolean;
  safest: Candidate | null;
  best: Candidate | null;
  bets: Candidate[];
  counts: { eligible: number; matches: number };
}

export interface OddsHistory {
  market: string;
  line: number | null;
  series: Record<string, { t: string; best: number; median: number; books: number }[]>;
}

export interface WalletState {
  wallet_id: number;
  epoch: number;
  currency: "P";
  balance: number;
  available: number;
  pending_exposure: number;
  starting_balance: number;
  profit_loss: number;
  profit_loss_pct: number;
  roi: number | null;
  win_rate: number | null;
  bets_placed: number;
  pending_bets: number;
  settled_bets: number;
  peak_bankroll: number;
  drawdown: number;
  paused: boolean;
  pause_reason: string | null;
  archived: { wallet_id: number; epoch: number; archived_at: string }[];
  last_run: { at: string; trigger: string; placed: number; summary: { skipped?: Record<string, number> } } | null;
  rules: Record<string, unknown>;
}

export interface BetLeg {
  id: number;
  match_id: number;
  market: string;
  selection: string;
  line: number | null;
  label: string;
  odds: number;
  bookmaker: string;
  odds_at: string | null;
  p: number;
  sigma: number;
  score: number | null;
  kickoff: string;
  result: string;
  closing_odds: number | null;
  closing_fair_p: number | null;
  clv: number | null;
}

export interface Bet {
  id: number;
  kind: "single" | "parlay";
  tier: string;
  status: string;
  stake: number;
  odds: number;
  p: number;
  p_low: number;
  ev: number;
  ev_low: number;
  score: number | null;
  sport: string;
  league: string | null;
  market: string;
  label: string;
  placed_at: string;
  settled_at: string | null;
  payout: number | null;
  pl: number | null;
  clv: number | null;
  match: string | null;
  explanation?: string;
  legs?: BetLeg[];
}

export interface MoneyStats {
  n: number;
  staked?: number;
  pl?: number;
  roi?: number | null;
  hit_rate?: number | null;
  avg_odds?: number;
  avg_clv?: number | null;
  beat_close?: number | null;
}

export interface TrackRecord {
  settled: number;
  small_sample: boolean;
  honesty_note: string | null;
  money: MoneyStats;
  accuracy: {
    n: number;
    brier?: number;
    log_loss?: number;
    buckets: { bucket: string; n: number; predicted: number; hit_rate: number }[];
    calibration: { bin: [number, number]; n: number; predicted: number; observed: number }[];
  };
  by_tier: Record<string, MoneyStats>;
  by_sport: Record<string, MoneyStats>;
  by_league: Record<string, MoneyStats>;
  by_market: Record<string, MoneyStats>;
  weekly: { week: string; n: number; roi: number | null; avg_clv: number | null; brier: number | null; log_loss: number | null }[];
  clv_series: { t: string; clv: number; tier: string }[];
}

export interface ParlayLeg {
  match_id: number;
  home: string;
  away: string;
  competition: string;
  kickoff: string;
  label: string;
  odds: number;
  bookmaker: string;
  p: number;
  sigma: number;
  score: number;
}

export interface Parlay {
  id: number;
  tier: "safe" | "medium" | "risky";
  built_at: string;
  window_end: string;
  legs: ParlayLeg[];
  combined_p: number;
  combined_p_low: number;
  combined_odds: number;
  combined_ev: number;
  combined_ev_low: number;
  placed_bet_id: number | null;
  warning: string;
}