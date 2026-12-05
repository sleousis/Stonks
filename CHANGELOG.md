# Changelog

All notable changes to Stonks. Versions follow [Semantic Versioning](https://semver.org).

Each release section is written by hand from the merge commits and pull request titles, grouped by area. `git cliff --unreleased` (with `cliff.toml`) lists the commits since the last tag to start from. The release workflow publishes the section of the tagged version, and falls back to the `git cliff` list when there is none.

## [Unreleased]

### Backtest results that change

These fix proven bugs. Backtests that hit none of the cases below give the same results as before.

- Delisted holdings now leave the book (P14). Before, a name that stopped trading sat frozen at its last mark to the end of the run and its lot never closed. Now it settles for cash at its last close on the first bar after its last bar, once it is past `instruments.delisted_date` or past the end of its universe membership with no later bar. The new `[backtest.delisting] return` (default 0.0) applies a haircut, for example -0.3. Backtests that held such a name change.
- Mixed-calendar universes no longer drop queued orders. Before, an equity order decided on Friday was replaced by Saturday's rebalance on a crypto bar and never filled. Now an order whose ticker has had no bar since its decision stays queued unless a new decision names the same ticker. Universes that mix crypto with other classes change. Paper books (`production/paper_fills.py`) still cancel such an order at the next tick, a parity gap left for a later change.
- `cost_stress` keeps the whole cost model (P19). Before, its scaled copies dropped broker commissions, US regulatory fees, the impact model (`sqrt_vol`, `istar`), the spread model and the execution algo, so its 1x level was cheaper than the backtest it stressed, and settings with only a commission counted as no costs. Now every level scales the dataset's own model (`CostModelSettings.scaled`), and the 1x level costs what the backtest paid. Cost stress verdicts for datasets with commissions or a non-default impact model change.
- A bar with a NULL, NaN or non-positive close is now skipped, so the last valid mark carries forward. Before, it turned Sharpe into NaN while max drawdown showed 0. Drawdowns now report NaN when an equity curve has one, instead of hiding it.

### Operations and data

- The backfill survives a native crash. Each batch is marked in flight in `backfill_units` before the lake write (state migration 063 adds `in_flight_at` and `crashes`). A unit still marked when a run starts was being written when the last run died: it is written alone next time, and after a second crash it is marked failed and the run moves on. `stonks ingest backfill retry` resets the count. See `docs/backfill.md`.
- Stonks now runs on DuckDB 2.0.1 (`duckdb>=2.0.1,<3`), which has the checkpoint fix behind the backfill crash. Every `register`, `unregister` and `append` goes through the new `store/duck.py` helpers, because 2.0 refuses them while an earlier result is unread. A lake file 1.5 made stays at its storage version and 1.5 can still open it. A file 2.0 creates (a fresh `db init`, backups, lab snapshots) cannot be opened by 1.5. After the switch, `stonks ingest backfill retry --phases edgar` re-runs the edgar units the crash guard marked failed.
- The full backfill can run inside `stonks serve`, so the app stays the lake's only writer. Turn it on with `[ingest.backfill] run_in_app` (or `STONKS_BACKFILL_IN_APP`), optionally `auto_start` (`STONKS_BACKFILL_AUTO_START`). It writes batch by batch through the app's lake write lane, pauses between batches and carries on after a restart. New admin routes `GET /api/ingest/backfill/status` and `POST /api/ingest/backfill/{start,pause,resume}`, the CLI `stonks ingest backfill start|pause|resume`, and the MCP read tool `backfill_status`. See `docs/backfill.md` and `docs/runbooks/switch-lake.md`.
- New `backfill_topup` scheduler job (off by default, daily at 03:30 UTC) runs the `daily_topup` phase through the running server, plus `POST /api/ingest/backfill/topup`. It needs the `all_in_one` plan. Runbook: `docs/runbooks/switch-lake.md`.
- The nightly backup no longer stops the api and the scheduler. `backup.sh` asks the running server for the backup (`stonks backup backup --server URL`, needs an admin `STONKS_API_TOKEN`). If that fails, the run fails and the writers keep running.
- `python -m stonks.engine replay` runs on a copy of the state DB under `engine_replays/`, never the live ledger, and opens the lake read-only unless `--write-bars` is given. `--state F` reuses a copy.
- `wikipedia_sp500` now refuses a page with no changes table (Wikipedia removed it in August 2026), since members without history bias every backtest. Use `eodhd`, or import an older revision with the new converter (`docs/universes.md`). An index refresh with no dated changes warns. The console's default index source is now `eodhd`.
- New runbooks: tick failed, disk full, and switching to the backfill lake.

### Live trading fixes

- An IBKR order left `Inactive` now resolves to `rejected` (or `cancelled` after a partial fill) instead of `unknown`, which blocked the portfolio's submits for good.
- Delayed IBKR option quotes are labelled (`OptionQuote.delayed`) and never price a live combo limit.
- Flex option event ids no longer hold the account id (`flex:<conid>:<day>:<kind>`). An event already booked under the old id is not booked again.

### Faster backtests, same results

- A `single_winner` pipeline backtest with no risk policy no longer builds its daily history (about 11x faster on 30 tickers over 1,500 days).
- `core.interval.visible_cutoff` is memoised (a plain Momentum backtest on 30 tickers runs in about 0.8 s instead of 1.3 s).

## [1.0.0] - 2026-09-28

The first tagged release. It covers everything merged to `main` up to pull request #24. The biggest new parts since pull request #23 are the Interactive Brokers path to real money, the complete trader product, the intraday engine and deeper research tools. Live trading, intraday, options and the assistant are all off by default.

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
- 32 example strategies, 6 wrappers and 22 survival tests in total.

### Options

- Research options, off by default and never in the tick: instruments, chains, QuantLib pricing, backtests, risk rules and five strategies.
- Price with a Treasury rate curve and only the dividends declared by the pricing day.
- Browse chains, payoffs, strategies and backtests on the console's Options page and through MCP.

### Console

- A trader workspace: first-run guide, watchlists, charts, leaderboard, tear sheets, ticker compare, rolling Sharpe, monthly heatmap, PDF printing and open lots.
- New pages and panels: Approvals, live settings, gateway health, order states, manual order ticket, drafts, price alerts, Telegram link, assistant chat, cash flows, tax, calendars, screener, factors, model versions and the Live page.
- Its own look (trading day spine, tape and ticket, brass means real money), trader words only, zero axe issues and Lighthouse mobile scores of 98 and up.

### Operations

- Deploy on a cloud VM or a home server from one Compose file, with profiles for the scheduler, lab worker, backups, both IB Gateways and the AI model server.
- New scheduler jobs: `ingest_borrow`, `price_alerts`, `broker_health`, `ibkr_reauth_reminder`, `live_sod_check`, `live_eod_check`, `live_submit`, `live_stops`, `live_gate_days`, `calendars_refresh`, `model_retrain`, `engine_start` and `engine_stop`.
- Engine and stream metrics on `/metrics`, and runbooks for broker outages, gateway re-login, stuck orders, reconcile drift and the kill switch drill.

### Security

- Real money needs a fresh second factor: approving tickets, live manual orders and resuming auto. The CLI asks for a typed confirmation.
- IBKR logins live only in the gateway's Docker secret files. Tokens for Telegram, the assistant and Flex come only from the environment.
- API tokens and MCP can preview live orders but not place them, and cannot approve tickets.

### Upgrading from pull request #23

1. Back up first: `uv run stonks backup backup`.
2. Stop the scheduler, the lab worker and any engine process, then install the new version (`uv sync`, or pull image `1.0.0`).
3. Run `uv run stonks db init`. It applies SQLite migrations 027 to 044 and DuckDB migrations 019 to 022. Migrations 033, 035, 039, 040 and 042 rebuild tables and keep every row.
4. New settings sections, all off or safe by default: `[production.live]` (with `.submit`, `.stages`, `.reconcile`), `[production.intraday_pnl]`, `[streaming]`, `[streaming.monitor]`, `[engine]`, `[factors]`, `[screener]`, `[lifecycle]`, `[lifecycle.swap]`, `[assistant]` (with `.envelope`, `.research`), `[telegram]` and `[sources.ibkr_borrow]`. `[brokers] kind` now accepts `ibkr`, set up under `[brokers.ibkr]`.
5. New environment variables, only for what you turn on:
   - `STONKS_TELEGRAM_BOT_TOKEN` for the Telegram bot.
   - `STONKS_IBKR_FLEX_TOKEN` for Flex statement checks.
   - `EODHD_API_KEY`, which streaming also reads for the EODHD websockets.
   - `STONKS_AI_BASE_URL` and `STONKS_ASSISTANT_API_KEY` for the assistant.
   - `IBKR_READ_ONLY_API`, `IBKR_TIME_ZONE` and `IBKR_AUTO_RESTART_TIME` for the IB Gateway containers.
6. For IBKR, create the secret files in `deploy/ibkr/secrets/` and add `ibkr-paper` to `COMPOSE_PROFILES` (see `deploy/ibkr/README.md`).
