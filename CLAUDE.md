# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this project is

An end-to-end multi-asset research and trading system: ingest data into a lake, test strategies in a lab, register the survivors, and run a daily production tick that trades one or more portfolios. The CLI, REST API, MCP server and Angular web console all sit on one service layer.

Asset classes (closed set in `core.types.AssetClass`): `equity`, `crypto`, `commodity`, `bond`. Equities are the default and have the richest metadata (statements, dividends, insiders, analysts, ...). Other classes use the same `bars` time series plus small profile tables.

Read first: `docs/architecture.md` (the system), `docs/principles.md` (the research and risk rules every change must respect), `docs/operations.md`, `docs/backfill.md`, `docs/deploy.md`, `docs/roadmap.md`, `docs/design/accounts-and-modes.md`, `docs/design/intraday.md`, `docs/strategies/README.md`, `docs/requirements/README.md` (the numbered requirements; a PR that changes behaviour updates its rows and `uv run python -m tools.requirements_check` must pass. It prints the totals per area, which are never stored in git).

## Commands

All commands assume `uv` (`pipx install uv`). Run from the repo root.

```bash
uv sync                          # install deps into .venv (Python 3.12+)
uv sync --extra chronos|timesfm|kronos|forecasters   # optional forecasting models (docs/forecasting.md)
uv run pytest -n auto            # unit + integration tests in parallel; no network (sockets reach loopback only). Takes several minutes (about 12 on 3 workers)
uv run pytest tests/unit/test_params_spec.py -k "tunable"   # one test by path + keyword
STONKS_RUN_LIVE_TESTS=1 uv run pytest -m live   # live API contract tests (real keys in .env)
uv run ruff check . && uv run ruff format .
uv run python -m tools.text_gate               # words: no em dash in docs, never "closed to strangers", P-numbers exist
uv run python -m tools.one_way_check           # migrations that cannot be undone are named in CHANGELOG.md (CONTRIBUTING.md, Migrations)
uv run python -m tools.asvs_check              # docs/security-asvs.md has every ASVS item
uv run python -m tools.pyright_gate            # pyright, fails on errors not in the baseline
uv run python -m tools.docs_check              # docs rules: no em dash, one topic per page; --wiki FOLDER checks a wiki checkout
uv run pytest -n auto --cov --cov-report=json && uv run python -m tools.coverage_gate coverage.json
uv run --with cosmic-ray python -m tools.mutation --only pnl   # mutation testing (slow)

# Stores
uv run stonks db init            # migrate lake.duckdb and state.sqlite
uv run stonks db info            # tables and row counts
uv run python -m stonks.store.bars_migrate --to parquet   # move bars to the Parquet store

# Ingest (--source eodhd|yahoo where it applies)
uv run stonks ingest prices --tickers AAPL.US --since 2025-05-01
uv run stonks ingest fundamentals|metadata|intraday --tickers AAPL.US
uv run stonks ingest macro | tvl | exchanges
uv run stonks ingest aggregate --tickers AAPL.US --from 1h --to 4h
uv run stonks ingest all-intervals --tickers AAPL.US
uv run stonks audit statements [--tickers AAPL.US]   # statement audit (also runs after ingest fundamentals)
uv run stonks ingest backfill run [--phases ... --exchanges US,LSE --max-calls N --budget N --until-budget]   # resumable full EODHD backfill plus free EDGAR, borrow and TVL phases (docs/backfill.md)
uv run stonks ingest backfill status [--json] | failed [--phases ...] | retry [--phases ...] --reason "..."   # progress per phase, calls today, ETA, failed units
uv run stonks ingest backfill start|pause|resume --reason "..." [--server URL]   # the backfill inside `stonks serve` ([ingest.backfill] run_in_app, STONKS_BACKFILL_IN_APP)

# Universes and on-demand data (docs/universes.md)
uv run stonks universe list | show ID | members ID --as-of YYYY-MM-DD
uv run stonks universe create ID [--kind list|exchange|rule|index] [--tickers ...|--csv FILE|--spec JSON]
uv run stonks universe listed [EXCHANGE] --as-of YYYY-MM-DD   # what was listed that day, delisted since included
uv run stonks universe refresh ID | delete ID --yes | import-index INDEX FILE
uv run stonks universe ensure ID --start ... --end ... [--interval 1d --source eodhd]
# Index sources: prefer `eodhd`. `wikipedia_sp500` is only a fallback: Wikipedia dropped the S&P 500 changes table in Aug 2026, so it fails on today's page.

# Screener and calendars (docs/universes.md#screener, docs/calendars.md)
uv run stonks screener metrics | run --spec JSON [--as-of ...] | save NAME --spec JSON | list | delete ID
uv run stonks screener universe ID (--spec JSON|--screen ID) [--mode rule|snapshot]   # a screen as a universe
uv run stonks screener alert ID [--weekly fri] | alerts | alert-events | alert-delete ID | alerts-run   # screen alerts (23.17)
uv run stonks calendars show|news [--scope holdings|watchlists|tickers|all] | earnings-check TICKERS
uv run stonks calendars refresh [--source eodhd] [--no-alerts]   # also the daily calendars_refresh job

# Lab and registry
uv run stonks lab run momentum --start 2023-01-01 --end 2025-01-01 --tickers AAPL.US,MSFT.US --preset promotion
uv run stonks lab run ... --strict | --no-preflight   # data preflight: warnings as errors, or skip it
uv run stonks lab run ... --universe-id ID [--ensure-data]   # a stored universe, fetching missing bars first
uv run stonks lab sweep --start 2023-01-01 --end 2025-01-01
uv run stonks lab ic --strategy momentum --tickers AAPL.US [--events]   # signal IC and event study
uv run stonks lab verify [RUN_OR_STRATEGY ...] [--tolerance 0.05 --alert --json]   # rerun stored results, report drift and restatements
uv run stonks lab run ... --objective cv_sharpe   # score trials on purged folds (also cv_cagr, cv_final_return)
uv run stonks lab objectives | tuners   # the registry names a run takes; --tuner prescreen, --tuner-options JSON
uv run stonks lab run ... --tuner optuna [--sampler tpe|nsga2|random --prune] --heatmap auto|x,y   # Bayesian search, parameter heatmap
uv run stonks registry list [--status active|shadow|retired]
uv run stonks registry show|history <id>
uv run stonks registry promote <id> [--override --reason "..."]
uv run stonks registry shadow|retire <id> --reason "..."
uv run stonks registry versions|version-history <id> | candidates | calibration <id> VERSION   # model versions (docs/model-lifecycle.md)
uv run stonks registry retrain [<id>...] | swap-check|swap|reject <id> VERSION   # refit into a candidate, governed swap
uv run stonks golive check <id>

# Factors (docs/factors.md)
uv run stonks factors list [--set alpha158|classic|fundamentals] | show ID | check 'FORMULA'
uv run stonks factors values FACTOR --as-of YYYY-MM-DD --tickers ...|--universe-id ID
uv run stonks factors tearsheet FACTOR --start ... --end ... --universe-id ID [--html F --json F]
uv run stonks factors ranktest FACTOR --start ... --end ... --universe-id ID [--buckets 5|10|20 --every-bars 21 --benchmark SPY.US --no-record]   # buckets as books after costs (REQ-LEAD-RANK-7)
uv run stonks factors dataset alpha158 --start ... --end ... --universe-id ID --out data.parquet
uv run stonks factors bench [classic,published,setups|all] --start ... --end ... --universe-id ID [--q 0.1 --no-record]

# Production
uv run stonks tick [--dry-run] [--as-of YYYY-MM-DD] [--tickers AAPL.US,MSFT.US]
uv run stonks health [--notify]   # also opens or clears the global operational halt
uv run stonks halts list [--all]
uv run stonks halts kill --scope global|user|portfolio [--portfolio ID] [--buys-only] --reason "..."
uv run stonks halts resume ID --reason "..."   # asks you to type RESUME TRADING when it covers real money
uv run stonks halts clear ID --reason "..."    # circuit-breaker or operational halt
uv run stonks reconcile list [--portfolio ID] | show ID | run --portfolio ID [--kind adhoc|sod|submit|eod] | months --portfolio ID   # broker vs ledger drift, months checked against the statement
uv run stonks halts drill [--json-out F --portfolio ID --no-record]   # kill switch dry run: scratch state, simulated broker, run recorded for the stage gates
uv run stonks live soak-report --portfolio ID [--days 20 --strict]   # paper soak summary
uv run stonks record declare|list|show|seal|correct|verify|timestamps|stamp|progress|reports   # declared and sealed records of a portfolio, outside timestamps (docs/operations.md)
uv run stonks record preview ID --label L --out DIR | publishing show|legal-check|data-agreement|switch   # public files and the install's gate, never publishes (docs/public-records.md)
uv run stonks live reconcile --portfolio ID    # sync open orders with the broker now (read only)
uv run stonks pnl [--since YYYY-MM-DD] [--strategy <shadow-id>] [--portfolio ID]
uv run stonks report [--backtest <job-or-strategy> --start ... --end ...]
uv run stonks tca summary|quality|journal|order|note|edit-note|note-history|refresh   # transaction costs and the trade journal
uv run stonks journal trades|show|review|calendar|breakdown|mistakes|playbooks|playbook-add|playbook-edit|labels   # round trips, R, P&L calendar (docs/journal.md)
uv run stonks tca intraday [--by order|sleeve|...] | calibrate --interval 1m --end YYYY-MM-DD [--out F]   # intraday TCA, proposed cost block (never applied)
uv run stonks options ingest|chain|iv-history|strategies|backtest [--validate]   # options research (Phase 17), nothing trades
uv run stonks futures import-contracts|import-prices FILE | contracts | open|hold|show --portfolio ID | run   # paper futures only (docs/futures.md)
uv run stonks orders place|preview|change|cancel|list [--user E]   # manual orders through every check
uv run stonks algos list|show|set|clear|parents | plan preview|confirm   # execution algos and the rebalancing planner (docs/execution-algos.md)
uv run stonks tickets list|show|approve|reject [--user E]   # order tickets; approve asks you to type APPROVE TICKETS
uv run stonks live stage show|report|promote|demote PORTFOLIO [--to STAGE --reason "..."]   # live stages and gates
uv run stonks live preview PORTFOLIO   # the live book's next orders through the broker's what-if, never sent
uv run stonks price-alerts list|create|delete|events --user E | run   # price alerts, run = the scheduler job
uv run stonks telegram link-code|status|unlink --user E | poll [--once]
uv run stonks tax gains|dividends|pack --year Y [--portfolio ID] | lots [--as-of D] | settings [--preview] | files [ID] | rebuild --year Y   # tax CSVs, see docs/tax.md
uv run stonks ingest fx [--pairs EURUSD,GBPUSD --since ...]   # FX rates into the lake, default: the pairs the portfolios need
uv run stonks ingest borrow [--markets usa,uk]   # IBKR short stock files into borrow_rates
uv run stonks raw-trades status | plan|fetch TICKER --start D --end D   # raw trades and quotes of a few tickers (docs/raw-trades.md)
uv run stonks ingest funds --tickers SPY.US,QQQ.US   # ETF holdings into fund_holdings (look-through, docs/look-through.md)
uv run stonks ingest edgar --tickers AAPL.US [--kinds filings,insiders,holdings --filers CIK]   # SEC filings, needs [sources.edgar] user_agent
uv run stonks cash-flows record|list|reverse ID --user E --portfolio ID   # deposits and withdrawals (TWR, MWR); reverse corrects a mistake with a linked entry
uv run stonks imports preview|commit FILE (--new NAME|--portfolio ID) [--mapping JSON|--preset ID --as-of D] | list | undo ID [--confirm] | save-mapping NAME | mappings | map SYMBOL TICKER | presets   # CSV statements (23.17), DEGIRO presets
uv run stonks chat [--continue | --chat ID] [--model M]   # talk to the assistant in the terminal, the console's own chats (docs/assistant.md)
uv run stonks ask "QUESTION" [--json --read-only --chat ID]   # one question, reads a pipe, exit 4 = waits for a yes in the console
uv run stonks assistant eval [--base-url URL --model M] [--resume FILE] [--record]   # the assistant's eval set; --record adds to the default-model gate (assistant/eval_baseline.json)

# Servers
uv run stonks serve              # REST API + built console on 127.0.0.1:8000
uv run stonks mcp                # MCP server over the running API

# Operations
uv run stonks schedule run|next|runs|run-now JOB|check|metrics
uv run stonks backup backup|verify|restore|undo-restore|list|prune   # undo-restore: put the data back after a restore that was cut off
uv run stonks settings list|set KEY VALUE|reset KEY --reason "..."   # console-editable system settings (overrides on TOML)
uv run stonks ops restart|drain --reason "..." [--deadline MIN --checkpoint-jobs] | status | cancel   # restart the running app, nothing killed (docs/deploy.md)
uv run stonks starter install|list   # three simple strategies On trial and a small universe
uv run stonks ideas list [--user E|--jurisdiction eu] | check [--strict] | run --start ... --end ... [--lake COPY --ids ...]   # built-in ideas and their stored results (docs/strategies/ideas.md)

# People (the shell is admin, and passwords come from a no-echo prompt)
uv run stonks users bootstrap|reset-password|list   # bootstrap also installs the starter set (--no-starter)
uv run stonks users create --email E --name N [--role viewer|trader|admin]
uv run stonks users set-role|disable|enable|reset-2fa --email E   # reset-2fa: sole-admin lockout
uv run stonks users sign-out --email E | --all   # end browser sessions, --all asks for typed words
uv run stonks users reset-2fa --all   # lost master key: everyone enrols again, asks for typed words
uv run stonks --as ADMIN_EMAIL COMMAND ...   # act as a named admin, so audit rows name them
uv run stonks security rewrap [--dry-run]   # rotate STONKS_SECRET_KEYS (docs/security.md)
uv run stonks users deploy-token --email E --out FILE   # the home PC deployer's token (Deployer only), written to a new file, never printed
uv run stonks users signups [--pending] | approve --email E | delete --email E --reason "..." --yes | export --email E --out FILE   # open sign-up (docs/signup.md)

# Operator entry points
uv run python -m stonks.notify vapid-keygen|test --user EMAIL|deliver
uv run python -m stonks.connections providers|list|connect|sync [--due]|...
uv run python -m stonks.security keygen
uv run python -m stonks.streaming sources|run|record|replay   # live streams into 1m bars (Phase 21.1, off by default)
uv run python -m stonks.engine run [--session D] | replay PATH [--write-bars] | status | stop   # the intraday engine (Phase 21, off by default)
```

## Working rules (enforced)

- **TDD.** Write a failing unit test first, then the implementation. Every new component ships with unit tests. Integration tests live under `tests/integration/`; anything that hits a real network goes under `tests/integration/live/`, marked `@pytest.mark.live` and gated by `STONKS_RUN_LIVE_TESTS=1`.
- **Hermetic default runs.** Default `pytest` makes no network calls. Use `FakeDataSource` (canned data) for pipeline tests and the fake broker connection provider for connection tests.
- **Secrets never land in git.** `.env` is gitignored; `.env.example` is the only checked-in template. Secrets come from the environment (API token, broker keys, VAPID, SMTP, `STONKS_SECRET_KEYS`), never TOML.
- **Principles.** Research, validation, sizing and operations changes follow `docs/principles.md` (P-numbers are cited in code and tests).
- **Vendor-agnostic schemas.** Schemas, lake tables and column names describe domain concepts, never vendor JSON shapes. Every `DataSource` fills the same tables with the same columns:
  - Fields whose vendor vocabulary varies (`before_after_market`, `security_type`, analyst `period_relative`) use **normalized literal values**; adapters map vendor strings at parse time.
  - Vendor-only fields with no cross-vendor analogue (EODHD `HomeCategory`, `LogoURL`) are **not added**.
  - **Domain identifiers** (CUSIP, CIK, ISIN, OpenFigi, LEI) live on `TickerProfile`; the EODHD ticker (`AAPL.US`) is one access key among many.
  - **Column names use domain terms** (`change_pct` not `change_p`, `total_shares_pct` not `totalShares`).
- **Third-party libraries.** Prefer well-maintained libraries over hand-rolled trading or finance logic, but wrap every non-trivial one behind a seam (`DataSource`, `Strategy`, `Tuner`, `Objective`, `SurvivalTest`, `Broker`, `BrokerConnection`, `PortfolioConstructor`, `RiskRule`, `BarStore`, a notification `Channel`, or a new ABC) so vendor types never leak into `core/` or other blocks. Examples: `yfinance` in `ingest/sources/yahoo.py`, `alpaca-py` in `execution/brokers/alpaca.py`, `exchange_calendars` in `scheduling/calendar.py`, `pywebpush` in `notify/webpush.py`, `cryptography` in `security/crypto.py`, `websockets` in `streaming/sources/eodhd_ws.py`. numpy, pandas and scipy are exempt.
- **What's new notes.** A change people can see or do something with adds one file, `src/stonks/whats_new/notes/<date>-<slug>.toml`, in English and Greek, for family members who trade, not programmers. Say what it means for "you" in one to three short everyday sentences, never promise profit, and say so when an admin must turn it on. Bad: "Added idempotent retry handling to the order submission endpoint." Good: "If your connection drops while you place an order, Stonks won't send it twice." Rules in `CONTRIBUTING.md`, check with `uv run python -m tools.whats_new`.
- **Registries, not lists.** Survival tests, objectives, tuners, portfolio constructors, risk rules, tick hooks, strategies and factors are discovered from their packages. A new one is one new module; no central list is edited.

## Design work (owner rule, 2026-12-15)

The owner's words: "Use /impeccable for everything, even the strategy studio design, it must be really professional and top notch and cutting edge, we are doing innovation here". Every change people can see (anything under `web/`, generated reports, emails, notifications) goes through the Impeccable skill in `.claude/skills/impeccable`:

- Before the first UI edit, run `.claude/skills/impeccable/scripts/impeccable context --target <file or route>` (on Windows without `sh`, `impeccable.cmd`) from your worktree, follow its directives, and read `.claude/skills/impeccable/reference/craft-floor.md`. Workflow agents without the Skill tool read `.claude/skills/impeccable/SKILL.md` and the reference it routes to.
- A new surface or a new interaction model goes through `shape`, then the new-work playbook. The visual Strategy Studio is the signature surface of the product: design it as innovation inside DESIGN.md's world ("The Ticket and the Tape"), add its new components to DESIGN.md, and hold it to the bar of the best editors in any field.
- Finish every console change with `audit` and `polish` on what changed, `harden` and `adapt` where states, errors, Greek or phones are touched, and verify by looking at the result with `impeccable shot` at 375, 768 and 1440 px, light and dark, English and Greek. Fix what you see before you call it done.
- DESIGN.md and PRODUCT.md stay the authority. Never weaken the brass, cobalt, warning or mono figure rules.

## Architecture in one screen

`docs/architecture.md` is the full map. These are the parts that take several files to see.

- **One service layer.** `app/services.py` connects lake, state, registry, lab, backtests, ticks, studio and jobs. `api/` (FastAPI, `stonks serve`, serves `web/dist`), `mcp/` (talks to the running REST API), the CLI and the Angular console in `web/` are thin transports with no business logic. Every API route declares the permission it needs (`auth/`). The console's client is generated from the OpenAPI spec.
- **`core/`** is dependency free: types, `Interval`, `ParameterSpec`/`Params`, the protocols (`Strategy`, `Tuner`, `Objective`, `SurvivalTest`, `Broker`), the `Clock` seam (system, fixed, fake) and vendor-neutral stream events. Nothing in `core/` imports a vendor library.
- **Data flow.** `ingest/` (`DataSource` ABC, `IngestPipeline`: normalize, quality check into `quarantined_bars`, idempotent upsert, one `ingest_runs` row) fills the DuckDB lake (`store/`). Sources are picked by `--source` through `ingest/sources/registry.py`. EDGAR and IBKR borrow files have their own commands. `ingest/backfill/` is the resumable vendor backfill with phases discovered from `backfill/phases/` and a `CallBudget` against the vendor's own daily count (`docs/backfill.md`). `universes/`, `screener/`, `calendars/` and `factors/` read the lake point in time.
- **Research.** `lab/runner.py` runs preflight, tune, fit, the survival suite and the verdict, then optionally registers. Tuners, objectives and survival tests come from registries (`lab/tuning/registry.py`, `lab/objectives.py`, `lab/survival/registry.py`, presets `quick`, `standard`, `promotion`). Every trial goes into the ledger (`lab/trials.py`), and `lab/manifest.py` records git sha, code hash and a data fingerprint so `stonks lab verify` can rescore a run. `backtest/` is the interval-aware `Backtester` with `SimulatedBroker`, fills, costs and commissions. `stats/` holds PSR, deflated Sharpe, PBO, FDR and data-snooping tests.
- **Strategies.** `BaseStrategy` plus the examples in `strategies/examples/`. `lab/catalog.py` lists every name the lab accepts (`docs/strategies/README.md`). Wrappers (`MacroRegimeFilter`, `LatentRegimeFilter`, `TrailingStopWrapper`, ...) compose around any strategy. `RuleStrategy` backs the Strategy Studio. `strategies/flow/` is the same strategy as a document of typed blocks (`docs/design/visual-studio.md`): one module per block with its English and Greek words, `check`, `apply_edits` (the only way a document changes) and a compiler to the rule spec. Strategies declare `applicable_asset_classes`.
- **One construction pipeline.** `portfolio/pipeline.build_orders` (signals, `PortfolioConstructor`, buffered orders, stale-price guard, risk rules, lot rounding, attribution) is shared by the tick, the backtest and the intraday engine. Change it once, all three move.
- **Governance.** `registry/` stores strategies in SQLite with artifacts under `data/artifacts/<id>/` (paths stored relative). `set_status` is the only writer of `strategies.status`, every change writes `status_changes`, and promotion needs a passing go-live check or an override with a reason. `lifecycle/` retrains model strategies into candidate versions and swaps them through a governed check.
- **Production tick.** `production/tick.py` `run_tick` has three phases: signals (`ranker.py`, once per active strategy), portfolios (one book per portfolio from its paper, approve and auto subscriptions via `load_tick_plan`), then model books (`shadow.py`) and tick hooks. Risk rules are registered in `production/rules/` and set under `[production.risk.rules.*]`. Halts (`production/halts.py`, `risk_halts`) cover the kill switch, circuit breaker, operational halt, runaway, broker drift and intraday loss. Live books add tickets, a submit window, reconcile checks (`execution/drift.py`) and stage gates (`production/live/`).
- **Accounts.** `accounts/` has users with roles (viewer, trader, admin), portfolios and subscriptions with modes `notify`, `paper`, `approve`, `auto`. A promotion subscribes `pf_default` to the strategy (`accounts/default_book.py`). `BookSpec` merges only tighten limits.
- **Brokers.** `execution/brokers/` holds `simulated` (default), `alpaca`, `ibkr/` and `etoro/`. `connections/` is the `BrokerConnection` seam for account sync and auto trading. `route_policy.py` lists aggregator routes a broker's terms forbid. DEGIRO is CSV import only (`connections/statement_presets/`).
- **Intraday (off by default).** `streaming/` turns `StreamingSource` ticks into 1m bars. `raw_trades/` keeps every trade and quote of at most 20 chosen tickers for backtest fills and charts of seconds. `engine/` is the event engine on the same `DecisionStep` and `build_orders`, with crash recovery from the ledger. `backtest/intraday.py` runs the same driver. See `docs/design/intraday.md`.
- **Settings.** `config.py` plus `config/default.toml` and env overrides. Many blocks own their settings model in a local `settings.py`. Console overrides (`config_overrides/`, `settings_overrides` table) lay over TOML and are re-read every 2 s by `AppContext.settings`. They never hold secrets.
- **Other blocks.** `features/` (helper toolkit and the `Forecaster` and `VolForecaster` seams, `docs/forecasting.md`), `options/` (research only, `docs/design/options.md`), `notify/` and `telegram/` (per-user routing and channels), `assistant/` (local-LLM agent over the MCP tools, drafts orders only; the agentic chat runs turns on the server with an AG-UI event log, queue, skills, attachments and widget shapers, `docs/assistant.md`, `docs/design/assistant-chat.md`), `tax/`, `fx/`, `journal/`, `insights/`, `scheduling/` (built-in scheduler with exchange calendars), `ops/` (backup and restore), `security/` (AES-GCM with keys from `STONKS_SECRET_KEYS`).
- **Deploy.** `Dockerfile`, `deploy/` (Compose profiles), `infra/` (Terraform), `.github/workflows/`. Release steps: `CONTRIBUTING.md` and `docs/release-1.0.md`.

## Schemas

Migrations live in `src/stonks/store/migrations_duckdb/` (the lake) and `src/stonks/store/migrations_sqlite/` (state), applied in order by `stonks db init`. Read the latest files for the current tables. A new migration takes the next number. Rules that hold across tables:

- **Point in time (P12).** Data that can be revised (statements, macro, fund holdings, sectors, reference data) has a `_versions` twin with `known_at`, the time Stonks first saw it. Reads with `as_of` and `PointInTimeLake` pick the version known at the decision, so a restatement never leaks backward. SEC data uses the acceptance time as `known_at`.
- **Upserts never erase.** Statement upserts use `COALESCE(EXCLUDED.col, table.col)`, so a NULL never overwrites a stored value but a real restated value does. A fund holdings upsert replaces a whole `(fund, as_of, source)` list and marks missing holdings `removed`.
- **Bars.** `bars (ticker, timestamp, interval, ...)` holds every interval. `prices` is a read-only view of `interval='1d'`. Bars sit behind the `BarStore` seam: the DuckDB table or hive-partitioned Parquet under `<lake dir>/bars`, recorded in `lake_settings.bars_backend`.
- **Instruments.** `instruments` (renamed from `tickers`) carries `asset_class` and the domain identifiers. The EODHD ticker (`AAPL.US`) is one access key among many.
- **Append-only state.** `status_changes`, `audit_log`, `order_tickets`, `live_stage_changes` (a trigger refuses an unlogged stage write), `model_version_events`, `option_events`, `assistant_tool_audit`, `controls_reviews` and `engine_events`, `pnl_corrections`, `journal_note_versions` are never updated in place. `risk_halts` and `strategy_stops` allow one update, the clear (who, when, why), and refuse every delete. `order_overrides` allows one update, the use, and refuses every delete. `lab_runs` and their `lab_trials` refuse every update and delete once the run has its verdict (migration 098, P2).
- **Backfill crash guard.** State migration 063 adds `backfill_units.in_flight_at` (set while a unit's rows are written) and `crashes`. A unit left in flight by a native crash is written alone next time, and failed after two crashes; `stonks ingest backfill retry --reason "..."` resets it.
- **Error columns.** `jobs.error` and `lab_runs.error` hold a plain sentence for everyone. `*.error_detail` holds the raw error and is returned to admins only.

## Conventions to match

- Settings are pydantic models (`config.py`, `config/default.toml`, env overrides); never long kwarg lists. Some blocks own their settings models (`scheduling/config.py`, `ops/config.py`, `ingest/quality_config.py`, `ingest/ensure_settings.py`, `ingest/backfill/settings.py`, `connections/settings.py`, `notify/settings.py`, `production/rules/settings.py`, `factors/settings.py`, `raw_trades/settings.py`, `streaming/settings.py`, `engine/settings.py`, `production/intraday_pnl_settings.py`, `production/live/settings.py`, `execution/brokers/ibkr/settings.py`, `portfolio/settings.py`, `lab/offload/settings.py`, `screener/settings.py`, `lifecycle/settings.py`, `assistant/settings.py`, `telegram/settings.py`).
- ABCs, Protocols and registries are the seams for new behavior (see the third-party rule above).
- Logging via `stonks.logging.get_logger(name)` (structlog JSON). Cross-block actions carry a `run_id` / `tick_id` so logs correlate.
- Free-tier EODHD only returns EOD prices; the fundamentals endpoint returns a text error. Live fundamentals tests skip on that signal, never fail.
- **`Literal` vs `Enum`.** Default to `Literal[...]` for closed sets of string tags that cross serialization boundaries (DB columns, JSON, vendor APIs). Use `StrEnum` when the set grows behavior, needs iteration, or named symbols read better (e.g. `Role`, `Mode`).
- Docs: plain, short English, one topic per page, no em dashes. `docs/api/*`, `docs/site/examples.html` and `docs/mcp.md` are generated.

## Known external limits

- EODHD free tier: prices only, 1-year window at most.
- EODHD paid plans: set `[ensure.plans] eodhd = "all_in_one"` (or `STONKS_EODHD_PLAN`) in local config, never in the shipped default. Measured costs per request: 1 for EOD, splits, dividends, symbol lists and calendars, 5 for intraday, news and sentiment, 10 for fundamentals, market cap, insiders and macro, 100 for a bulk day, 0 for `/user`. The daily counter resets at midnight UTC, HTTP 402 means it is used up.
- Treat any ticker-level vendor failure as a soft fail (log and continue); the run row records `tickers_ok` / `tickers_failed`.
- DuckDB 2.0 (`duckdb>=2.0.1,<3`). It allows one writing process per lake file; while `stonks serve` runs, other writers go through the API. The full backfill can run inside the app as a job (`app/backfill_job.py`, writes through the `lake_write` lane) so the app stays the only writer.
- DuckDB 2.0 streams `execute()` results: an unread result blocks `register`, `unregister` and `append` on that connection. Use `store/duck.py` (`registered`, `append_frame`, `finish_pending`). Never share one connection across threads; give each thread its own `con.cursor()`.
- A lake file DuckDB 2.0 creates (fresh `db init`, backups, lab snapshots) is storage version 2.0 and cannot be opened by 1.5. Existing 1.5 files stay readable by both.
