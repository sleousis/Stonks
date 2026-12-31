# Architecture

Stonks has four stages: ingest data, test strategies in the lab, keep the survivors in the registry, and run a daily tick that turns their signals into orders for each portfolio. The REST API, and through it the MCP server and web console, run on one service layer in `stonks.app`; business logic never lives in a transport.

## Overview

```mermaid
flowchart LR
  subgraph EXT[Outside]
    V[EODHD, Yahoo, DefiLlama]
    Q[EODHD websockets, IBKR quotes]
    BR[Interactive Brokers, Alpaca]
    AG[SnapTrade, Alpaca, IBKR connections]
    PUSH[Browsers, email, webhooks, Telegram]
    LLM[Local model server]
  end

  subgraph DATA[Data]
    ING[ingest: sources, quality, pipeline]
    LAKE[(lake.duckdb + Parquet bars)]
    STATE[(state.sqlite)]
    ART[(artifacts/)]
  end

  subgraph RESEARCH[Research]
    LAB[lab: tune, fit, survival suite]
    BT[backtest engine]
    REG[registry: shadow, active, retired]
  end

  subgraph PROD[Production]
    SCH[scheduling]
    TICK[production tick]
    PF[portfolio construction + risk rules]
    EX[execution: brokers, reconcile]
    NT[notify]
    CN[connections sync]
    LV[live: tickets, reconcile, stages]
  end

  subgraph INTRA[Intraday, runs when a portfolio needs it]
    STR[streaming: 1m bars]
    ENG[engine: decide on each bar close]
  end

  subgraph UI[Transports]
    CLI[stonks CLI]
    API[REST API]
    MCP[MCP server]
    WEB[web console]
    AS[assistant]
  end

  V --> ING --> LAKE
  Q --> STR --> LAKE
  STR --> ENG --> EX
  TICK --> LV --> EX
  AS --> MCP
  AS --> LLM
  LAKE --> LAB
  LAB --> BT
  LAB --> REG
  REG --> STATE
  REG --> ART
  SCH --> ING
  SCH --> TICK
  TICK --> PF --> EX --> BR
  EX --> STATE
  TICK --> NT --> PUSH
  AG --> CN --> STATE
  CLI --> LAB
  CLI --> TICK
  WEB --> API
  MCP --> API
  API --> LAB
  API --> TICK
```

The CLI opens the stores itself and reuses the services for lab and registry work. Its command modules share one bootstrap in `cli_common.py`: `shell_context` and `service` build the app context and migrate the stores, `call` turns a service refusal into a usage error (exit 2, no traceback), and `parse_day`, `require_day` and `split_csv` parse option values. `stonks chat` and `stonks ask` are clients of the running app (`terminal/`, with `prompt_toolkit` in one module). The console and MCP always go through the API. The assistant calls the in-process MCP tools as the signed-in user. The intraday engine runs in its own process.

## Building blocks

| Package | Job |
|---|---|
| `core` | Types (`Bar`, `Order`, `Fill`, `Portfolio`), intervals, parameter specs, protocols, instruments, the `Clock` seam, stream events and plugin discovery. No dependencies. |
| `ingest` | `DataSource` adapters (`eodhd`, `yahoo`, `defillama`), IBKR's short stock files (`ibkr_borrow`), bar quality checks and quarantine, idempotent upserts, on-demand fetching of missing bars (`ensure.py`). |
| `streaming` | Live quotes into 1-minute bars behind the `StreamingSource` seam (EODHD websockets, IBKR quotes, replay), recordings, reconnect and gap backfill. Off by default. See [intraday](design/intraday.md). |
| `raw_trades` | Raw trades and quotes of at most 20 chosen tickers in Parquet day folders with a day and a size limit, past trades fetched from the vendor, bars of seconds for charts. Off by default. See [raw trades](raw-trades.md). |
| `engine` | The intraday event engine: event driver, decision step on each bar close, session rules, intraday router, crash recovery, monitoring, the replay after the close. Runs inside the app while a portfolio trades during the day, or in its own process. |
| `auth` | Sign-in, sessions, TOTP 2FA, recovery codes, API tokens and role permissions (`stonks users`). |
| `universes` | Stored universe definitions (list, exchange, rule, index) refreshed into point-in-time membership. See [universes](universes.md). |
| `screener` | Screens on price and fundamental metrics, point in time, behind a metric registry. A `rule` universe runs a screen at each rebalance. See [universes](universes.md#screener). |
| `calendars` | Earnings, dividend and economic calendars, the earnings check before the next open, and upcoming-event alerts. See [calendars](calendars.md). |
| `store` | `DuckDBLake` (market data) and `SqliteState` (everything that changes), migrations, the `BarStore` seam. |
| `features` | Optional indicator and scoring helpers that strategies call. |
| `factors` | Factor registry and library, an expression language compiled to DuckDB SQL, cached panels, tear sheets and model datasets. See [factors](factors.md). |
| `strategies` | `BaseStrategy`, 40 example strategies (three of them intraday), 6 wrappers, the rule-based Studio strategy, and `flow/`, a strategy as a document of typed blocks (one module per block) that compiles to rules. |
| `portfolio` | Constructors and optimisers that turn signals into a target book, covariance and factor risk models, and the shared construction pipeline. |
| `lab`, `stats` | Tuning (grid, random, Optuna), survival tests, trial ledger, parallel pool, parameter heatmaps, signal research, statistics. |
| `lifecycle` | Model versions: scheduled retraining into candidates and governed swaps. See [model lifecycle](model-lifecycle.md). |
| `backtest` | Engine, simulated broker, fills, costs, trade ledger, metrics, benchmark, corporate actions, the intraday backtest, cost calibration. A strategy with `score_block` (`strategies/block.py`) is scored once per run instead of once per ticker and bar. |
| `registry` | Strategy status, artifacts on disk, the governance audit. |
| `production` | The tick, ranker, model books, risk rules, hooks, go-live gate, P&L, health, manual orders, and the live path (`live/`: tickets, submit window, reconcile checks, stages and gates, protective stops). |
| `execution` | Client ids, the simulated, Alpaca and IBKR brokers, reconciliation, drift, margin and borrow. |
| `accounts` | Users, roles, portfolios, subscriptions, ownership checks, audit log. |
| `signup` and `quotas` | Open sign-up (links, limits, captcha, leaked-password screen, account emails, cleanup) and per-person quotas. Consents, data export and erasure live in `accounts`. See [signup](signup.md). |
| `people` | The admin people portal: discovered health checks that say what keeps Stonks from working for a person. See [people portal](people.md). |
| `connections`, `security` | Broker account sync and trading for auto books. Encrypted credentials. |
| `insights` | Allocation, exposure, P&L and risk of any portfolio you own, and which strategies agree with each holding. |
| `notify`, `telegram`, `price_alerts` | Operator alerts and per-user notifications (Web Push, email, webhook, Telegram), the Telegram bot, price alerts. Categories, producers and delivery rules: [notifications.md](notifications.md). |
| `assistant` | The in-app AI assistant on a local model: the agentic chat (turns on the server, event log, queue, skills, attachments, widgets, suggested orders; [design](design/assistant-chat.md)), its safety gate and the AI research loop. |
| `terminal` | `stonks chat` and `stonks ask` ([in the terminal](assistant.md#in-the-terminal)): a client of the running app's chat routes. Reads the event stream, removes control codes, lays the answer out in lines. Only `prompt.py` knows `prompt_toolkit`. |
| `fx`, `tax` | FX conversion over the lake's rates, and yearly tax exports. See [tax](tax.md). |
| `options` | Options: pricing, chains, structures, strategies and risk, live orders at IBKR and the strategies that run each day on paper or with real money. Never in the tick. See [options](design/options.md). |
| `futures` | Futures for research and paper: a continuous series built forward, fills and rolls on dated contracts, sizing by full contract value with a 20% gap check. Nothing goes to a broker. See [futures](futures.md). |
| `scheduling`, `ops` | Built-in scheduler, metrics, dead-man checks; backup and restore. |
| `reporting` | Static HTML reports, tear sheets, factor tear sheets and factor attribution. |
| `app`, `api`, `mcp`, `web/` | Service layer, FastAPI server, MCP server, Angular console. |

## The seams

New behaviour plugs in behind a seam. Most are registries, so a new one is one new module.

Every registry finds its plugins through `core/discovery.py`. It imports the public modules of a package (names starting with `_` and the ones a registry names, such as `base`, are skipped). A class registry calls `discover_classes(package, Base, "id")` and gets every concrete subclass defined there, keyed by that attribute. A decorator registry calls `import_once(package)` so its decorators run once per process, thread safe, and the decorator stores the plugin with `register_into`. Two different plugins with one key raise `DuplicatePluginError`, which is both a `ValueError` and a `RuntimeError`. Three loaders keep their own loop on purpose: `app/catalog.py` logs and skips a user strategy module that fails to import, `ops/offsite/store.py` belongs to the backup block, and `platform_monitor/sources` ships alone beside the app and may import nothing outside its package.

| Seam | Where | Examples |
|---|---|---|
| `DataSource` | `ingest/sources/base.py` | eodhd, yahoo, defillama |
| `BarStore` | `store/bars.py` | DuckDB table, Parquet files |
| `UniverseProvider` | `universes/providers/` (registry) | list, exchange, rule, index |
| `IndexSource` | `universes/index_sources/` (registry) | eodhd, wikipedia_sp500, fja05680_sp500 |
| `Strategy` | `core/protocols.py`, `strategies/base.py` | 47 catalogued: 41 strategies and 6 wrappers |
| `Factor` | `factors/base.py`, `factors/library/` (registry) | alpha158, classic, fundamentals |
| `Tuner`, `Objective` | `lab/tuning/registry.py`, `lab/objectives.py` (registries, plus `stonks.tuners` and `stonks.objectives` entry points) | Tuners grid, random, optuna, prescreen. Objectives Sharpe, CAGR, final return, Sortino, Calmar, drawdown Sharpe, multi-metric, purged CV |
| `SurvivalTest` | `lab/survival/` (registry, plus `stonks.survival_tests` entry points) | 24 tests, presets `quick`, `standard`, `promotion` |
| `Forecaster` | `features/forecasters/` (registry) | random_walk, drift, ets, theta, chronos_bolt, chronos_2, timesfm_2_5, kronos_small, kronos_mini ([forecasting](forecasting.md)) |
| `PortfolioConstructor` | `portfolio/base.py` (registry) | single_winner, equal_weight_top_n, inverse_vol, vol_target, atr_parity, hrp, erc, mean_variance_costs |
| `RiskRule` | `production/rules/` (registry) | caps, position risk, portfolio vol, style exposure, drawdown scaling, liquidity, sector cap, max holding, circuit breaker, short rules, account rules, live safeguards, protective stops, option limits, intraday rules |
| `PostTickHook`, `TradeGate` | `production/hooks/` (registry) | position attribution, notification enqueue, quit rule, TCA, risk monitor, halts gate, runaway guard |
| `Broker` | `core/protocols.py`, `execution/brokers/` | simulated, alpaca, ibkr, etoro, crypto (one profile module per exchange, Kraken first) |
| `BrokerConnection` | `connections/base.py` | alpaca, snaptrade, ibkr, etoro, kraken, fake |
| `StreamingSource` | `streaming/base.py`, `streaming/sources/` (registry) | eodhd_ws, ibkr, replay, lake_bars |
| `ScreenMetric` | `screener/metrics/` (registry) | price, returns, volatility, valuation, quality |
| Event alert kind | `calendars/alert_kinds/` (registry) | earnings, ex-dividend, economic release |
| `ChatModel` | `assistant/model.py`, `assistant/ollama.py` | native Ollama, OpenAI-compatible client (vLLM, llama.cpp), scripted fake |
| Chat widget | `assistant/widgets/` (discovered) | price chart, run card, table, empty state |
| Notification channel | `notify/channels.py` | webpush, email, webhook, telegram |
| `PricingModel` | `options/pricing/` (registry) | Black-Scholes, Black-76, American approximations (QuantLib) |
| Option structure | `options/structures/` (registry) | covered call, cash-secured put, verticals, iron condor |
| `AssignmentModel` | `options/assignment.py` | early assignment before dividends and deep in the money |

### One instrument model

Every tradable thing has one description in `core/instruments.py`: an `InstrumentSpec` with its symbol, asset class, kind (spot, option, future), currency, exchange, tick size, lot size, multiplier and, for derivatives, the underlying, expiry, strike and right. A stock is a spot spec with multiplier 1 and no expiry. Brokers keep their own keys in `broker_ids` (for example the IBKR contract id), so an adapter can cache lookups without leaking its types. `InstrumentBook` resolves any symbol to its spec. The option view (`core/options.py`: intrinsic value, OCC symbol, split adjustment) converts to and from a spec.

Multi-leg orders are explicit: a `ComboOrder` in `core/combos.py` is a parent order whose legs fill as one unit, all or none. The options backtest fills them from quotes, and a broker with combo orders (IBKR) can map the parent onto one native order.

## The daily loop

```mermaid
flowchart TD
  S[Scheduler: session trigger after the close] --> I[Ingest prices: validate, quarantine, upsert]
  I --> T[Tick starts: reconcile open broker orders, apply splits and dividends]
  T --> SIG[Signal phase: score each active strategy once over the universe]
  SIG --> LOOP{For each book: one per portfolio}
  LOOP --> C[Construction: normalise signals, constructor, target book, orders]
  C --> R[Risk rules: caps, stale prices, cash buffer, halts]
  R --> B{Live book with tickets?}
  B -->|no| BR[Broker: simulated fill, Alpaca or IBKR submit]
  B -->|approve mode or submit window| TK[Order tickets, sent before the next open]
  BR --> REC[Reconcile and write orders, fills, snapshot, attribution]
  TK --> REC
  REC --> LOOP
  LOOP -->|all books done| MB[Model books: shadow strategies trade virtual portfolios]
  MB --> H[Tick hooks]
  H --> N[Outbox and delivery worker: Web Push, email, webhook, Telegram]
  T -.->|error, rejections| A[Operator alerts: log, store, webhook]
```

Key points:

- **One score per strategy.** The ranker scores each strategy once per tick. The same instance then decides for every book, so per-day state carries over.
- **Books.** `run_tick` loops over the books of a `TickPlan`, and each book soft-fails on its own. `load_tick_plan` builds one book per portfolio from its `paper`, `approve` and `auto` subscriptions (`[production] books_from_subscriptions = true`). `pf_default` follows every active strategy, because a promotion subscribes it.
- **Idempotent orders.** Client ids are `<as_of>:<strategy>:<ticker>:<side>` for `pf_default` and `<as_of>:<portfolio>:<strategy>:<ticker>:<side>` for others. A rerun for the same day skips orders already placed. At an external broker each order is written as `pending` before it is submitted.
- **Live books.** A book in `approve` mode, or any auto book with `[production.live] submit_in_window = true`, writes order tickets. The `live_submit` job sends the approved ones in a window before the open, after a reconcile check. See [operations](operations.md#live-trading).
- **Model books.** Shadow strategies run alone against virtual portfolios (`shadow_decisions`, `shadow_portfolio_snapshots`). They never touch real ledgers and are the evidence for promotion.
- **Hooks.** `portfolio` hooks run inside each book's transaction (position attribution, TCA, risk monitor). `tick` hooks run once at the end. `notification_enqueue` sends each notify subscription's signals through the notification router. A failing hook is logged and never loses the ledger.

## The intraday loop

Off by default (`[engine] enabled = false`). The engine runs in its own process between the `engine_start` and `engine_stop` jobs. A streaming source turns quotes into 1-minute bars. On each bar close the decision step builds orders per engine book through the same construction pipeline, and the intraday router sends day orders. Intraday P&L, the intraday risk rules and the `intraday_loss` halt run on the same bar closes. The intraday backtest runs the same driver and step on stored bars. See [intraday](design/intraday.md).

## Research flow

```mermaid
flowchart LR
  P[Preflight: data coverage] --> H[Record hypothesis and premortem]
  H --> TU[Tune on the train window]
  TU --> F[Fit best params]
  F --> SU[Survival suite on held-out data]
  SU --> V{All pass?}
  V -->|yes, --register| SH[Registry: shadow]
  V -->|no| X[Stop]
  SH --> G[Go-live gate: incubation checks]
  G -->|promote| AC[active]
```

Every trial is written to `lab_runs` and `lab_trials` as it finishes, through a run-scoped trial sink, so the deflated Sharpe and PBO know how many things were tried even after a cancel or a crash. A run with no recorded trial counts its budget, and runs left open by a dead process are reaped. Every status change writes a `status_changes` row. Promotion needs a passing go-live check or an override with a reason.

## Accounts and data ownership

Market facts and the strategy catalog are shared. Money, people and delivery belong to someone.

```mermaid
flowchart TD
  subgraph GLOBAL[Shared by everyone]
    LK[Lake: bars, statements, metadata, macro, TVL]
    ST[strategies, survival_reports, status_changes]
    LR[lab_runs, lab_trials, model books, tick_runs]
  end
  U[users: viewer, trader, admin, deputy] --> P[portfolios: simulated or broker]
  U --> SUB[subscriptions: notify, paper, approve, auto]
  SUB --> P
  SUB -.->|picks| ST
  P --> LED[orders, fills, snapshots, position_attribution]
  U --> CON[broker_connections, credentials, accounts]
  CON --> P
  U --> NOT[push_subscriptions, notification_prefs, outbox, deliveries]
  U --> AUD[audit_log]
```

- **Global:** the whole lake; `strategies`, `survival_reports`, `status_changes`, `lab_runs`, `lab_trials`, model books, `tick_runs`. `jobs` and `strategy_drafts` are global but carry an `owner_id`.
- **User:** `users`, `broker_connections`, `broker_credentials`, `push_subscriptions`, notification preferences and settings, outbox rows, `alerts.user_id`.
- **Portfolio:** `portfolios`, `subscriptions`, `orders`, `fills`, `portfolio_snapshots`, `position_attribution`, `broker_positions`, `broker_activities`.
- **Modes:** `notify` sends signals only, `paper` trades a simulated portfolio, `approve` decides and waits for a person to approve each order, `auto` trades a broker portfolio. Auto needs 20 completed paper days first. The tick trades one book per portfolio from these subscriptions.
- **Live stages:** a broker portfolio moves from `sim_paper` to `gateway_readonly` (connected, no orders), `broker_paper` (or `exchange_practice` at an exchange with no test account), `live_small` and `live_scale` only through a gate report or a logged override. See [live trading](design/live-trading.md).
- **Enforcement:** `accounts/scope.py` checks ownership and answers "not found" for other users' rows. Portfolio and subscription risk settings can only tighten the global policy.

Sign-in lives in `auth/`: passwords, sessions, mandatory TOTP 2FA with recovery codes, API tokens and the viewer, trader, admin and deputy roles (state migration 015, `stonks users`). Every API route checks a permission. `STONKS_API_TOKEN` is kept only as a legacy credential. See [security.md](security.md). Full design: [design/accounts-and-modes.md](design/accounts-and-modes.md).

## Stores and processes

| Store | File | Holds |
|---|---|---|
| Lake | `data/lake.duckdb` (+ `data/bars/` in Parquet mode) | Market data, quality quarantine, ingest runs. |
| State | `data/state.sqlite` (WAL) | Registry, ledgers, jobs, accounts, scheduler, notifications, connections. |
| Artifacts | `data/artifacts/<id>/` | `meta.json`, `params.json`, survival reports, fitted state. |

DuckDB allows one writer per file. While `stonks serve` runs, the scheduler (`api` backend) and MCP go through the API. So do CLI writes: `stonks ingest prices --tickers ...` and `stonks tick` hand their work to the app as a job when it holds the lake (with a personal token in `STONKS_CLI_TOKEN`), and any other command prints one sentence pointing at the console, the API or `--server`, never a DuckDB traceback. `STONKS_DATA_DIR` moves all three stores.

Stonks runs on DuckDB 2. A DuckDB 2 connection keeps the result of `execute()` open until it is read to the end, and while one is open it refuses `register`, `unregister` and `append`. So code never calls those directly: it uses `registered` and `append_frame` from `store/duck.py`, which finish the open result first. One connection also refuses calls from two threads at once, so give each thread its own `con.cursor()`.

A lake file written by DuckDB 1.5 keeps its 1.5 storage format when DuckDB 2 opens and writes it, so DuckDB 1.5 can still read it. A file DuckDB 2 creates (a new lake, a backup, a lab snapshot) uses the 2.0 format, which DuckDB 1.5 cannot open.

## Bar store: DuckDB table or Parquet

The lake reads and writes bars through the `BarStore` seam (`store/bars.py`):

- `DuckDBTableBarStore`: the `bars` table in the lake file. The default and what tests use.
- `ParquetBarStore`: files at `<lake dir>/bars/interval=<code>/ticker=<id>/year=<yyyy>/part-0.parquet`. Many processes can read while one writes. Path values are percent-encoded (`ES=F` becomes `ticker=ES%3DF`).

The `DuckDBLake` API is the same either way. On a Parquet lake the connection gets a temporary `bars` view over the files, so existing SQL keeps working. The view does not list the files when the lake opens: it is bound against one file and reads its file pattern from a session variable, so the glob is only expanded when a query runs. Listing millions of partition files on every open used to make app startup, and every lake open, take minutes. A query that reads the `bars` view still lists every file, so a read of known tickers goes through `lake.bars_for(tickers, interval)` or `lake.prices_for(tickers)` instead (`bars_relation` and `prices_relation` in `store/bars.py` for code that may get a test double). On Parquet these name only those tickers' series folders, and on the table they filter it. Keep the query's own ticker filter: the rows are the same either way. A process that cannot open the lake file can read bars with `open_bar_reader(<lake dir>/bars)`.

Writes stay safe: each upsert rewrites a partition to a temp file and swaps it in with `os.replace`; each `(interval, ticker)` has an OS lock under `bars/_locks/`; on Windows the swap retries for up to 60 s while a reader holds the file. The lake records its store in `lake_settings`, so every process agrees.

Summaries over the whole store (the coverage page, the last day with prices) read the bar series index instead of the view: lake tables `bar_series` (one row per ticker and interval) and `bar_partitions` (one per file) with first bar, last bar and row count (`store/bar_series.py`). The Parquet store tells a listener which partitions each write replaced, under the series lock, and the lake updates both tables from just those files when the call ends. A store with bars from before migration 027 is filled once by `bars_migrate --rebuild-index` ([operations](operations.md#bar-series-index)); until then summaries read the view. The table store needs no index.

Switch: set `[lake.bars] backend = "parquet"`, stop `stonks serve`, run `uv run python -m stonks.store.bars_migrate`. It copies every series, checks row counts and checksums, and only then switches. `--to duckdb` switches back.

## Cross-cutting rules

- **Config:** `config/default.toml`, overridden by environment variables. Secrets only in the environment.
- **Logging:** structlog JSON with `run_id` / `tick_id`.
- **Soft fails:** a bad ticker, book, hook or channel is logged and skipped; the run records it.
- **Idempotency:** upserts by primary key, orders by `client_id`, scheduled runs by `(job, run key)`, notifications by dedupe key.
- **Testing:** TDD, hermetic by default, live tests behind `STONKS_RUN_LIVE_TESTS=1`.
- **Routers:** each module in `api/routers/` declares `MOUNTS = (Mount(router, group),)` and is discovered (`api/mounts.py`), so a new domain edits no list. The group (`public`, `api`, `token`, `stream`, `metrics`) picks the auth dependency. A test fails when a route would hide behind another, so mount order never matters.
- **REST conventions:** one filter and sort syntax, 202 with `Location` for a started job, `ETag` with 304 on unchanged reads, `If-Match` with 412 on shared records (`api/etag.py`), and open enums. Written in `docs/api/rest.md` (Conventions).
- **Strict JSON:** every router is built with `route_class=SafeJSONRoute` (`api/safe_json.py`), so a NaN or Infinity in a result is `null`. A guard test fails on a router without it.
- **CSV exports:** every cell goes through `core/csv_cells.escape_formula`, so a spreadsheet never runs a cell as a formula.
- **Lists:** every record list answers a `Page` (`items`, `total`, `limit`, `offset`). Orders, fills, the audit log, jobs and lab runs also answer `next_cursor`: pass it back as `cursor` to read on, and rows added meanwhile never shift the page. Every paged query ends its sort in a unique key (`tests/unit/test_paged_sort_tiebreaker.py`).
- **Contract rules:** `tests/contract/` checks the whole OpenAPI spec: snake_case domain names, `as_of` echoed by reads that take it, and a currency next to money. `GET /api/market/bars` answers adjusted prices unless `adjusted=false`, and says which.
- **Breaking changes and deprecation:** CI runs `tools/openapi_diff.py` against the last release tag. A removed path, a removed or retyped field or a new required input needs a `### Breaking API changes` note in `CHANGELOG.md`. A new value of a response enum needs its name under `### New API values`. A deprecated route or field has a row in `app/deprecation.py` and answers with `Deprecation` and `Sunset` headers. It stays for at least one minor release.
- **Inventory:** `uv run python -m stonks.inventory` lists every REST route, MCP tool and CLI command with the permission it needs. It is built from the code, and a test fails when a tool calls a path that is not a route.

## More

- [Platform requirements](requirements/README.md): every numbered requirement per area, with priority, status and evidence, and the [open questions](requirements/open-questions.md)
- [Operations](operations.md), [deploy](deploy.md), [capacity](capacity.md), [runbooks](runbooks/)
- [Principles](principles.md), [strategies](strategies/README.md), [web console](ui.md), [universes and on-demand data](universes.md), [calendars and news](calendars.md), [factors](factors.md), [futures](futures.md), [model lifecycle](model-lifecycle.md), [ML toolkit](ml-toolkit.md), [tax](tax.md), [security](security.md), [sign-up and accounts](signup.md), [people portal](people.md)
- Designs: [accounts and modes](design/accounts-and-modes.md), [live trading](design/live-trading.md), [intraday](design/intraday.md), [short selling](design/shorting.md), [options](design/options.md), [whole shares and fees](design/whole-shares-and-fees.md), [DEGIRO](design/degiro.md), [crypto exchanges](design/crypto-exchanges.md), [visual strategy building](design/visual-studio.md) (planned), [better than the competitors](design/beyond-competitors.md) (planned), [a study of Vibe-Trading](design/vibe-trading-study.md)
- Block notes (history and details): [ingestion](blocks/01_ingestion.md), [storage](blocks/02_storage.md), [lab](blocks/03_strategy_lab.md), [registry](blocks/04_strategy_store.md), [tick](blocks/05_production_tick.md)
