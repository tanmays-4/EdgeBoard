# EdgeBoard

Live scores, a match centre, and a statistical prediction engine for football, basketball and cricket.

> **For educational and research purposes only. No real-money betting. Predictions are probabilities, not guarantees.**
> EdgeBoard is paper trading only. It never places real bets, never connects to a betting account, and never handles deposits.

## Status

All build steps are complete.

| Step | Scope | Status |
|---|---|---|
| 1 | Project skeleton, data ingestion, live scores UI | **Done** |
| 2 | Match pages (overview, lineups, stats, H2H, table) and news | **Done** |
| 2b | Data-layer hardening: providers.yaml fallback chain, circuit breaker, backoff, quota budget manager, admin/health page | **Done** |
| 3 | Elo, Dixon-Coles, walk-forward backtest, football in-play win probability | **Done** |
| 4 | Odds (The Odds API, Polymarket read-only), de-vig, LightGBM + ensemble + isotonic calibration, bet scoring, Picks page | **Done** |
| 5 | Parlays, paper wallet + ledger, autonomous paper-betting agent, settlement, Wallet & Track Record pages | **Done** |
| 6 | Basketball model (net rating + scoring/pace, margin ~ Normal) | **Done** |
| 7 | Cricket ball-by-ball Monte Carlo (Cricsheet) | **Done** |
| 8 | Leagues & teams pages | **Done** |

## Quick start (Docker)

```bash
cp .env.example .env        # optional: add API keys; without them you get demo data
docker compose up --build
```

Then open <http://localhost:3000>. The API runs at <http://localhost:8000> (interactive docs at `/docs`).

## Quick start (local)

Requires Python 3.11+ and Node 20+.

```bash
# backend
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload --port 8000
```

```bash
# frontend (second terminal)
cd frontend
npm install
npm run dev
```

## Configuration

Every setting comes from environment variables or `.env` (see [.env.example](.env.example)). Keys are never hard-coded, and `.env` is git-ignored.

| Variable | Purpose |
|---|---|
| `API_FOOTBALL_KEY` | [api-sports.io](https://www.api-football.com/) API-Football: fixtures, live scores, events, lineups, injuries, standings, stats, player shares |
| `API_BASKETBALL_KEY` | API-Basketball. Falls back to the football key (same account). |
| `BALLDONTLIE_API_KEY` | [balldontlie.io](https://www.balldontlie.io/) official NBA API (free key): basketball fallback |
| `CRICAPI_KEY` | [CricketData.org](https://cricketdata.org/) fixtures and live scores |
| `ODDS_API_KEY` | [The Odds API](https://the-odds-api.com/): pre-match and in-play prices from many bookmakers incl. Pinnacle |
| `DEMO_MODE` | `auto` (default): demo data only for sports with no configured provider. `on`: always demo. `off`: never. |
| `DATABASE_URL` | SQLite by default; set `postgresql+asyncpg://…` for Postgres (see [Database and migrations](#database-and-migrations)) |
| `ADMIN_TOKEN` | Optional. When set, the Status page (`/api/admin/status`) and "build parlays now" need this token (header `X-Admin-Token`; the Status page asks for it once per tab). Unset: open, fine for local use. |
| `WALLET_ACTIVE_DAYS` | The agent bets for wallets whose browser was seen in this many days (default 14) |

### Demo mode

With no keys, each sport is served by a deterministic **demo provider**: fictional teams and competitions labelled "(Demo)", with simulated match clocks. Fixtures run around the clock, so something is always live, and the real polling, change-detection and WebSocket pipeline runs exactly as it would against a real API. The UI shows a banner whenever demo data is on screen.

### Providers, fallback and quotas

[backend/config/providers.yaml](backend/config/providers.yaml) holds each provider's rate limit, quota (per day or per month), retry and circuit-breaker rules, the fallback order for each sport, and the cadence of every background job.

- **Fallback.** For each sport and role (fixtures, live, centre), providers are tried in order. A provider is skipped when it has no key, when its circuit breaker is open, or when the budget manager is holding a scheduled job back. Within a chain, only the last provider may answer from stale cache, so a failing first provider never hides fresh data from the next one. When a fallback provider reports a match the first provider already created, it updates that same row. Each provider's id is recorded in `match_links`, and matching uses kick-off within 90 minutes plus both team names.
- **Retries and circuit breaker.** Timeouts and 5xx responses are retried with exponential backoff (0.5 s, 1 s, … plus jitter); 4xx and 429 responses are not retried. After 5 consecutive failures a provider's breaker opens for 60 s, and the cooldown doubles on each repeat, up to 15 minutes. After the cooldown, one trial call decides whether the breaker closes again.
- **Budget manager.** API-Football's free tier allows 100 requests per day, which 30-second live polling would use up in under an hour. The budget manager stretches each scheduled job's interval so the quota lasts until it resets: `interval ≥ seconds_left × calls_per_run ÷ (calls_left × job_share)`. It also holds back 15% of each quota for on-demand page loads. The admin page shows when a job is being slowed down and by how much. On a paid plan, raise the `limit` in `providers.yaml` and polling speeds back up to the configured 30 s.
- **Secrets.** API keys are read from `.env`. They are redacted from every error message before it is logged or stored, and they never appear in any API response.

The **Status** page (`/admin`) shows each provider's state (up, degraded, down or not configured), breaker state, error rate over the last hour, quota use with the reserve marked, and last error. It also shows the fallback order and every job's cadence, budget throttling, last run, duration and result. The page is read-only and contains no secrets. It has no login, so don't expose it publicly without putting authentication in front.

## Prediction engine (football)

| Model | What it does |
|---|---|
| **Elo** | Ratings with home advantage, a margin-of-victory multiplier that is damped when the favourite wins, and an 80% carry-over toward the mean between seasons. An ordered logit maps the rating difference to home/draw/away. |
| **Dixon-Coles** | Attack and defence strengths per team, fitted by maximum likelihood with an analytic gradient. Recent matches count more (weight `exp(-xi * days_ago)`), and the low-score tau correction (rho) adjusts 0-0, 1-0, 0-1 and 1-1. The Poisson part fits a blend of xG and actual goals. It produces an 11×11 score matrix from which every market is derived: 1X2, double chance, draw-no-bet, totals, both teams to score, Asian handicaps (including quarter lines) and correct scores. |
| **Uncertainty** | 200 bootstrap refits give a standard deviation, sigma, for every market probability. Step 4 uses it for the conservative edge `EV_low`. |
| **Blend** | `p = w * Dixon-Coles + (1 - w) * Elo`, with `w` tuned in the backtest. |
| **In-play** | Pre-match goal rates are scaled to the scoring intensity left in the match, which rises late and includes stoppage time, and adjusted for red cards. This gives live 1X2, next goal and totals. |

**Data.** Results, shots and opening/closing odds come from [football-data.co.uk](https://www.football-data.co.uk/) season CSVs. xG comes from Understat when it is reachable; it currently serves only a maintenance page. When it isn't, the model uses a shot-based xG proxy fitted on past seasons (about 0.32 goals per shot on target), and falls back to goals as a last resort.

```bash
cd backend
python -m app.models.history --leagues E0 SP1 D1 I1 F1 --from 2016 --to 2026   # download history
python -m app.models.backtest --leagues E0 SP1 D1 I1 F1 --test-seasons 5        # walk-forward backtest
python -m app.models.backtest --leagues E0 --tune --promote                     # tune and gate a new config
```

The app fits every league with stored history on startup and again nightly (`refit_cron` in [config/models.toml](backend/config/models.toml)). The fictional demo league gets synthetic history, so predictions also work without keys.

### Leakage controls

- Dixon-Coles is refitted weekly using only matches played before each prediction's date.
- Elo is updated only after each prediction is made.
- Tuning uses two validation seasons before the test window.
- A test changes every later result and checks that earlier predictions don't move.
- In the app, a forecast made before kick-off is frozen at kick-off, so a finished match never shows a prediction that already knew its result. Lineup or injury updates before kick-off trigger a recompute.

### Promotion gate

`--promote` runs the tuned candidate and the active configuration on the same test window. The candidate replaces the active configuration only if its RPS is lower and its log loss is no worse. Every attempt is recorded in [config/model_registry.json](backend/config/model_registry.json). The first tuning run was rejected: it chose a home advantage of 40 from the 2019/20 and 2020/21 seasons, which were played without crowds, and that scored worse on the later seasons.

### Backtest results

These are walk-forward results on five test seasons (2021/22 to 2025/26) using default parameters. RPS is the ranked probability score: lower is better.

| League | Test matches | Blend RPS | Dixon-Coles | Elo | Closing market | Calibration error |
|---|---:|---:|---:|---:|---:|---:|
| Premier League | 1,900 | 0.1996 | 0.2008 | 0.2002 | 0.1936 | 0.010 |
| La Liga | 1,900 | 0.1966 | 0.1977 | 0.1972 | 0.1921 | 0.016 |
| Bundesliga | 1,530 | 0.2023 | 0.2031 | 0.2031 | 0.1966 | 0.016 |
| Serie A | 1,900 | 0.1954 | 0.1968 | 0.1965 | 0.1909 | 0.014 |
| Ligue 1 | 1,678 | 0.2064 | 0.2080 | 0.2066 | 0.2016 | 0.008 |

The blend beats each of its components in every league, and its probabilities are well calibrated. The de-vigged closing Pinnacle prices are still better by about 0.005 RPS. That gap is expected: the closing line is one of the sharpest public forecasts there is. It is also why step 4 only flags a bet when the edge survives the uncertainty (`EV_low > 0`), not merely when the model differs from the market.

### Full forecasting pipeline (step 4)

On top of Elo and Dixon-Coles, the 1X2 forecast now runs through a full pipeline. Everything is fitted nightly on out-of-sample (walk-forward) forecasts from the last two complete seasons plus the current one:

1. **LightGBM** on pre-match features only: Elo ratings and difference, rolling xG and goals for and against over each team's last 6 matches, home/away venue form, rest days, and opening-to-closing odds movement. Every feature is computed from earlier matches only. Historical injuries don't exist in the data, so injuries enter through the next item instead.
2. **Absence adjustment.** A confirmed absence (injury list status "out") lowers that team's Dixon-Coles attack by `ln(1 − 0.6 × goal-involvement share)` and raises its goals conceded by `ln(1 + 0.25 × minutes share)`. Shares come from API-Football season player stats; demo players get stable fictional shares.
3. **Ensemble.** Weights for Elo, Dixon-Coles and LightGBM are chosen on a 0.1 grid over all combinations summing to 1, minimising RPS.
4. **Isotonic calibration, guarded.** A leave-one-season-out check inside the fitting window decides whether to use it at all. It is applied only if it improves out-of-sample loss, because isotonic maps overfit small samples. On the demo league it didn't help, so it isn't used there.
5. **Market blend.** `p = w × p_model + (1 − w) × p_market`, where `p_market` is the Shin-de-vigged price and `w` is tuned per market family.

Goals markets (O/U 2.5, BTTS) get the same calibration and market-blend treatment where historical prices exist.

```bash
python -m app.models.backtest --leagues E0 SP1 D1 I1 F1 --test-seasons 5 --bets   # adds the betting replay
```

`--bets` replays the bet rule on the test seasons: a bet is placed when EV_low > 0 at the best closing price. It reports ROI (flat and quarter-Kelly), hit rate, P/L and Brier score, plus closing-line value against Pinnacle's de-vigged close, broken down by market, score tier and season. The real-league step-4 numbers still need to be run: football-data.co.uk was blocked on the network where this step was built. The pipeline was verified on the demo league, where the market-blended forecast had an RPS of 0.2156 against 0.2159 for the closing market.

## Odds, value and bet scoring

- **Sources.** The Odds API covers many bookmakers including Pinnacle; every bookmaker's price is stored separately. Polymarket's public Gamma API is used read-only as an extra probability signal (thin markets are skipped). Demo books price the fictional fixtures. Odds are only ever read: EdgeBoard never places or routes a bet.
- **Storage.** `odds_snapshots` is append-only, and a row is written only when a price changes. The table therefore holds the full line movement, and the last row before kick-off is the closing price.
- **Polling cadence.** Each match is polled every 30 minutes when kick-off is more than 24 hours away, every 10 minutes inside 24 hours, every 2 minutes in the final hour, and every 60 seconds once in play. All polling is subject to the quota budget manager ([config/odds.toml](backend/config/odds.toml)).
- **De-vig.** Multiplicative, power and Shin methods are implemented. A sharp book's Shin-de-vigged price is the market probability when it quotes the market; otherwise the cross-book median is used.
- **Scoring.** For every priced outcome at the best available odds `o`:
  `EV = p·o − 1`, `EV_low = (p − σ)·o − 1`, hard gate `EV_low > 0`, and
  `Score = 45·min(EV_low/0.10, 1) + 25·calibration_reliability(p) + 15·data_quality + 15·market_quality`.
  Asian handicaps use the full five-way settlement (win, half win, push, half loss, loss). Their Kelly stake maximises expected log growth across those outcomes numerically.
- **Picks page.** Shows the Safest Bet (highest p), the Best Bet (highest score), and every eligible bet in a sortable, filterable table.
- **Model hooks.** New odds, lineups or injuries trigger a recompute of the match's prediction and scores, and the scores freeze at kick-off. `/ws/odds/{id}` pushes the refreshed board to an open match page, and the Prediction tab shows model vs market vs final probability, fair odds, EV, EV_low, score and line movement.

## Paper wallet, agent and parlays

All money here is virtual paper units (P). Nothing connects to real money, a bank or a betting account, and there are no deposit endpoints.

- **Wallet.** Starts at P500.
  - **One wallet per browser.** The browser creates a random id once (kept in localStorage) and sends it as `X-EdgeBoard-User`; each id gets its own P500 wallet, bet history and agent runs. It is not a login: clearing site data starts a new wallet, and anyone holding the id sees that paper wallet. Requests without an id (curl, scripts) share the default wallet.
  - **Ledger.** Every movement is an append-only `ledger_entries` row; database triggers (SQLite and Postgres) reject UPDATE and DELETE.
  - **Balances.** The balance is always computed from the ledger: available = sum of entries, exposure = pending stakes, balance = available + exposure.
  - **Reset.** "Reset wallet" asks for confirmation, then archives the old wallet (kept with its history) and opens a new one.
- **Agent.** Runs for every wallet seen recently, every 2 hours, plus 60 and 15 minutes before kick-off of matches with an eligible bet, or on demand with "Run agent now".
  - **What it bets.** It re-scores matches against current odds first. Singles are eligible bets with a score of at least 55. Parlays are the current Safe, Medium and Risky builds.
  - **Staking.** Singles use quarter Kelly on `p − σ`, capped at 5% of bankroll. Parlays use fixed stakes of 2%, 1% and 0.5%.
  - **Guards.** Total pending stakes never exceed 25% of bankroll. One bet per market per match, so it never backs both sides. No bets after kick-off. Stakes below P1 are skipped.
  - **Stop-loss.** If the bankroll falls 40% below its peak, the agent pauses and shows a banner; it resumes only by hand.
  - **Record and explanation.** Each bet stores the exact odds, bookmaker and timestamp, and a templated plain-English explanation of the actual numbers: model vs market probability, EV, score parts, stake reasoning, absences and the news it saw. The template explains decisions and never makes them.
- **Settlement.** Runs every 10 minutes at the odds taken: win, loss, push, and half-win/half-loss on split handicaps and quarter totals. Football 1X2 settles on the 90-minute score when the provider reports it. A postponed match voids its legs, and a parlay is recalculated without a void leg. Closing odds and CLV (`odds × p_close_fair − 1`) are recorded per leg.
- **Parlays.** Built Friday at 18:00 IST for the weekend, with one leg per match and thresholds in [config/wallet.toml](backend/config/wallet.toml). The engine picks the most likely combination that keeps a positive combined conservative edge; maximising EV instead stacks absurd longshots. Each parlay shows combined p, odds and EV, plus a variance warning.
- **Wallet page.** Balance cards, a bankroll chart with win/loss markers, the running peak and drawdown shading, a filterable bet history with a details panel (explanation and every leg's result and CLV), and the accuracy panel.
- **Pick log.** The agent stakes only some eligible picks (score ≥ 55, exposure caps), so the wallet alone cannot say how the model's picks do. At kick-off every eligible pick is copied to `pick_log` with its odds, bookmaker and odds timestamp, and the day's Best Bet (highest score) and Safest Bet (highest p) are flagged. Logged picks settle with the same rules at a flat 1 unit, with closing odds and CLV.
- **Track Record page.** ROI, hit rate, Brier score, log loss, calibration, hit rate by probability bucket, weekly Brier, log-loss and CLV trends, and breakdowns by tier, sport, league and market, for all wallets, this browser's wallet, or every logged pick. Under 500 settled bets it shows the line "Small sample: results are mostly variance so far."

## Basketball model (step 6)

- **Ratings.** Team offence and defence ratings plus home advantage come from time-weighted ridge regression on points. That gives `net rating = o + d` and scoring/pace `= o − d`.
- **Markets.** `margin ~ Normal(μ, σ ≈ 12.5)` and `total ~ Normal(μ_t, σ_t)`, discretised to integer scores so whole-number spreads and totals push correctly. Bookmaker lines are priced at any line the book offers; σ comes from 100 bootstrap refits.
- **In-play.** The remaining expected margin and variance scale with the fraction of regulation time left.
- **History.** NBA games come from API-Basketball or balldontlie (`python -m app.models.basketball_service --ingest --seasons 2024 2025`); demo games come from a synthetic league.
- **Validation.** On the demo league the fit recovers the true home advantage (2.4 vs 2.5), league scoring (111.6 vs 111) and σ (12.8 vs 12.5). Net ratings correlate 0.97 with the true strengths. In a walk-forward test, moneyline log loss was 0.630 against the demo market's 0.619.

## Cricket model (step 7)

- **Simulation.** A vectorised ball-by-ball Monte Carlo of 10,000 matches (about 0.3 s).
- **Ball outcomes.** Each legal ball ends in 0, 1, 2, 3, 4, 6 or a wicket. Probabilities depend on innings, phase (powerplay, middle, death) and wickets down, plus an extras rate.
- **Adjustments.** Outcomes are tilted for batting and bowling strength, venue, and chase pressure (required rate vs par). A chase that falls behind the rate takes more risk (more boundaries and more wickets); one that is ahead plays normally. An earlier "play safe when ahead" term made simulated chases track the target so closely that 4.4% of matches tied, against 1.3% in the IPL (16 of 1,234 Cricsheet results). The calibrated pressure gives about 1.4%. The batting order follows the toss when the provider reports it; otherwise both orders are simulated.
- **Outputs.** P(win), win probability conditional on batting order, first-innings total distributions (mean, 10th to 90th percentile, histogram), and live re-simulation from the current state.
- **Data.** Tables are fitted from Cricsheet ball-by-ball data: `python -m app.models.cricsheet --file ipl_json.zip`. That ingest read 1,243 IPL matches, 19 teams and 41 venues. Toss winners chose to field 66.5% of the time and won 51.6% of matches. Demo matches use built-in T20 priors.
- **Honest evaluation.** Out of sample (fitted before 2024, tested on 213 IPL matches from 2024 on), lightly shrunk team ratings did slightly worse than a coin flip (log loss 0.702). The default heavy shrinkage matches the coin flip (0.693) with 54% accuracy: team strength carries little signal in T20 franchise cricket. The EV_low gate therefore rarely lets a cricket bet through, which is the right outcome. Run `python -m app.models.cricsheet --file ipl_json.zip --evaluate 2024-01-01` to reproduce.

## Leagues & teams

- `/leagues` lists every competition with stored matches, per sport.
- `/leagues/{id}` shows the table (from the competition's provider), upcoming fixtures and recent results.
- `/teams/{id}` shows the form strip, W/D/L record, model ratings (Elo/Dixon-Coles, net rating, or batting/bowling multipliers), upcoming fixtures and recent results.
- Match headers link to both.

## Architecture

```
backend/
  app/
    core/        settings (pydantic-settings), async DB engine, time helpers
    data/
      http.py        CachedFetcher: cache, circuit breaker, retries/backoff, rate limit, day/month quota, redaction
      budget.py      request-budget manager (stretches job intervals to fit quotas)
      registry.py    builds adapters from providers.yaml + .env; runs fallback chains
      providers/     interfaces (Fixtures, LiveScores, MatchCentre, Odds) + adapters: api_football,
                     api_basketball, balldontlie, cricapi, demo (+ demo_centre)
      repository.py  idempotent upserts, change detection, queries
      service.py     sync_day / poll_live (shared by jobs and API)
      centre.py      events / lineups / injuries / stats: fetch when stale, store, serve from DB
      schema.py      ORM tables (competitions, teams, matches, match_events, lineups, injuries,
                     match_stats, news_articles, article_teams, api_cache, provider_health, sync_log)
    news/        NewsProvider interface + RSS adapter, team matching, tagging, dedup, ingestion
    odds/        The Odds API, Polymarket (read-only) and demo adapters; snapshots, board views, cadence
    scoring/     odds conversion, de-vig (multiplicative / power / Shin), EV, Kelly, bet score, candidates, picks
    wallet/      paper ledger, agent, settlement, parlay engine, track-record statistics
    api/         REST routes, WebSockets (/ws/live, /ws/odds/{id}, /ws/picks), response schemas
    jobs/        APScheduler jobs (live scores + live events 30 s, fixtures 6 h, news 15 min + pre-kick-off),
                 job tracker for the admin page
  config/
    providers.yaml limits, quotas, retries/breaker, fallback order, job cadence
    models.toml  league mapping, model defaults, tuning grids, refit schedule
    team_names.toml  football-data.co.uk names -> provider names
    model_registry.json  active model config, promotion history, latest backtests
    news.toml    feeds, team aliases, tag keywords (tunable without code changes)
    odds.toml    sport keys, regions, markets, sharp books, polling cadence
    wallet.toml  starting balance, agent rules, parlay tiers and schedule
    models/      Elo, Dixon-Coles (+ bootstrap), LightGBM features, ensemble + calibration, markets, in-play,
                 metrics, history ingest, walk-forward backtest, registry/gate, basketball, cricket, Cricsheet
  tests/
frontend/        Next.js App Router + TypeScript + Tailwind
```

**Data flow.** Every external call goes through `CachedFetcher`:

1. A fresh cache hit returns with no network call.
2. Otherwise the fetcher checks the daily quota and the per-minute sliding window.
3. It calls the API, validates the payload (api-sports reports errors inside HTTP 200 responses), and caches it.
4. On any failure (missing key, quota, timeout, HTTP or API error), it serves the last cached response and records the error in `provider_health` (visible at `/api/health`).

**Live loop.** Every 30 s (subject to the budget manager), each sport checks for *live candidates*: matches marked live, or scheduled ones whose kick-off time has passed.

- If there are none, no API call is made.
- Otherwise it fetches the live feed and upserts it. Matches that drop out of the feed are refetched by id to record the final whistle.
- Rows whose score, clock or state changed are broadcast over `/ws/live`.

The frontend merges these updates into the list in place and briefly highlights rows whose score changed. If the socket is down, it falls back to 30-second polling.

**Time zones.** The date strip uses the viewer's local calendar day. The API maps it to a UTC interval, which can span two UTC dates, and syncs each of those dates when stale.

### API

| Endpoint | Description |
|---|---|
| `GET /api/matches?sport=&date=&tz=` | Matches for a local day, with live matches pinned and the rest grouped by competition |
| `GET /api/matches/live?sport=` | Everything in play (polling fallback) |
| `GET /api/matches/{id}` | One match with sport-specific detail and the tabs it supports |
| `GET /api/matches/{id}/centre` | Events, lineups (with formation grid), team stats incl. xG, injuries |
| `GET /api/matches/{id}/h2h` | Previous meetings plus a W/D/L summary oriented to today's teams |
| `GET /api/matches/{id}/table` | Competition standings (both teams' ids for highlighting) |
| `GET /api/matches/{id}/news` | Related articles: newest first, deduplicated, tagged |
| `GET /api/health` | Provider serving each sport and the demo flag |
| `GET /api/matches/{id}/prediction` | Pre-match probabilities for every market with sigma, plus live win probability when in play |
| `GET /api/models` | Active model config, promotions, latest backtests and fits |
| `GET /api/admin/status` | Providers (breaker, error rate, quota), fallback chains, job runs and budget throttling |
| `GET /api/picks?sport=&date=&tz=` | Safest Bet, Best Bet and every eligible bet for a day |
| `GET /api/matches/{id}/odds` | Best price and fair probability per outcome, Polymarket signal, scored candidates |
| `GET /api/matches/{id}/odds/history?market=&line=` | Line movement from the snapshots |
| `GET /api/wallet` · `/wallet/history` · `/wallet/bets` · `/wallet/bets/{id}` | Paper wallet state, bankroll series, bet history, bet detail |
| `POST /api/wallet/agent/run` · `/wallet/resume` · `/wallet/reset` (`{"confirm": true}`) | Run the agent, resume after a stop-loss, archive and reset |
| `GET /api/parlays` · `POST /api/parlays/build` | Weekend parlays (building needs `X-Admin-Token` when `ADMIN_TOKEN` is set) |
| `GET /api/track-record?scope=all\|current\|picks&sport=&tier=` | ROI, hit rate, Brier, calibration, CLV, breakdowns (`picks`: every logged pick at 1 unit) |
| `GET /api/competitions?sport=` · `/competitions/{id}` · `/teams/{id}` | Leagues & teams |
| `WS /ws/live` | `snapshot` on connect, `update` batches of changed matches, `events` when a live timeline changes |
| `WS /ws/odds/{id}` | The match's board and candidates whenever its prices or scores change |
| `WS /ws/picks` | Agent runs, settlements, parlays built (pages refresh) |

### Match centre

The match page has these tabs: Overview (scorers, timeline, match info, unavailable players), Lineups (formation pitch view, bench), Stats (possession, xG, shots and more), Head-to-head, Table, News and Prediction. Each sport only shows the tabs its provider can fill. For football, one API-Football `/fixtures?id=` call returns events, lineups and statistics together. The result is stored in the `match_events`, `lineups`, `injuries` and `match_stats` tables, then re-read from there until it goes stale. Data goes stale after 30 s while live, 10 min near kick-off and 7 days once the match is finished. If the provider fails, the stored data is served with a "last saved data" note.

### News

Articles come from public RSS feeds (BBC Sport, ESPN, ESPNcricinfo) and from Google News search RSS for each team. Each article is:

- **Matched** to teams by whole-word name or alias, using the aliases in [config/news.toml](backend/config/news.toml) (e.g. "Man Utd", "Spurs").
- **Tagged** by keyword rules as injury, suspension, lineup, transfer, manager or other.
- **Deduplicated**, first by canonical URL, then by near-identical headline (word-overlap ≥ 0.6, newest kept).

Each article stores its source, timestamp and a short summary; the full piece opens on the publisher's site. Feeds refresh every 15 minutes, with one extra team-news pass 90 minutes before each kick-off. Demo teams are fictional, so they have no news. Tagging is rule-based, so expect some false positives; the keyword lists are in the config file.

## Database and migrations

SQLite needs no setup: missing tables are created at start-up. Schema changes to existing tables go through Alembic (from `backend/`):

```bash
alembic upgrade head
```

The baseline migration (`migrations/versions/0001_baseline.py`) creates every table plus the append-only ledger triggers. On a database the app already created, run `alembic stamp head` once first. The URL comes from `DATABASE_URL`; it is never written to `alembic.ini`.

For Postgres, set `DATABASE_URL=postgresql+asyncpg://user:pass@host/edgeboard` and run `alembic upgrade head`. The ledger is protected by a plpgsql trigger that refuses UPDATE, DELETE and TRUNCATE on `ledger_entries`. The Postgres SQL is checked offline (`alembic upgrade head --sql`) but has not been run against a live Postgres server in this build.

## Tests

```bash
cd backend && pytest
cd frontend && npm run lint && npm test
```

The frontend has ESLint (Next core-web-vitals + TypeScript, zero warnings) and Vitest unit tests for the date, formatting and browser-id helpers.

Step 1 covers:

- the rate limiter (fake clock)
- cache hits, stale fallback, quota enforcement, API-error payloads, and keeping credentials out of cache keys
- provider payload parsing for all three APIs
- demo determinism and monotonic scores
- upsert change detection
- the live loop following a match to full time
- the REST and WebSocket endpoints

Step 2 adds:

- parsers for API-Football events, lineups, stats, injuries, standings and H2H
- H2H orientation
- match-centre persistence, including the stale fallback
- demo timeline consistency (events only accumulate, goals match the score)
- news matching, tagging, URL canonicalisation, dedup, feed parsing and ingestion
- secret redaction: API keys never reach logs, `provider_health` or `/api/health`

Step 2b adds:

- the circuit breaker (open, single half-open trial, doubling cooldown)
- retry and backoff timing, and no retries on 4xx
- day and month quota periods
- the budget manager's interval maths, including shared budgets and an exhausted quota
- fallback when the first provider fails
- stale cache from an earlier provider never hiding fresh data from a later one
- a fallback provider updating the same match row
- the budget manager holding back every provider in a chain
- the balldontlie parser
- the live-events push only firing when a timeline changes
- the admin endpoint never including secrets

Step 3 adds:

- Elo updates, the margin-of-victory multiplier and season regression
- recovering the ordered-logit parameters from simulated data
- the Dixon-Coles tau factor, an analytic-vs-numeric gradient check and recovering simulated strengths
- the order of xG sources (Understat, then shot proxy, then goals) and the time decay
- the shot-proxy fit
- every market, including quarter-line Asian handicaps and integer-line pushes
- in-play behaviour
- scoring rules against hand-computed values
- the CSV and Understat parsers
- the promotion gate
- the backtest no-leakage check
- predictions freezing at kick-off and invalidation

Steps 4–8 add:

- odds format conversion
- multiplicative, power and Shin de-vig (including the known symmetric case and longshot behaviour)
- EV and quarter Kelly, plus Kelly over split-handicap settlements
- the EV_low hard gate and the exact score formula
- Asian-handicap value with the pessimistic sigma shift
- ensemble weights, isotonic calibration and the reliability function
- The Odds API and Polymarket parsers
- odds snapshot deduplication and board views
- the agent's stake sizing, 5% cap, 25% exposure cap and one-bet-per-market rule
- the stop-loss pause and manual resume
- reset archiving history
- settlement of every market, including 90-minute 1X2, quarter totals, split Asian handicaps and cricket ties
- voided parlay legs
- ledger balance consistency and immutability (database triggers)
- parlay tier rules and the weekend window
- the basketball rating fit (recovering the simulated truth), spread/total settlement grids, in-play and clock parsing
- the cricket tables, score parsing, strength response, live chase conditioning and Cricsheet fitting
- the Leagues & teams endpoints
- the pick log (logging at kick-off, idempotence, flat-unit settlement, track record)
- per-browser wallets (isolation, no cross-browser reads, malformed ids) and the admin token
- the Alembic baseline (no drift from the models, ledger triggers, downgrade)
- one-to-one pairing of odds events to fixtures when the same teams meet twice in a few hours

147 backend tests and 8 frontend unit tests in total.

## Data sources and licensing

All data comes from official APIs or public files: API-Football, API-Basketball, balldontlie, CricketData.org, The Odds API, Polymarket's public Gamma API (read-only prices), football-data.co.uk, Understat (rate-limited and cached), Cricsheet, and public RSS feeds. EdgeBoard does not scrape any score app. The name, logo and visual design are original.
