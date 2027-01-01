# Changelog

All notable changes to Stonks. Versions follow [Semantic Versioning](https://semver.org).

Each release section is written by hand from the merge commits and pull request titles, grouped by area. `git cliff --unreleased` (with `cliff.toml`) lists the commits since the last tag to start from. The release workflow publishes the section of the tagged version, and falls back to the `git cliff` list when there is none.

## [Unreleased]

### What's new page

- A What's new page tells people what changed, in plain words, in English and Greek, with a small dot in the menu until they have read it. One file per note in `src/stonks/whats_new/notes/`; how to write one is in `CONTRIBUTING.md`.

### Accounts

- Open sign-up: anyone who reaches Stonks can create an account (`[accounts.signup] mode`: open, approval or closed). Email confirmation, admin approval when the server has no email, abuse limits per IP and address, an optional captcha, a bundled leaked-password check, terms and risk consent with versions, per-person quotas, password reset by link, data export and account deletion. Viewers can now paper trade (the new `paper` scope). See `docs/signup.md`.
- Upgrading: sign-up is open by default and has no captcha until you set `accounts.signup.captcha`; health warns about it. Set `mode = "closed"` to keep the old admin-only behaviour. New quotas limit paper portfolios (5) and strategy follows (20) per person.
- Real money needs no admin. Each trader clears the checks alone: a confirmed email, an authenticator app and the accepted terms and risk notice. `stonks users real-money` and the grant route are gone. Any trader may approve a strategy, which changes nobody else's trading. Only its author and admins demote, retire or swap it. Closing a position and stopping trading never wait for a notice.
- People portal: admins see who needs attention, open one person, read in plain sentences what is wrong and fix it there (unlock, sign out everywhere, send the confirmation email or a test notification). Each opening is audited, the person is told when their account changed, and holdings, orders and chats never show. See `docs/people.md`.
- Upgrading: everyone signs in once more, because the session cookies now carry the `__Host-` prefix. After 100 wrong second-factor codes in a row an account needs a reset under People, or `stonks users reset-2fa` for a sole admin.

### Strategy library

- Strategies has a Library view of every strategy put on trial and the built-in ideas, ordered by evidence level (`GET /api/strategies/library`). Rule strategies copy into a private draft.
- The leaderboard no longer sorts by Sharpe ratio. `sort=sharpe` and `sort=return` are answered by verdict.

### One-way upgrade

Going back to 1.0.0 after this upgrade means restoring the backup taken before it (`uv run stonks backup backup`, then the restore in [docs/operations.md](docs/operations.md)). These cannot be undone:

- state migration 073: old assistant chats become a tree of messages, and turns a crash left running are closed.
- state migration 078: an API token without an end date gets one.
- state migration 141: the answers kept for repeated requests in the last 24 hours are cleared.
- state migration 169: how each investing plan acts is stored in a new form.
- state migration 178: price alerts can be about earnings and ex-dividend dates. The version before cannot read such an alert, so delete those first if you go back without the backup.

### Settings file

- Upgrading: Stonks loads only the `.env` of its own checkout or install. A `.env` in a folder above it is no longer picked up: move it, or name it with `STONKS_ENV_FILE`. See [docs/container-env.md](docs/container-env.md#which-env-is-read).
- A `stonks` command that changes data names its data folder on stderr.

### Shell commands

- Upgrading: every refused command ends with exit code 2. A name that is not there, a change that conflicts, a refused promotion and a trading run that cannot start ended with 1 in some commands before. 1 now only means a failed check or failed work. `stonks options ingest` ends with 1 when every name failed.
- `stonks lab run` and `stonks lab sweep` follow the app's limits, window checks and defaults: the random tuner with 20 trials. Name `--tuner grid` for a full grid.
- `stonks tick` takes `--reason`, and each run leaves a row in the audit log. `stonks universe` changes take `--reason` too, and need it for the universe the daily run trades.

### Code strategies and lab workers

- Upgrading: `[api] allow_code_strategies` works only when Stonks runs on Linux, as in its Docker image. On Windows and macOS it stays off, and the console says why.
- Upgrading: a lab worker on another machine must run the same Stonks version as the server. The server checks each upload, and a strategy that saves a model file goes on trial only when a worker on the server trained it.

### Checks

- CodeQL runs on every pull request that changes code, and a high finding from CodeQL, `npm audit` or `pip-audit` fails the build unless `.github/audit/allowlist.json` names it with a reason and an end date.
- A security checklist against OWASP ASVS 5.0 level 2: `docs/security-asvs.md`.
- Every release is tested by upgrading a copy of the data of the releases before it, and its notes name the upgrades that cannot be undone.

### Breaking API changes

- The assistant chat routes (`/api/assistant/...`) now speak camelCase, like the AG-UI events on their stream: `created_at` is `createdAt`, `research_only` is `researchOnly` and so on. `AssistantStatusView` no longer returns `enabled`, `frozen_until`, `max_steps`, `max_tokens`, `order_tools`, `prompt_version`, `reason`, `research_only` or `timeout_seconds` in snake_case, and `MessageView` no longer returns `tool_calls`, `tool_call_id` or `tool_name`. Sending a chat message needs `clientMessageId`. Only the console uses these routes. `uv run python -m tools.openapi_diff` lists every change against the last release.
- These writes need a `reason` in the body: starting, pausing, resuming and retrying the backfill, restoring a backup, changing risk limits, running a job now, changing a strategy's status, approving a ticket and swapping or rejecting a model version. Lifting the assistant freeze takes it as a query parameter, and `POST /api/tickets/submit` needs a body.
- The daily P&L CSV (`GET /api/exports/pnl`) renames `daily_return` to `daily_change_pct` and `cumulative_return` to `change_since_start_pct`, and adds the TWR with its dates.
- `GET /api/market/bars` answers split- and dividend-adjusted prices. Pass `adjusted=false` for prices as traded.
- `InsightsTotalsView` and `PortfolioTotalsView` give `cash` and `total_value` apart for paper and real money, never added together.
- `DELETE /api/universes/{universe_id}` answers 204 with no body, not 200 with the deleted definition. A second delete answers 404. The new `DELETE /api/portfolios/{portfolio_id}` closes a portfolio: it is archived, its history stays, and a second delete answers 204 again.
- `POST /api/ingest/backfill/start` answers 202 with the job, like every other route that starts one, not 200. The body is unchanged.

### New API values

Response fields that gained a value since 1.0.0. Clients show a value they do not know as plain text (REQ-API-CONTRACT-9), and `uv run python -m tools.openapi_diff` fails while a new value is missing here.

- Job `status`: `interrupted`.
- Live stages (`stage`, `next_stage`, `from_stage`, `to_stage`, `target`, `live_stage`): `gateway_readonly`, `exchange_practice`.
- Halt `kind`: `day_loss`.
- Order drafts `status`: `needs_recheck`, `voided`, `withdrawn`.
- Manual order `order_type`: `stop`, `stop_limit`.
- Strategy sweep `verdict`: `cancelled`. Leaderboard `sort`: `verdict`.
- Token `ApiScope`: `deploy_agent`, `paper`, `status_probe`.
- Second factor `method`: `passkey`.
- Chat message `role`: `system`.
- Notification preference `category`: `briefing`, `deploy`, `fill`.
- Cash flow `source`: `plan`.
- Tax and account `jurisdiction`: `cy`.
- Scheduled job `off_reason`: `offsite_off`, `checked_in_app`, `live_prices_off`, `no_intraday_portfolio`, `no_option_strategies`.
- System setting `group`: `accounts`, `assistant`, `data`, `intraday`, `studio`.
- Account `role`: `deputy`.
- Screener metric `group`: `calendar`, `unit`: `days`.
- Price alert `condition`: `earnings_within`, `ex_dividend_within`.
- Go-live check `name`: `crisis_window`, `short_borrow_costs`. Go-live report `source`: `sleeve`.

### Operations

- The backfill pauses itself when the lake's disk falls below the floor of the `disk_space` check, and only an admin resumes it. A running backfill that stores nothing fails the new `backfill_stalled` check. See `docs/backfill.md`.
- The Backfill page and `stonks ingest backfill failed` list failed units with their last error, and the page can try a phase again.
- Upgrading: start, pause, resume and retry of the backfill now need a reason (`--reason`, or `reason` in the API body) and write an audit row.
- `stonks serve` starts without a lake it cannot open, says which file and why (`lake_open`), and picks the file up once it is fixed.
- Service levels at System, Service levels, with a weekly report to the admins (`docs/slo.md`). Every answer carries an `X-Request-Id`, `/metrics` has request times per route, and admins are alerted of a spike in sign-ups, failed sign-ins or refused requests (`[access_alerts]`).
- Health and the Data page show how long ago each scheduled data job last succeeded.

### Fixed

- Adding a ticker to Compare on a chart no longer jumps to the top of the page, and the comparison loads at once.
- App startup on a big Parquet lake took minutes: every lake open bound the `bars` view over all partition files. The view now binds against one file and lists the files only when a query runs. `app.context.started` logs its duration.

## [1.0.0] - 2026-12-05

The first tagged release. It covers everything merged to `main` up to pull request #89. The biggest new parts since pull request #23 are the Interactive Brokers path to real money, the complete trader product, the intraday engine, deeper research tools, a full EODHD backfill and a redesigned console. Live trading, intraday, options, margin, eToro trading and the assistant are all off by default.

### Live trading

- Trade through Interactive Brokers: an IBKR adapter over `ib_async` behind the `Broker` seam, with a contract cache, the broker's what-if, day and good till cancelled orders and London prices in pounds.
- Run IB Gateway in Compose (`ibkr-paper` and `ibkr-live` profiles). The `broker_health` job probes it every 5 minutes, and a Sunday push reminds you to approve the weekly login.
- Move a portfolio to real money in stages: simulated paper, broker paper, live small, live scale. Each step has a gate report, and a dry-run preview shows the next orders without sending them.
- Approve each trade: the new `approve` mode writes order tickets, and the `live_submit` job sends the approved ones in a window before the open.
- Reconcile with the broker at the start of day, before a submit and at the end of day. Unexplained drift opens the `broker_drift` halt and pauses auto. An outage only skips the day.
- Check cash and IBKR Flex statements against Stonks' own fills, with drift metrics that feed the stage gates.
- Keep account rules for US and EU accounts, and live safeguards: live caps, a capital ramp, a price band, an order cap per run and the `runaway` halt.
- Place optional protective stops at the broker, one per position, sharing a one-cancels-other group with its exits.
- Hold a short sale of a hard to borrow name for a person, check daily borrow rates, and gap-check opening tickets against the pre-open quote.
- Give the API its own IBKR client id, so the kill switch and manual orders work while the tick holds a session.
- Prove it before real money: IBKR paper contract tests, a paper soak report, a kill switch drill and live runbooks.
- Trade on margin at IBKR (off by default): buying power from the what-if margin with a buffer, locates before shorts, the pattern day trading rule, margin cushion checks and reduction, and live borrow fees.
- Trade options at IBKR (off by default): single and combo orders at collared limits, an approval level per portfolio, assignment and expiry handling, and a ticket for every option order.
- Paper and model books fill at the next open through the backtest's fill and cost model, with a parity test against the backtest.
- Trade at eToro through its official public API (off by default): market orders in whole units at leverage 1, no CFDs or shorts, every risk rule, halt and the stage guard. A demo key counts as broker paper.
- Import DEGIRO statements (Transactions, Account statement and Portfolio exports in seven languages), read only, since DEGIRO has no API and forbids automated tools. SnapTrade routes that reach DEGIRO unofficially are refused.
- Whole shares and IBKR tiered or fixed commissions with US sell fees, execution algorithms (adaptive, TWAP, VWAP) and a rebalancing planner.
- A second-source price check before the tick, a replay of recent sessions before a book starts or moves up a stage, and recorded kill switch drills the stage gates require.
- An IBKR order left `Inactive` now resolves to `rejected` (or `cancelled` after a partial fill) instead of `unknown`, which blocked the portfolio's submits for good.
- Delayed IBKR option quotes are labelled (`OptionQuote.delayed`) and never price a live combo limit.
- Flex option event ids no longer hold the account id (`flex:<conid>:<day>:<kind>`). An event already booked under the old id is not booked again.

### Product

- Place, change and cancel manual orders on your own portfolios. Every order goes through the halts, the risk rules and the broker, and the tick never trades a manual holding.
- Set price alerts on tickers and watchlists.
- Link Telegram and get notifications there. A bot acts as the linked user.
- Chat with an in-app AI assistant on a local model (Ollama, vLLM or llama.cpp). It acts as the signed-in user, can only draft orders, and freezes itself after a burst of writes.
- Track deposits and withdrawals, with time-weighted and money-weighted returns in the portfolio's base currency (FX rates in the lake).
- Export yearly tax files: realised gains by FIFO or specific lots, US wash sales and dividends.
- See earnings, dividend and economic calendars, news, an earnings warning before the next open, and economic release alerts by country and importance.
- Screen stocks on price and fundamental metrics, save screens, run whole-exchange screens as jobs, and turn a screen into a universe.
- Edit universes and read their membership history on the universes page.
- Use Stonks with no broker at all: build, backtest and follow a strategy and get its signals on Telegram. Guard tests fail if any step starts to need IBKR.
- A round-trip trade journal with playbooks, R multiples and a P&L calendar, a trade plan with stop and target, a pre-trade tax preview and a behaviour report.
- See why a ticker did or did not trade on each run.
- Screen alerts, a demo portfolio, CSV statement imports with undo, and privacy mode.
- The assistant checks every number in a reply against its tool results, writes research-only briefings before the open and after the close, and API tokens can be limited to named MCP tool groups.

### Intraday

- Stream live quotes into 1-minute bars behind a `StreamingSource` seam: EODHD websockets, IBKR quotes and replay of a recording.
- Decide on every bar close with the event driver and decision step. The intraday backtest runs the same code.
- Route intraday day orders through the order state machine, with minute fills in the simulated broker and IBKR day orders.
- Run the engine as its own process with crash recovery, stop files and `engine_start` and `engine_stop` jobs.
- Apply session rules, trading halts, intraday risk rules and the `intraday_loss` halt.
- Mark books live and track intraday P&L. Watch the stream and engine on the Live page, with a dead-man alert when no bar closes in market hours.
- Measure intraday trading costs and propose a calibrated cost block (never applied by itself).
- Three intraday strategies: opening range breakout, VWAP reversion and intraday momentum.

### Research

- Tune with Optuna (TPE, NSGA-II, random, pruning), score with risk-aware objectives, and see parameter heatmaps with the plateau verdict.
- Build factors: the `alpha158`, `classic` and `fundamentals` libraries, a formula language compiled to DuckDB SQL, factor tear sheets, model datasets and the `factor` strategy.
- Model risk with PCA and style factors, cap style exposure, and attribute P&L to factors.
- Weigh forecasts net of costs with the speed limit.
- Keep model versions: scheduled retraining into candidates that run as model books, and governed swaps.
- Run an AI research loop that proposes hypotheses under a trial and compute budget, validates only after the model's cutoff and never registers a strategy.
- Read sector labels and restated statements point in time, so nothing leaks backward.
- New strategies: dual momentum, calm stocks (low volatility), seasonality, RSI 2 dip buying, post-earnings drift, a learning ranker, filing events and the `investments_swing` swing framework.
- Multiple testing and model checks, an ML toolkit, forecasting models (Chronos, TimesFM, Kronos and baselines) with a pretraining cutoff the lab enforces, EDGAR filings, factor provenance, and ETF look-through.
- The trial ledger stores each trial as it finishes, reaps dead runs and caps pools per run. `stonks lab verify` rescores the stored winner on the dataset rebuilt from the manifest, which now adds a source hash, a data fingerprint and the search recipe.
- Objective and tuner registries with API, CLI and MCP listings, and plugins through entry points.
- Fund holdings and macro figures are read point in time by revision, so a revision cannot leak into an earlier decision.
- 41 example strategies, 6 wrappers and 24 survival tests in total.

### Backtest results that change

These fix proven bugs found after pull request #24. Backtests that hit none of the cases below give the same results as before.

- Delisted holdings now leave the book (P14). Before, a name that stopped trading sat frozen at its last mark to the end of the run and its lot never closed. Now it settles for cash at its last close on the first bar after its last bar, once it is past `instruments.delisted_date` or past the end of its universe membership with no later bar. The new `[backtest.delisting] return` (default 0.0) applies a haircut, for example -0.3. Backtests that held such a name change.
- Mixed-calendar universes no longer drop queued orders. Before, an equity order decided on Friday was replaced by Saturday's rebalance on a crypto bar and never filled. Now an order whose ticker has had no bar since its decision stays queued unless a new decision names the same ticker. Universes that mix crypto with other classes change. Paper books (`production/paper_fills.py`) still cancel such an order at the next tick, a parity gap left for a later change.
- `cost_stress` keeps the whole cost model (P19). Before, its scaled copies dropped broker commissions, US regulatory fees, the impact model (`sqrt_vol`, `istar`), the spread model and the execution algo, so its 1x level was cheaper than the backtest it stressed, and settings with only a commission counted as no costs. Now every level scales the dataset's own model (`CostModelSettings.scaled`), and the 1x level costs what the backtest paid. Cost stress verdicts for datasets with commissions or a non-default impact model change.
- A bar with a NULL, NaN or non-positive close is now skipped, so the last valid mark carries forward. Before, it turned Sharpe into NaN while max drawdown showed 0. Drawdowns now report NaN when an equity curve has one, instead of hiding it.

### Faster backtests, same results

- A `single_winner` pipeline backtest with no risk policy no longer builds its daily history (about 11x faster on 30 tickers over 1,500 days).
- `core.interval.visible_cutoff` is memoised (a plain Momentum backtest on 30 tickers runs in about 0.8 s instead of 1.3 s).

### Options

- Research options, off by default and never in the tick: instruments, chains, QuantLib pricing, backtests, risk rules and five strategies.
- Price with a Treasury rate curve and only the dividends declared by the pricing day.
- Browse chains, payoffs, strategies and backtests on the console's Options page and through MCP.

### Console

- A trader workspace: first-run guide, watchlists, charts, leaderboard, tear sheets, ticker compare, rolling Sharpe, monthly heatmap, PDF printing and open lots.
- New pages and panels: Approvals, live settings, gateway health, order states, manual order ticket, drafts, price alerts, Telegram link, assistant chat, cash flows, tax, calendars, screener, factors, model versions and the Live page.
- Its own look (trading day spine, tape and ticket, brass means real money), trader words only, zero axe issues and Lighthouse mobile scores of 98 and up.
- A new look and structure: a top bar with workspaces and page tabs, a session rail on every page, a bottom nav on phones, one Strategies page, one Going live page per portfolio and one order list. Old addresses redirect.
- Plain trader words: strategies read On trial, Approved and Retired, and "Live" only means real money. Brass and LIVE stamps appear only at real-money stages.
- One status model for safety checks: Health never says "All good" when checks are missing, and the rail warns when the scheduler is stopped.
- System settings are editable from the console, audited, with a fresh second factor.
- The Ticket logo, the Exchange Board type (self-hosted Archivo and Martian Mono) and a public landing page for signed-out visitors.

### Operations

- Deploy on a cloud VM or a home server from one Compose file, with profiles for the scheduler, lab worker, backups, both IB Gateways and the AI model server.
- New scheduler jobs: `ingest_borrow`, `price_alerts`, `broker_health`, `ibkr_reauth_reminder`, `live_sod_check`, `live_eod_check`, `live_submit`, `live_stops`, `live_gate_days`, `calendars_refresh`, `model_retrain`, `engine_start` and `engine_stop`.
- Engine and stream metrics on `/metrics`, and runbooks for broker outages, gateway re-login, stuck orders, reconcile drift and the kill switch drill.
- A resumable EODHD backfill (`stonks ingest backfill`) fills the lake with everything the All-in-one plan offers, plus free EDGAR, borrow and TVL phases, under a daily call budget. See `docs/backfill.md`.
- The backfill survives a native crash. Each batch is marked in flight in `backfill_units` before the lake write (state migration 063 adds `in_flight_at` and `crashes`). A unit still marked when a run starts was being written when the last run died: it is written alone next time, and after a second crash it is marked failed and the run moves on. `stonks ingest backfill retry` resets the count. See `docs/backfill.md`.
- Stonks now runs on DuckDB 2.0.1 (`duckdb>=2.0.1,<3`), which has the checkpoint fix behind the backfill crash. Every `register`, `unregister` and `append` goes through the new `store/duck.py` helpers, because 2.0 refuses them while an earlier result is unread. A lake file 1.5 made stays at its storage version and 1.5 can still open it. A file 2.0 creates (a fresh `db init`, backups, lab snapshots) cannot be opened by 1.5. After the switch, `stonks ingest backfill retry --phases edgar` re-runs the edgar units the crash guard marked failed.
- The full backfill can run inside `stonks serve`, so the app stays the lake's only writer. Turn it on with `[ingest.backfill] run_in_app` (or `STONKS_BACKFILL_IN_APP`), optionally `auto_start` (`STONKS_BACKFILL_AUTO_START`). It writes batch by batch through the app's lake write lane, pauses between batches and carries on after a restart. New admin routes `GET /api/ingest/backfill/status` and `POST /api/ingest/backfill/{start,pause,resume}`, the CLI `stonks ingest backfill start|pause|resume`, and the MCP read tool `backfill_status`. See `docs/backfill.md` and `docs/runbooks/switch-lake.md`.
- New `backfill_topup` scheduler job (off by default, daily at 03:30 UTC) runs the `daily_topup` phase through the running server, plus `POST /api/ingest/backfill/topup`. It needs the `all_in_one` plan. Runbook: `docs/runbooks/switch-lake.md`.
- The nightly backup no longer stops the api and the scheduler. `backup.sh` asks the running server for the backup (`stonks backup backup --server URL`, needs an admin `STONKS_API_TOKEN`). If that fails, the run fails and the writers keep running.
- `python -m stonks.engine replay` runs on a copy of the state DB under `engine_replays/`, never the live ledger, and opens the lake read-only unless `--write-bars` is given. `--state F` reuses a copy.
- `wikipedia_sp500` now refuses a page with no changes table (Wikipedia removed it in August 2026), since members without history bias every backtest. Use `eodhd`, or import an older revision with the new converter (`docs/universes.md`). An index refresh with no dated changes warns. The console's default index source is now `eodhd`.
- New runbooks: tick failed, disk full, and switching to the backfill lake.
- A remote lab worker runs lab jobs through authenticated API routes, and `STONKS_API_HOST` and `STONKS_API_ALLOWED_HOSTS` set the API host.
- Backup keys live in their own `deploy/backup.env`, and Caddy and the app send a content security policy.
- CI runs the Python tests and the E2E journeys in parallel shards behind the same required check names.

### Security

- Real money needs a fresh second factor: approving tickets, live manual orders and resuming auto. The CLI asks for a typed confirmation.
- IBKR logins live only in the gateway's Docker secret files. Tokens for Telegram, the assistant and Flex come only from the environment.
- API tokens and MCP can preview live orders but not place them, and cannot approve tickets.
- A whole-repository review fixed, among others: IBKR partial fills booked twice, the intraday engine re-sending working orders, the tick selling manual holdings at an external broker, traders able to rewrite the trading universe, and secrets written to logs.
- The dependency audits (pip-audit and npm audit) are clean.

### One-way upgrade

- Lake files that DuckDB 2.0 creates (a fresh `db init`, backups, lab snapshots) cannot be opened by an older Stonks on DuckDB 1.5. To go back, restore a backup taken before the upgrade.

### Upgrading from pull request #23

1. Back up first: `uv run stonks backup backup`.
2. Stop the scheduler, the lab worker and any engine process, then install the new version (`uv sync`, or pull image `1.0.0`).
3. Run `uv run stonks db init`. It applies SQLite migrations 027 to 063 and DuckDB migrations 019 to 026. Migrations 033, 035, 039, 040, 042, 046, 047 and 051 rebuild tables and keep every row. Migration 063 adds the backfill crash guard (`backfill_units.in_flight_at` and `crashes`).
4. DuckDB 2.0: Stonks now needs DuckDB 2.0.1 or later. A lake file made by DuckDB 1.5 keeps its storage version and still opens in 1.5. A file DuckDB 2.0 creates (a fresh `db init`, backups, lab snapshots) cannot be opened by 1.5, so do not go back to an older Stonks with it. If an earlier backfill marked edgar units failed after a crash, run `uv run stonks ingest backfill retry --phases edgar`.
5. New settings sections, all off or safe by default: `[production.live]` (with `.submit`, `.stages`, `.reconcile`), `[production.intraday_pnl]`, `[streaming]`, `[streaming.monitor]`, `[engine]`, `[factors]`, `[screener]`, `[lifecycle]`, `[lifecycle.swap]`, `[assistant]` (with `.envelope`, `.research`, `.grounding`, `.briefings`), `[telegram]`, `[sources.ibkr_borrow]`, `[production.price_check]`, `[production.decisions]`, `[production.options]`, `[connections.etoro]` and `[ingest.backfill]`. `[brokers] kind` now accepts `ibkr`, set up under `[brokers.ibkr]`.
6. The backfill inside the app: to let `stonks serve` run it as the lake's only writer, set `[ingest.backfill] run_in_app = true` (or `STONKS_BACKFILL_IN_APP=true`), and `auto_start = true` (or `STONKS_BACKFILL_AUTO_START=true`) to start it with the app. It needs `STONKS_EODHD_PLAN=all_in_one` and an admin `STONKS_API_TOKEN` for the CLI. The `backfill_topup` job is off by default. See `docs/backfill.md` and `docs/runbooks/switch-lake.md`.
7. New environment variables, only for what you turn on:
   - `STONKS_TELEGRAM_BOT_TOKEN` for the Telegram bot.
   - `STONKS_IBKR_FLEX_TOKEN` for Flex statement checks.
   - `EODHD_API_KEY`, which streaming also reads for the EODHD websockets.
   - `STONKS_EODHD_PLAN=all_in_one` for the backfill and the top-up job.
   - `STONKS_AI_BASE_URL` and `STONKS_ASSISTANT_API_KEY` for the assistant.
   - `STONKS_API_HOST` and `STONKS_API_ALLOWED_HOSTS` for the API host behind Caddy.
   - `IBKR_READ_ONLY_API`, `IBKR_TIME_ZONE` and `IBKR_AUTO_RESTART_TIME` for the IB Gateway containers.
8. Compose: move the restic password, bucket keys and ping URLs from `deploy/.env` to `deploy/backup.env` (copy `deploy/backup.env.example`). `STONKS_API_TOKEN` must be set, since `deploy.sh` refuses `change-me`, and the nightly backup uses it to ask the running server for the backup.
9. For IBKR, create the secret files in `deploy/ibkr/secrets/` and add `ibkr-paper` to `COMPOSE_PROFILES` (see `deploy/ibkr/README.md`).
10. The new logo and fonts ship inside the console build and need no action.
