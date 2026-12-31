# Intraday trading

Design for roadmap Phase 21. It takes Stonks from one decision a day to decisions on minute bars, with live prices, a live event engine, intraday strategies, and the risk and monitoring an always-on loop needs.

Status: all of Phase 21 is built (21.1, 21.2.1 to 21.2.5, 21.3.1 to 21.3.5). Live prices and the engine are on by default since LEAD7, and nothing trades during the day until a person sets up a portfolio (section 19). Section 13 shows how the engine process connects the pieces. Section 17 covers delayed quotes on paper accounts. The work packages are in section 18.

Owner decisions this page follows:

- Intraday comes after live daily trading is stable (Phase 19 stages).
- Research data stays EODHD (All-in-one). Live prices come from EODHD websockets and from Interactive Brokers.
- The broker is IBKR through the existing adapter. Alpaca stays off.
- Nothing trades during the day until a person sets up an intraday portfolio. A daily install sees no change (section 19).

Non-goals for this phase: tick-level strategies (sub-minute decisions), market making, options intraday, colocated or low-latency execution, and a second streaming vendor beyond EODHD and IBKR.

## 1. Goals

1. **One engine for research and live.** An intraday strategy decides on the close of a minute bar. The same code path decides in a replay of recorded data, in a backtest over lake bars, in paper and in live. Only the source of events and the broker change.
2. **Hermetic by default.** Every stream can be recorded to Parquet and replayed through the same interface. Tests replay recorded fixtures or talk to a fake websocket server on loopback.
3. **The lake stays the one store of prices.** Streamed ticks become 1m bars with the same columns as `bars`, written with idempotent upserts. A gap in the stream is backfilled from the REST intraday ingest.
4. **Safety first.** Per-minute loss limits, the kill switch and every halt act at the next event, not the next day. Stale data blocks new entries. Risk rules still only reduce exposure (P28, P40).
5. **Honest fills.** Intraday fills follow the same convention in the backtest and live (P21): a decision on a bar's close fills at the next bar, capped by that bar's volume (P20).

## 2. Where we start

| Piece | Today | Phase 21 adds |
|---|---|---|
| `Interval` (`core/interval.py`) | 1m to 5y, `is_intraday`, `visible_cutoff` | Nothing. Minute decisions already use the visibility rule (RS-03). |
| `Clock` (`core/clock.py`) | system, fixed and fake clocks | The replay source advances a `FakeClock` to each event, so the engine reads event time. |
| Intraday bars | `stonks ingest intraday`, `aggregate`, the `bars` table and the Parquet `BarStore` | Streamed 1m bars into the same store (21.1) |
| `DataSource` (`ingest/sources/base.py`) | REST pulls, `fetch_intraday_bars` | A separate `StreamingSource` seam for push data (21.1) |
| IBKR adapter (`execution/brokers/ibkr/`) | orders, executions, account, `QuoteSource` snapshots | A streaming source over its quotes (21.1), day orders during the session (21.2) |
| Order state machine (`execution/order_state.py`) | `pending` to `filled`, `unknown` after a timeout, `require_reconciled` | Reused as is by the intraday router (21.2) |
| Halts (`production/halts.py`) | kill switch, breakers, `operational`, `runaway`, `broker_drift` | An `intraday_loss` halt kind and a check on every event (21.3.2, built) |
| Scheduler | session, daily and interval triggers | Start the engine before the open and stop it after the close (21.2.5, built) |

## 3. The three work packages

### 21.1 Streaming data (built)

```mermaid
flowchart LR
  subgraph sources[StreamingSource registry]
    E[eodhd<br/>websocket feeds]
    I[ibkr<br/>QuoteSource polling]
    R[replay<br/>Parquet recording]
  end
  E --> RUN
  I --> RUN
  R --> RUN
  RUN[StreamRunner<br/>reconnect with backoff,<br/>gaps, health] --> BB[BarBuilder<br/>ticks to 1m bars]
  RUN --> REC[StreamRecorder<br/>Parquet chunks]
  RUN --> SUB[subscribers<br/>engine, price alerts]
  BB --> W[BarWriter<br/>idempotent upsert]
  W --> BS[(BarStore<br/>bars 1m)]
  RUN -- gap --> BF[REST backfill<br/>IngestPipeline.run_intraday_bars]
  BF --> BS
  REC -. replays as .-> R
```

- **Events** (`core/stream.py`): `TradeTick`, `QuoteTick`, `StreamBar` and `Heartbeat`, frozen and vendor neutral. Timestamps are UTC. Tickers use the lake's ids (`AAPL.US`).
- **`StreamingSource`** (`streaming/base.py`): `stream(tickers)` connects, subscribes and yields events until the connection ends. `close()` ends it from another thread. Sources yield a `Heartbeat` when idle, so the runner can check time without data. A disconnect raises `StreamDisconnectedError`. A refused login raises `StreamAuthError` and is never retried.
- **Registry** (`streaming/registry.py`): each source is one module in `streaming/sources/` with a class decorated by `@register_stream_source`. Nothing edits a list.
- **`eodhd`**: EODHD's websocket feeds, one connection per feed. `.US` tickers go to the `us` trade feed (and `us-quote` when quotes are on), `.CC` to `crypto` and `.FOREX` to `forex`. The `websockets` library is imported only in this module. The key comes from `EODHD_API_KEY`.
- **`ibkr`**: polls the IBKR adapter's `QuoteSource` (market data snapshots) every few seconds and yields a `QuoteTick` when a quote changes. No new vendor code: it reuses the adapter's contracts, errors and pacing, under its own API client id (`[brokers.ibkr] client_ids.stream`, 15).
- **`replay`**: plays a recording back through the same interface, as fast as possible or at a speed factor, and can drive a `FakeClock`.
- **`BarBuilder`**: ticks to 1m bars with the columns of `bars`. Trades set open, high, low, close and volume. Quote-only feeds (forex, IBKR snapshots) build bars from the last price or the mid, with volume 0. A bar closes when a later tick of its ticker arrives, or when the stream has passed its minute plus a grace period. How far the stream is comes from the events, not from the clock: after a pause (a slow write, a refill, a long decision) the clock is ahead of the ticks that wait in line, and closing on it would cut their bar short. A heartbeat, which a source sends only when no data waits, moves a silent stream on. A tick for a minute already closed is counted as late and dropped. `adj_close` equals `close`, like the REST intraday ingest.
- **`BarWriter`**: batches closed bars and upserts them into the `BarStore` (last write wins per `(ticker, timestamp, interval)`), so a replay, a backfill or a restart never duplicates a bar. A failed write keeps the bars and waits before the next try (`write_retry`, 5 seconds doubling to 60). A store that can block (the app's `lake_write` lane, which waits up to 30 seconds for its turn) sets `waits = True`, and the runner then writes and refills on a thread beside the tick loop, one at a time, so a held lane never holds up the ticks.
- **`StreamRecorder`**: writes every event, heartbeats included, to Parquet chunks under `<dir>/<day>/`. DuckDB writes the files, so no new Parquet library is needed.
- **`StreamRunner`**: the supervised loop. It reconnects with exponential backoff and jitter (reset once a connection delivers), never retries a refused login, and treats a silent stream during market hours as a disconnect. A source with several connections names its feeds (`by_feed`, `feed_of`), and `FeedWatch` (`streaming/silence.py`) judges each on its own calendar, so a live crypto feed never hides a dead US one. Only time spent waiting for the source counts as silence. A silent feed is reconnected, opens a gap for its own tickers until it delivers again, and shows by name in the health. If it stays silent, the next reconnects wait up to five times longer, since they drop the other feeds for a moment too. A gap (a disconnect, a silence, or the time since the open at startup) is backfilled through the REST intraday ingest `backfill_delay_seconds` after data flows again, so the vendor has finished the minute the stream came back in. The vendor's bars land after the stream's, and last write wins. A backfill that fails, or that misses some tickers, is asked again after `refill_retry` (2 minutes doubling to 15), all open gaps in one call and only for the tickers still missing, until `refill_retry_hours` (8) after the gap. A ticker the vendor answers no bars for is not asked again. A gap nobody could fill stays counted as open in the health. Subscribers (the engine of 21.2, price alerts) get every event and every closed bar. One that raises is counted, never allowed to stop the stream. Health (state, connects, events per kind, bars written, late ticks, silent feeds, gaps, open gaps, backfills, last error) renders as Prometheus families.
- **Settings**: `[streaming]` in `config/default.toml`, `enabled = false`. Operator entry point: `python -m stonks.streaming sources|run|record|replay`.

### 21.2 Live event engine (built)

The engine turns events into decisions and orders. It has one driver loop, shared by the backtest, replay, paper and live.

```mermaid
flowchart LR
  subgraph events[event sources]
    LS[live StreamingSource]
    RP[replay of a recording]
    LB[lake bars as StreamBar<br/>for the backtest]
  end
  LS --> DRV
  RP --> DRV
  LB --> DRV
  DRV[EventDriver<br/>clock, session rules] -->|bar close| DEC[decision step<br/>Strategy.decide on a PIT lake]
  DEC --> PIPE[portfolio.pipeline.build_orders<br/>risk rules, halts]
  PIPE --> RT[intraday router<br/>order state machine]
  RT --> SIM[SimulatedBroker<br/>next-bar fills]
  RT --> IB[IbkrBroker<br/>day orders]
  SIM --> LED[(orders, fills, marks)]
  IB --> LED
```

- **One replay driver.** `EventDriver` pulls events from any `StreamingSource`. The backtest's intraday path becomes a source too: `LakeBarSource` (`lake_bars`) reads lake bars and yields `StreamBar` events in time order. So the backtest and live share the loop, the session rules, the decision step and the router. Only fills differ (simulated or broker).
- **The Clock.** Every time read in the engine comes from a `Clock`. Live uses `SystemClock`. Replay and the backtest use a `FakeClock` the source advances to each event, so rules like "no entries in the last 10 minutes" behave the same in both.
- **Decisions** happen on a bar close, through the existing `Strategy.decide` with a `PointInTimeLake` clamped to the decision bar (`visible_cutoff`, P12). The step builds orders through `portfolio.pipeline.build_orders`, the one pipeline the tick and the backtest share.
- **The order state machine** (`execution/order_state.py`) is reused unchanged. Intraday orders move `pending`, `submitted`, `accepted`, `partially_filled`, `filled`, or end `cancelled`, `expired` or `rejected`. A submit with no answer is `unknown`, and nothing is sent for that ticker until reconciliation settles it. The engine runs `startup_reconcile` and `require_reconciled` before it trades after any restart.

### 21.3 Intraday strategies, risk and monitoring (built)

- **Strategies** (21.3.1, built): `intraday_orb`, `intraday_vwap_reversion` and `intraday_momentum` in `strategies/examples/`, each with a hypothesis card (P1). They read the regular session from the exchange calendar, decide on closed minute bars only and are flat before every close. The lab splits an intraday dataset by whole sessions, with an embargo of whole sessions (P9), and walk-forward folds count sessions. See `docs/strategies/intraday.md`.
- **Risk** (21.3.2, built): registered `RiskRule`s and halts for the intraday loop (section 6).
- **Live marks and P&L** (21.3.3, built): the latest mark per ticker, intraday P&L per book and strategy sleeve, and intraday risk snapshots every few minutes.
- **Monitoring** (21.3.4, built): stream and engine health on the metrics endpoint, a dead-man on bar closes, event-to-order latency, a live panel in the console, and alerts.
- **Intraday TCA** (21.3.5, built): shortfall against the next minute and the recorded quotes, and a proposed cost model for minute trading.

## 4. Session rules

- Sessions come from the exchange calendars (`scheduling/calendar.py`): holidays, early closes and crypto around the clock.
- The engine trades only in regular hours. Pre-market and after-hours ticks are stored as bars but never decided on. `outside_rth` stays `False`, as the IBKR adapter enforces.
- No new entries in the first N minutes (the open is noisy) and the last M minutes (settings per book). Closing orders are always allowed.
- Optional flatten before the close: a book with `flatten_at_close` closes every position M minutes before the close with marketable limits. A limit that did not fill or was refused is cancelled and sent again on the next bar at a fresh price, and in the last minute the flatten goes out at market.
- A trading halt (LULD pause, a stale ticker, no quote for too long) blocks new orders in that ticker until prices flow again.
- Early closes move every rule with the close.

## 5. Fills

| Where | Rule |
|---|---|
| Backtest and replay | A decision on the close of minute t fills at the open of minute t+1 (P21). A fill takes at most the participation cap of that minute's volume (P20). The rest stays working or expires, per order type. Limit and stop orders fill from the bar range, as `backtest/fills.py` does today. Recorded quotes add the half spread. |
| Paper | The simulated broker with the same rules, fed by the live stream. |
| Live | Marketable limit day orders at IBKR, collared by the price band (`price_band` rule), `tif = day`, never outside regular hours. Fills come from executions, as in Phase 19. |
| TCA | Decision price is the bar close. Arrival price is the next minute's open (section 16). The gap between backtest and live is recorded per order (P22). |

An intraday backtest can fill from stored trades and quotes where they exist, and states the share that did ([raw trades](../raw-trades.md)). Decisions stay on bars of a minute or longer.

## 6. Safety

Built in 21.3.2 and run by the engine process on every bar close (section 13). The four intraday rules are always on for an engine book, with the defaults of `engine/book_defaults.py` (REQ-LEAD-INTRA-3): nothing new is bought at 2% under the session's high, nothing at all is sent at 3%, buys are half size from 1%, a bar older than 180 seconds opens nothing, and 30 orders a minute or 300 a day are the most. A value under `[production.risk.rules.*]` takes the place of a default and cannot turn a rule off. Overrides only tighten. Engine books use `[production.risk]` tightened by the owner's, the portfolio's and each follow's limits, the same way the daily run builds a portfolio's book.

```mermaid
flowchart LR
  EV[event] --> CK[event_verdict<br/>halts in force]
  CK -->|all| STOP[nothing sent,<br/>cancel working on stop-all]
  CK --> RULES[apply_risk<br/>with ctx.intraday]
  RULES --> GATE[gate_event_orders<br/>buys: closes only]
  GATE --> RT[router]
  RULES -. loss breach .-> TL[trip_intraday_loss]
  RULES -. order burst .-> TR[trip_intraday_runaway]
  TL --> H[(risk_halts)]
  TR --> H
  H --> CK
```

- **What the rules read.** The engine puts an `IntradayContext` (`production/rules/_intraday.py`) on `RiskContext.intraday`: the event time, the session's equity marks, the latest bar time per ticker, the times of orders already sent, and whether the stream is stale. A daily book has none, and the intraday rules leave its orders alone. Nothing stamped after the event is read (P12).
- **Per-minute loss limit** (`intraday_loss_limit`). The loss is the fall from the highest mark in the last `window_minutes` to the current value. Past `max_loss` opening orders are dropped and `trip_intraday_loss` opens an `intraday_loss` halt (buys) for the portfolio. Past `hard_loss` the halt stops every new order (an open buys halt is escalated). With `flatten` the rule also closes every position at once, and the halt stays on buys so those closes get out. Clearing needs a reason, like every halt (P40, P41).
- **Intraday drawdown** (`intraday_drawdown`) from the day's high scales opening orders with a schedule and the same hysteresis as `drawdown_scaling` (P27).
- **Kill switch and halts** are checked on every event by `production/intraday_halts.py`: `event_verdict` reads the halts in force (global, the owner's, the portfolio's and its parent's), stops every order while the portfolio is paused or archived or its owner is disabled, and `gate_event_orders` keeps only closes under a buys halt and nothing under stop-all. `cancel_working` tells the engine to cancel working orders at the broker (`GlobalCanceller`) when a stop-all kill switch is on.
- **Stale data** (`intraday_stale_data`). No opening order when the latest bar of its ticker is older than `max_bar_age_seconds`, when it has no bar, or while the stream is stale or reconnecting. Exits still go out on the last known prices. The tight collar on those exits belongs to the router (21.2.3).
- **Runaway guard** (`intraday_order_rate`). A cap on orders per minute and per day per book. Closes use the room first and always go out. Opening orders over it are dropped, lowest score first, and `trip_intraday_runaway` opens a `runaway` halt, as `max_orders_per_run` does.
- **Day trading rule** (REQ-LEAD-INTRA-6). `accounts/rules/day_trading.py` picks the rule that holds for a margin account: the old count (`pattern_day_trader`), the intraday margin standard of 2026-06-04 (`intraday_margin`) or `none`. The owner records it on the account profile with the day the broker confirmed it. Without that the old count holds, and after the phase-in (2027-10-20) the new standard does. The account rule `pdt` and the engine's own check follow it, and a refusal names it.
- Every intraday rule only reduces exposure and never drops a closing order. Property tests (`tests/property/test_intraday_rules_properties.py`) cover it over random books, marks, bar times and sent orders.
- Migration 042 adds `intraday_loss` to the halt kinds. It rebuilds `risk_halts` with its rows, ids, counter, indexes and triggers, and `reconcile_reports` around it, because that table refers to the halts.

## 7. Testing

- Every stream can be recorded and replayed, so engine tests replay fixtures instead of calling vendors.
- `tests/fakes/eodhd_ws.py` is a scripted websocket server on loopback: login, subscribe, recorded messages, dropped connections and refused logins.
- The IBKR source is tested against a fake `QuoteSource` and against `FakeIbGateway`.
- Live contract tests (`tests/integration/live/test_eodhd_stream_live.py`) are marked `live` and need `STONKS_RUN_LIVE_TESTS=1` and `EODHD_API_KEY`.
- Parity: one recording through the backtest path and the engine's replay path gives the same orders and fills (`tests/unit/engine/test_process_parity.py`).
- The engine's connections (monitor, halts on every event, the loss and runaway halts, intraday P&L, the decision interval) are tested on a replayed session in `tests/unit/engine/test_process_wiring.py`.

## 8. What 21.1 built

- `core/stream.py`: the event types.
- `streaming/`: `base.py` (the seam and errors), `registry.py`, `sources/eodhd_ws.py`, `sources/ibkr.py`, `sources/replay.py`, `bars.py` (`BarBuilder`), `writer.py` (`BarWriter`), `recorder.py` (`StreamRecorder`, `read_recording`), `runner.py` (`StreamRunner`, `Backoff`, `PipelineBackfiller`), `health.py`, `settings.py`, `__main__.py`.
- `[streaming]` settings, on by default since LEAD7. A new `stream` role for the IBKR client ids (15, read only). `websockets` is a direct dependency, imported only in `sources/eodhd_ws.py`.
- No migration. Bars go to the existing `bars` store and recordings are Parquet files.
- Tests: unit tests per module, `tests/fakes/eodhd_ws.py` (the fake server), EODHD message fixtures in `tests/fixtures/streaming/` shaped after the vendor's documented messages, end to end runner tests (drop, reconnect, backfill, record and replay into the same bars), and a live contract test.
- The lake has one writer. `python -m stonks.streaming run` opens the lake itself, so it cannot run next to `stonks serve` on the DuckDB bar table. With `[streaming] run_in_app = true` (the default) the app runs the stream itself (`app/stream_host.py`), and every bar write, quarantine write and gap backfill goes through the app's `lake_write` lane (`streaming/lane.py`). A busy lane keeps the bars for the next flush. With `[engine] run_in_app = true` (the default) the app runs the engine too (`app/engine_host.py`), on the app's stream and a copy of the bars in memory (section 19), so no long job on the lane ever holds a bar close. An engine in its own process opens the lake, so it needs the Parquet bar store or its own lake beside `stonks serve`. An engine whose own bar write failed does not decide on that close, because its lake misses it. Only a flatten still goes out.
- Quality checks (`streaming/quality.py`): every flushed batch passes the ingest's `BarQualityChecker` (`[ingest.quality]`). Rejected bars go to `quarantined_bars` with no run id and source `stream:<source>`, and a stored bar the next batch shows to be a spike is moved there too. The gate keeps the newest clean bars per ticker as context for the spike rule. `[streaming] quality = false` turns it off.
- Limits: the runner subscribes at most `max_symbols` tickers (50 by default, the EODHD websocket limit) and logs the rest as `stream.symbols_refused`. A tick stamped more than `future_tolerance_seconds` ahead of the clock is dropped and counted in `future_ticks`. Minutes are UTC buckets, so they line up with the exchange open on both sides of a DST change.
- Recordings: a chunk never spans two UTC days, day folders older than `[streaming.record] retain_days` are removed, and a chunk that cannot be written (a full disk) stops the recording with an operator alert while the stream goes on.
- Status: `GET /api/stream/status` shows every caller the state and counts (symbols against the limit, future ticks, quarantined bars, recording state). Only an admin sees the subscribed tickers, since the list can reveal other people's holdings. `app_stream` is the stream inside the app.
- Benchmark: `uv run python -m tools.stream_bench` replays 2,000 ticks a second over 500 tickers through the runner and reports throughput and the delay of each 1m bar after its minute ends (target 2 s at p95). A miss warns and never blocks (ADV12).
- The `engine_start` job starts the runner inside the engine process (21.2.5), and the stream health reaches the API metrics endpoint through the engine status row (21.3.4, section 15).

## 9. The event driver (21.2.1)

```mermaid
flowchart LR
  SRC[any StreamingSource<br/>live, replay, lake_bars] --> BB[BarBuilder<br/>ticks to bars]
  BB --> P[pending closes<br/>grouped by close time]
  P -->|close + settle passed| BC[BarClose<br/>bars sorted by ticker]
  BC --> H1[handler, priority -10<br/>gates such as sessions]
  BC --> H2[handler, priority 0<br/>decision step]
```

- **`engine/driver.py`**: `EventDriver(source, clock=..., interval=1m, settle=...)`.
  - `run(tickers)` pulls the source until it ends or `stop()` is called. `on_event(event)` is public, so the driver can also be a `StreamRunner` subscriber.
  - Every event goes through a `BarBuilder`. Ticks become bars, and a bar a source delivered passes through.
  - Bars that close at the same moment make one `BarClose` (`at`, `interval`, `bars` sorted by ticker, `sequence`). It is dispatched once `at + settle` has passed (settle is the builder's grace, 2 seconds by default), so a slow ticker's bar for the same minute is still in it.
  - A bar that closes at or before a moment already dispatched is late. It is dropped and counted.
  - With a `FakeClock` the driver owns time. Event time moves the clock forward, never back. During a dispatch the clock reads `at + settle`, the moment a live run decides at. With any other clock (live) the driver only reads it, and bars still close and dispatch on event time, never past the clock, so a slow handler never leaves the next decision with half a minute of ticks.
  - A finite source closes and dispatches every bar at its end. A live stream that ends or is stopped keeps the bar in progress, also when its minute is over on the clock but its ticks still wait in line. A disconnect propagates and keeps pending closes, so the next `run` carries on.
- **The handler interface.** A handler is an object with `on_bar_close(event: BarClose)` (the `BarCloseHandler` protocol) or a plain callable. `register(handler, name=..., priority=0)` returns its unique name. Handlers run by `priority` (lower first), then registration order. Gates such as the session rules (21.2.4) register with a negative priority and the decision step (21.2.2) at 0. A handler that raises is logged and counted in `DriverStats.handler_errors` by name, and the others still run.
- **`streaming/sources/lake_bars.py`**: `LakeBarSource(reader, start=, end=, interval=1m, clock=, chunk=1 day)`, registered as `lake_bars`. It reads the lake (anything with `get_bars`, such as `DuckDBLake`) one chunk at a time and yields `StreamBar` events by time, then ticker. A bar is yielded only once closed: the `FakeClock` is set to its close first, and a bar that closes after `end` is never read (P12). Rows that are not sound bars are skipped and counted. It has no settings, so the backtest builds it in code.
- **Tests**: `tests/unit/engine/test_driver.py` (grouping, the clock at dispatch, ticks through the builder, the same input giving the same event sequence in any arrival order, handler order, a raising handler isolated and counted, late bars, live mode, stop and disconnect, and lake bars giving the same events as the same bars fed directly) and `tests/unit/streaming/test_lake_bars.py` (order, point in time, chunked reads, bad rows, a real lake).
- No migration, no settings, no CLI. `engine/__init__.py` imports nothing.

## 10. The decision step (21.2.2)

```mermaid
flowchart LR
  LB[LakeBarSource] --> DRV[EventDriver]
  DRV -->|bar close| F[fills handler<br/>priority -10<br/>next bar open, marks, equity]
  DRV -->|bar close| ST[DecisionStep<br/>priority 0]
  ST --> PIT[PointInTimeLake<br/>bars closed by the event]
  ST --> BO[build_orders per book]
  BO --> G[session gate<br/>and flatten]
  G -->|StepDecision| F
```

- **`engine/step.py`**: `DecisionStep(strategies, books, lake, universe=, portfolio=, on_decision=)`, a driver handler named `decision_step`.
  - On each bar close it updates the marks (last close per ticker, carried forward) and opens a `PointInTimeLake` for the bar that just closed, with the driver's interval as the decision interval. A strategy sees only bars closed by the event time (P12).
  - Strategies get `as_of` = the start of the decision bar in naive UTC, the same value the bar backtester passes. Session rules and `Order.decided_at` use the bar close in aware UTC.
  - Every strategy scores every universe ticker once per bar (`estimate_return`), shared by all books. A book that cannot short drops negative scores.
  - Per book (`StepBook`: construction, risk policy, strategy weights, `allow_short`, session rules) it runs `portfolio.pipeline.build_orders`. Client ids are `[<portfolio_id>:]<strategy>:<bar start>:<ticker>:<side>`, the bar backtester's format. Orders carry `portfolio_id`, `decided_at` and `decision_price`.
  - A book with `sessions` (a `SessionRules`) is gated by `gate_orders` and gets `flatten_orders` in the flatten window, which replace other orders for those tickers. A book without session rules is not gated (research parity).
  - `stale_after` blocks opening orders on a ticker without a recent bar. `fresh_reads` opens a new point-in-time session per bar, for a live lake that grows. `record_fill` tells the step who filled a holding, so its owner can exit it when nothing is picked.
  - With a risk policy, the rules get a `RiskContext` whose `intraday` comes from the engine (section 13). Every order carries the decision bar in `decision_context.interval`, which intraday TCA selects orders by.
  - The result is one `StepDecision` per book (orders, dropped orders with the reason, flattened tickers, the pipeline result), handed to `on_decision`.
- **`backtest/intraday.py`**: `IntradayBacktester(strategies, broker, lake, IntradayBacktestConfig(...))`.
  - `LakeBarSource` with a `FakeClock`, the `EventDriver`, a fills handler at priority -10 and the `DecisionStep` at 0. It is the loop a live run uses. Only the fills differ.
  - The fills handler fills orders queued on the previous close at this bar's opens (P21), carries deferred remainders as `<root>~<n>`, accrues financing, marks at the closes and records equity. A new decision replaces what is still queued. This was the bar backtester's convention. The bar backtester now keeps an order whose ticker has had no bar since its decision (a mixed-calendar universe), and the intraday loop does not do that yet.
  - The report is `compute_report` over the same equity points, so Sharpe and the other metrics match too.
- **Tests**: `tests/unit/engine/test_step.py` (the view stops at the closed bar, one scoring per bar for all books, client ids and decision fields, carried marks, opening edge, halts, flatten, the closing bar, exit owners from fills, a constructor book, shorts dropped, stale tickers) and `tests/unit/engine/test_intraday_backtest.py` (fills, equity curve and Sharpe equal to `Backtester` on the same minute bars for `single_winner` and `equal_weight_top_n`, one decision per bar close, no look-ahead, changing later bars leaves earlier fills alone, two runs and shuffled lake rows give the same fills, next-bar fills, session edges and flatten). The helper `tests/unit/engine/minute_lake.py` builds minute bars on real NYSE sessions and a toy minute momentum strategy.
- No migration, no settings, no CLI.
- Corporate actions, point-in-time membership and short books work in the intraday backtest as in the bar backtester, with the same helpers (`backtest/corporate_actions.py`, `backtest/membership.py`). The bars stay raw across a split, as in the bar backtester at a minute interval.
- Not yet: delisting settlement and lagged market statistics for fills in the intraday backtest (the bar backtester keeps them). The router of 21.2.3 replaces the fills handler in the engine process.

## 11. The intraday router (21.2.3)

The router is the only part of the engine that talks to a broker. One router serves one book: one portfolio and its broker.

```mermaid
flowchart LR
  STEP[decision step<br/>engine/step.py] -- orders --> RT[IntradayRouter.route]
  RT -- acks --> STEP
  RT --> SM[(orders<br/>state machine)]
  RT --> SIM[IntradaySimBroker]
  RT --> IB[IbkrBroker<br/>intraday=True]
  EV[bar close] --> ONB[IntradayRouter.on_bar_close]
  ONB -->|next-bar fills| SIM
  ONB --> REC[reconcile_orders<br/>executions and order state]
  REC --> SM
```

**The interface the step calls.** `route(orders) -> tuple[RouteAck, ...]` (`engine/router.py`, the `OrderRouter` protocol). One ack per order, in order. `route` never raises for one order and never fills. An ack has the client id, the ticker, a status and the order's state in the ledger:

| Status | Meaning |
|---|---|
| `sent` | At the broker now. |
| `known` | The client id was routed before. Nothing is sent again. |
| `rejected` | Refused by the router (not a day order) or by the broker. |
| `unknown` | Sent with no answer. Reconciliation settles it by client id. |
| `held` | Not sent: the router is not started, or the ticker waits for reconciliation. |

`ack.accepted` is true for `sent` and `known`. Fills never come back in an ack. They reach the ledger on a later event.

**Start.** `start()` runs `startup_reconcile` and `require_reconciled`. Until it passes, every order is `held`.

**The state machine.** Each order is committed `pending`, sent, then `submitted`, then synced by client id (`accepted` once the broker lists it). A rejection ends it `rejected`. A submit with no answer is `unknown`, and nothing more is sent for that ticker until reconciliation settles it. Other tickers keep trading. A missing `decided_at` is set to the clock.

**A book at a real broker.** The step sees only what the book's own fills bought (`production.ownership.managed_view`), never the owner's shares or another book's in the same account. A ticker with an order of the book still working at the broker gets no new order until that one settles, so the next bar never stacks a second order on the first. The simulated broker keeps the backtest's model.

**Day orders.** Every order goes out as a day order (`as_day_order`). No time in force means `day`, `ioc` stays, and `opg` or `gtc` are refused, since an intraday book ends with the session. `IbkrBroker(intraday=True)` checks the same rule again in `to_ib_order(intraday=True)`, so a day order is sent even though the daily default is the opening auction.

**Per event.** Register the router on the driver at `ROUTER_PRIORITY` (-10), before the step. On each bar close it first lets the simulated broker fill its working orders against the new bars, then reconciles the book's open orders through `execution.reconcile.reconcile_orders`. Both brokers report executions and order state, so the execution path books one fill per execution id, with its fee, and a repeat books nothing. With no open order the reconcile is skipped.

**The simulated intraday broker** (`engine/sim_broker.py`) behaves like a live broker:

- `place_order` never fills. The order waits for the next bar of its ticker. A bar that began before the decision bar closed is never used (P21).
- Each bar close runs every working order through `MinuteFillModel`. Cash, margin, short rules and the cost model come from a wrapped `SimulatedBroker`, and the cost model's fee is the execution's commission.
- The session of a bar comes from the ticker's exchange calendar (`calendar_session_key`). A day order whose next bar is in a later session expires. `expire_open()` ends every working order at the close.
- `on_quote` keeps the last few bars of recorded quotes per ticker. The fill uses the last quote from before the fill bar's open, even when later quotes arrived while that bar formed.

**Minute fills** (`backtest/fills.py`, `MinuteFillModel` and `MinuteFillSettings`). The daily `BarFillModel` is unchanged. The minute model uses it for order types and the participation cap, then adds:

- the participation cap of the minute's volume, 10% by default (P20). A zero volume minute fills nothing and the order keeps working. `ioc` never carries,
- a gap guard in bars (`max_gap_bars`, 5 by default), not calendar days,
- day orders that expire in a new session,
- the half spread of a recorded quote: a buy pays half the spread above the open, a sell half below, never past a limit. Without a quote nothing is added. With recorded quotes, set the cost model's class half spread to zero, or the spread is paid twice.

`BarQuote` gains four optional fields (`bid`, `ask`, `gap_bars`, `new_session`) that the daily model ignores.

**Price band** (`engine/price_collar.py`, REQ-ADV-ROUTER-7). Just before an order is sent, the router runs it through the `price_band` risk rule with the settings the daily trading run uses. The reference is the last bar close, so the tighter `delayed_band_pct` (1%) applies. A market order leaves as a limit and a limit is only tightened. An opening order that the rule refuses, or that it could not check, is rejected. A closing order always goes out. A flatten order goes as the session built it: its own 25 bps collar, or a market order in the last minute so the book is flat at the close. The IBKR collar stays behind it. A book with no risk policy (a replay for research) has no band.

Not yet: the notional and share caps do not act in the engine. The engine process checks the halts before it routes (section 13) and sends flatten orders through the router. Each flatten attempt has its own client id: the day's id first, then `<id>.r2`, `<id>.r3` and so on. The router cancels a working attempt and sends the next one only once the broker confirms the cancel, less any shares that filled meanwhile (`IntradayRouter.flatten_attempt`).

## 12. Session rules (21.2.4)

`engine/sessions.py` holds the session rules as pure functions. It imports nothing from the driver, so the event driver, the intraday backtest and replay all call the same code.

- `session_state(at, ticker, calendar=..., rules=..., halts=...)` returns a `SessionState`: the phase, the session, the halt if any, and `can_open`, `can_close`, `must_flatten`, `reason` and `minutes_to_close`.
- Phases, first match wins:

| Phase | When | Entries | Exits |
|---|---|---|---|
| `closed` | outside regular hours, holidays, unknown calendar | no | no |
| `halted` | the ticker has an active trading halt | no | no |
| `flatten` | last `flatten_minutes`, only with `flatten_at_close` | no | yes, and close everything |
| `closing` | last `entry_cutoff_minutes` | no | yes |
| `opening` | first `entry_delay_minutes` | no | yes |
| `regular` | the rest of the session | yes | yes |

- `SessionRules` is a frozen pydantic model: `entry_delay_minutes` (5), `entry_cutoff_minutes` (10), `flatten_at_close` (off), `flatten_minutes` (5) and `flatten_market_minutes` (1, the last minutes in which the flatten goes out at market). Zero minutes turns an edge off. Each engine book carries its own (`[[engine.books]] sessions`).
- Sessions come from `scheduling/calendar.py`. The edges are measured from each session's own open and close in UTC, so early closes and DST need no special case. A 24/7 calendar has no edges.
- Trading halts are data. `TradingHalt(ticker, start, end, reason)` with reason `luld`, `exchange`, `regulatory`, `news`, `stale` or `other`, and `end = None` while it lasts. `HaltTable` is an immutable value with `active`, `add` and `resume`. A halted ticker gets no orders at all, exits included, because the exchange would not take them.
- `SessionRulebook(rules, halts=...)` picks the calendar per ticker (by asset class, else by exchange suffix) and caches sessions per day. A ticker with no known calendar is `closed`.
- `gate_orders(orders, positions, state_for)` classifies orders against positions (`execution.orders.classify_all`) and keeps what the session allows. An order that crosses zero is split, so its closing leg survives an entry block (P28).
- `flatten_orders(positions, state_for, prices=..., collar_bps=...)` builds closing day orders in the flatten window: marketable limits when a price is known, else market orders. Client ids use the session date and the strategy id `flatten`, so a repeat on the next bar does not double up.
- Tests (`tests/unit/test_engine_sessions.py`) cover every phase, the NYSE early close on 2026-11-27, the 2026-07-03 holiday, both 2026 DST changes, 24/7 crypto, halts with and without an end, and the order gate and flatten orders.
- Not yet: feeding trading halts from a live source (LULD messages). The stale data gate of 21.3.2 blocks entries on a stale ticker meanwhile.

## 13. The engine process (21.2.5)

`engine/process.py` runs the intraday books. Inside `stonks serve` it runs on a thread of the app (`app/engine_host.py`, section 19), otherwise in its own process. `[engine] enabled = false` keeps it off for the whole install.

```mermaid
flowchart LR
  SR[StreamRunner<br/>live] -->|every event| EP
  RP[recording or lake bars<br/>replay] -->|every event| EP
  EP[EngineProcess] --> DRV[EventDriver]
  DRV -->|bar close| H[engine handler]
  H --> W[write the bars<br/>live only]
  H --> R1[router: fills<br/>and reconcile]
  H --> PNL[IntradayPnlTracker<br/>marks, P&L]
  H --> RISK[marked value,<br/>loss halt, halts in force]
  H --> ST[DecisionStep<br/>rules with ctx.intraday,<br/>gates, flatten]
  ST --> G[runaway halt,<br/>gate_event_orders]
  G --> R2[router: route]
  R2 --> MON[EngineMonitor<br/>event to order]
  H --> CP[(engine_runs<br/>checkpoint)]
```

On each bar close the handler:

1. skips the close when a crashed run already handled it (the checkpoint),
2. writes the decision bars to the bar store in live mode, so the step reads them even before the runner's writer flushes,
3. lets each book's router fill simulated orders and reconcile,
4. tells the step about the new fills, so it knows who owns each holding,
5. books intraday P&L (`IntradayPnlTracker`, with `[production.intraday_pnl] enabled`),
6. marks each book (cash plus positions at the last closes), builds its `IntradayContext` (the session's marked values, the latest bar per ticker, the orders sent today, a stale stream), trips the `intraday_loss` halt on a breach (`trip_intraday_loss`) and reads the halts in force (`event_verdict`). A stop-all kill switch also cancels the book's working orders at the broker,
7. runs the decision step (signals, `build_orders` with `RiskContext.intraday`, so the intraday rules act, session gates, flatten orders),
8. trips the `runaway` halt when the order rate cap dropped an opening order (`trip_intraday_runaway`), then keeps only what the halts allow (`gate_event_orders`: closes only under a buys halt, nothing under stop-all),
9. routes each book's orders, times each sent order from its bar close for the monitor, and writes the checkpoint and heartbeat.

A failure in steps 5 and 6 is logged and the loop goes on. Halted orders, tripped halts and cancelled orders are counted in the run summary (`orders_halted`, `halts_tripped`, `orders_cancelled`).

**Monitor.** The process attaches an `EngineMonitor` (section 15) to its driver, with an `EngineStatusStore` on the state DB, the runner's stream health and `[streaming.monitor] publish_seconds`. It starts with the run and marks the row stopped at the end.

**Startup.** Before the first order the process:

- marks any run row left `running` as `crashed`. The engine lock proves no other engine is up. Each one gets a `crash` row in the engine history.
- refuses to start after the crash limit (see **Crash limit** below).
- rebuilds each simulated book from its starting cash and the ledger's fills, and ends its open orders, because they died with the old process.
- runs `startup_reconcile` and `require_reconciled` on every router. An order still `unknown` stops the start. Nothing is sent.

**Restart without re-sending.** Client ids are deterministic and the router never sends a client id already in the ledger, so a decision made again is `known`. A replay that resumes also skips every close up to the crashed run's checkpoint. A new simulated broker gets a new order id prefix, so its execution ids never repeat booked ones.

**Flatten.** A book with `flatten_at_close` gets closing orders from the step in the flatten window. They go through the router like any order. When the step fails on a bar, the engine still builds and sends the flatten orders.

**Stop.** A stop file in the control directory, a signal, the end of a replay, or the close plus `stop_after_close_minutes` ends the loop after the bar in hand. The run row in `engine_runs` then gets the last handled bar close as its checkpoint, and its summary and the log say who asked (`stopped_by`) and why (`stop_reason`). Every book is reconciled once more and its working orders end (`engine/session_end.py`):

- **After the close** every order the engine still has working is cancelled at the broker and marked `expired` or `cancelled` in the ledger, with a plain reason, so none carries into the next session. An order the broker does not answer for stays open, because a last fill may still come in. The next start asks again and ends orders decided before that session's open.
- **During the session** `[engine] on_stop_orders` decides for books at a real broker: `cancel` every working order, `cancel_openings` (the default, so closes go on working) or `keep`. A simulated book's orders live in the process and always end with it.
- Only orders the engine decided count. The daily run's orders, a person's orders and protective stops on the same portfolio are left alone.

**Refused orders.** When a broker refuses an engine order, `orders.status_reason` gets one plain sentence (`engine/order_words.py`), the raw text goes to the log, and the owner gets one notice per ticker, side and day.

**Day trading rule.** Under the old count, a book on a margin account worth less than `pdt_equity_threshold` (25,000 USD) is refused when an admin turns the engine on, in the `engine_start` job and at the start of the process (`check_day_trading` in `engine/book_checks.py`). A broker book's value comes from the broker, so that one is judged at the start of the process.

**Control files** live in `[engine] control_dir` (default `engine` next to the state DB): `engine.lock` (an OS lock the running process holds, dropped by the OS if it dies), `stop` (a stop request with who asked and why), `start` (who asked for the next start and why, read and removed by the process) and `engine.log`.

**Crash limit** (`engine/crash_guard.py`, REQ-ADV-PROC-9). When `crash_limit` runs (3) of the same mode crashed or failed within `crash_window_minutes` (10), a start:

- refuses to run (exit code 5), so the scheduler or a supervisor cannot bring it back in a loop. `engine_start` skips with `crash_limit` too;
- opens a portfolio `operational` halt (all new orders) on every engine book. It stays until a person clears it;
- alerts the admins once, when the halts are new;
- writes a `crash_limit` row to the engine history.

**Console and API control** (`app/engine_control.py`, REQ-ADV-PROC-7). An admin (`operations.run`) starts and stops the engine from Intraday engine > Engine control or the API: `GET /api/stream/engine`, `POST /api/stream/engine/start`, `POST /api/stream/engine/stop`. Each needs a reason. A start goes through the same launcher as `engine_start` and is refused while the engine is off, has no books, already runs, on a closed day, or after the crash limit. Both write the audit log and the engine history with the person.

**History** (`engine/history.py`, SQLite migration 107, REQ-ADV-IMON-12). `engine_events` is append-only. It holds one row per `start`, `stop`, `start_request`, `stop_request`, `crash`, `crash_limit`, `flatten` and `halt`, each with the time, the actor and the reason. The process writes the start (with the person from the `start` file), the stop (with the person from the `stop` file, or the engine for the close), each flatten and each halt it trips. The API, the CLI and the scheduler write the requests. Stopping one engine book writes a `halt` row with the person. Admins read it with `GET /api/stream/engine/history` and in the console.

**Scheduler jobs.** `engine_start` (open minus 15 minutes) starts the engine on a thread of the app when the app's host is there, else `python -m stonks.engine run` in the background, with no console window on Windows (`CREATE_NO_WINDOW`). It skips while live prices are off (`live_prices_off`) and while no portfolio has a book. `engine_stop` (close plus 10 minutes) writes the stop file and waits `stop_timeout_seconds`. Both work the same on the `api`, `in_process` and `local` backends, since they only touch the control files. Both skip while the engine is off, `engine_start` also on closed days and while an engine runs.

**Entry point.** `python -m stonks.engine run [--session D]`, `replay PATH [--session D --speed S --write-bars --state F]`, `status` and `stop [--timeout S]`.

**Replays use scratch state** (`engine/replay_state.py`). A replay trades the real portfolio ids of `[[engine.books]]`, so it never runs on the live state DB. It copies it (SQLite online backup) to `engine_replays/<session>-<time>/state.sqlite` beside it and writes orders, fills, snapshots, intraday P&L, run rows and halts there. Its lock and stop files sit in that folder too, so a replay never blocks the live engine. `--state F` reuses a scratch DB, for example to resume a crashed replay. The live state DB is refused. The lake opens read only unless `--write-bars` is set. The JSON summary names the scratch DB under `state`. `status` and `stop` speak about the live engine only.

**Settings** (`engine/settings.py`, `[engine]`): `enabled`, `interval`, `calendar`, `source`, `universe`, `stale_after_seconds`, `threshold`, `control_dir`, the job times, and `[[engine.books]]` with `id`, `portfolio_id`, `strategies` (registry ids or catalog names), `broker` (`simulated` or `ibkr`), `initial_cash`, `construction` and `sessions`.

**Migrations.** SQLite 041 adds `engine_runs` (status, heartbeat, checkpoint, counts, the run it recovered from). SQLite 107 adds `engine_events` and `orders.strategy_owner`.

**Backups and restores** (REQ-ADV-PROC-11). A backup copies the whole state DB and lake, so the engine's runs, status, history, orders and fills and the option tables come back with it (`ops/restore.py` names them in `ENGINE_TABLES` and `OPTION_TABLES`). A restore refuses to start while the engine runs on the live data or on the target.

**Parity.** `tests/unit/engine/test_process_parity.py` plays one recorded minute stream through the replay path and checks it gives the same orders and fills as the intraday backtest, with and without flatten.

**Limits.**

- The separate process opens the lake itself, like `python -m stonks.streaming run`, so it cannot run beside `stonks serve` on a DuckDB lake bar table. With `[engine] run_in_app` (the default) the engine runs inside the app instead (REQ-ADV-STREAM-13). The scheduler's `engine_start` and the console's start then begin the session on a thread of the app, under the same engine lock and control files. A scheduler outside the app fails the start with reason `not_in_app`, and `python -m stonks.engine run` refuses, so a second lake writer never opens. The app's stop ends the session.
- `orders.strategy_id` references the registry, so a catalog strategy or a flatten order is stored without one. Its owner goes to `orders.strategy_owner` in the same transaction as the order row (REQ-ADV-PROC-8), and `ledger_fills` reads either. A restart learns who holds each position from the ledger alone.
- A replay trades simulated books only.

## 14. Live marks and P&L (21.3.3)

```mermaid
flowchart LR
  RUN[StreamRunner] -- every event --> MB[MarkBook<br/>latest mark per ticker]
  DRV[EventDriver] -- bar close --> TR[IntradayPnlTracker]
  TR --> MB
  ST[(portfolio_snapshots<br/>position_attribution<br/>orders, fills)] --> TR
  TR -- every 5 minutes --> IS[(intraday_snapshots)]
  IS --> SVC[IntradayPnlService] --> API[GET /api/risk/intraday] --> MCP[list_intraday_snapshots]
```

- `production/intraday_pnl.py`:
  - `MarkBook`: the latest mark per ticker. A runner subscriber (call it with any event) and a driver handler. A trade sets the mark, a live quote its last trade or mid, a bar its close at the bar's end. A delayed quote and an older event never move it.
  - `PositionLedger`: one day of one book at average cost. Start positions are priced at the prior close (`lake_reference_prices` reads the lake), or at their first mark when there is none. A fill that reduces a position realises P&L, one that goes through zero opens the rest at the fill price. `realised + unrealised - fees` equals the change in value.
  - `IntradayPnlTracker`: a driver handler. On each bar close it marks the bars, books the day's fills whose time has come (so a replay never sees a later fill early, P12), and moves each book's high-water P&L. Every `snapshot_minutes` (5) and on `finish` it stores one row per book. A book is the whole portfolio or a strategy's sleeve (start positions from `position_attribution`, fills of the strategy's orders). The day's high is read back after a restart. A book at a real broker (`managed`, set by the engine) uses the managed view the daily tick uses: its start positions are only what its own fills explain, and the owner's manual fills are left out, so the owner's own shares never move its P&L. The cash stays the account's, as in the tick.
  - `IntradayPnlSettings` (`production/intraday_pnl_settings.py`: `enabled`, `snapshot_minutes`, `stale_mark_seconds`), mounted as `[production.intraday_pnl]`, off by default.
- SQLite migration 043: `intraday_snapshots`, one row per book and moment, unique on `(portfolio_id, strategy_id, at)`.
- `app/intraday_pnl.py` (`IntradayPnlService`), `GET /api/risk/intraday` (`data.read`, scoped to your portfolios, paged, `day`, `strategy_id`, `all_books`) and the MCP tool `list_intraday_snapshots`.
- Tests: the ledger math, and replays of recorded streams through the `replay` source and the driver (marks, fills in time, snapshots every five minutes, the high-water mark, restart, stale marks).
- The engine process builds the tracker for its books' portfolios when `[production.intraday_pnl] enabled` and calls it after each bar's fills. The Live page shows each portfolio's latest row.
- The trading day is the UTC date of the bar close, which fits US and European sessions.

## 15. Monitoring (21.3.4)

The engine runs in its own process, so the API cannot read its memory. It writes a status row, and everything else reads that row.

```mermaid
flowchart LR
  DRV[EventDriver] -->|first handler| MON[EngineMonitor<br/>dispatch lag,<br/>event to order]
  RUN[StreamRunner health] --> MON
  MON -->|every publish_seconds| ROW[(engine_status<br/>SQLite 044)]
  ROW --> MET[GET /metrics<br/>stream and engine families]
  ROW --> API[GET /api/stream/status<br/>console Intraday engine, MCP]
  ROW --> DOG[scheduler watchdog<br/>engine dead-man]
  DOG -->|silent in market hours| NOT[Notifier<br/>one alert per stretch]
```

- **`EngineMonitor`** (`engine/monitor.py`) registers two driver handlers. `monitor.dispatch` runs first on every bar close and records the dispatch lag, the clock time past the close plus settle (zero in a replay, by construction). `monitor.publish` runs last and writes the row, at most every `publish_seconds`. `record_order(event)` records event to order latency, from the dispatch of that bar close to the order. The engine process calls it for each order the router sent. A failed write is logged and never reaches the engine.
- **Latency** lives in `LatencyHistogram`: fixed buckets from 10 ms to 60 s that render as Prometheus histograms. The console shows upper estimates of the median and the 95th percentile.
- **`engine_status`** (`engine/status.py`): one row per engine with its calendar, state, start, last update, stop, last dispatch and a JSON snapshot (stream health, driver counters, histograms). A row not updated for `stale_after_seconds` belongs to an engine that is not live, so its stream reports down too. `GET /api/stream/status` turns the row, the engine lock and the latest run into one `engine_state`: `off`, `not_started`, `starting`, `live`, `stale` (the process still holds the lock), `crashed` (it does not, or the run failed) or `closed`, with a plain `engine_note`.
- **Metrics**: `engine_metric_families` renders the stream families of 21.1 plus the last event age, and the engine families (up, last dispatch age, bar closes, late bars, handler errors, both histograms), merged so each name appears once. `GET /metrics` appends them.
- **Dead-man** (`engine/deadman.py`): no bar close for `deadman_minutes` while the engine's market is open alerts the operator. It runs inside the scheduler's `DeadlineWatchdog` as an extra check and deduplicates in `scheduler_deadline_alerts`, like a missed deadline.
- **Status route**: `GET /api/stream/status` (`data.read`) adds live or not, market open, the dead-man state and scrubbed stream errors. Its `intraday_pnl` part says whether intraday P&L rows are kept (21.3.3). The console's Intraday engine page then reads each of your portfolios' latest row from `GET /api/risk/intraday`.
- **Decision budget** (REQ-ADV-ENGINE-13): the process times every book's decision step on each bar close with a wall clock and hands it to `EngineMonitor.record_decision`. Past `[engine] decision_budget_seconds` (5 s) the breach is logged (`engine.decision_budget_breached`) and counted. The histogram and the count go to the status row, the status route (`decision_step`, `decision_budget_breaches`) and `/metrics` (`stonks_engine_decision_step_seconds`, `stonks_engine_decision_budget_breaches_total`). A breach never stops the engine. The owner accepted the home PC as the target, so the budget warns and never blocks (2026-12-06).
- **Settings**: `[streaming.monitor]` with `deadman_minutes` (5), `stale_after_seconds` (120) and `publish_seconds` (15).

## 16. Intraday TCA (21.3.5)

The daily TCA prices an order against the next session. An intraday order lives for minutes, so `production/intraday_tca.py` prices it against minutes and against the recorded quotes.

```mermaid
flowchart LR
  REC[(recorded quotes<br/>Parquet)] --> QB[QuoteBook<br/>last quote at or before]
  BARS[(1m bars)] --> MB[MinuteBars<br/>next open, volume, last close]
  LED[(orders, fills)] --> TCA[load_intraday_tca]
  QB --> TCA
  MB --> TCA
  TCA --> SUM[per order, strategy, sleeve]
  TCA --> EV[calibration evidence]
  EV --> FIT[fit_minute_costs]
  FIT --> TOML[proposed backtest.costs block<br/>never applied]
```

- **Which orders.** An order is intraday when its decision context names an intraday `interval`, which the decision step writes on every order. Without one, an order placed outside a tick and not by a person counts.
- **Arrival** is the open of the first bar that starts at or after the decision, the price a backtest fills at (P21). Without that bar, the fills' recorded arrival price stands in, then the quote mid at that minute.
- **Spread** is the last valid quote at or before the decision and at or before each fill. A quote older than 60 seconds, a crossed quote or a quote with one side missing is not used.
- **Shortfall** uses the daily `compute_shortfall`, so the numbers compare. Impact splits into the quoted half spread paid (`spread`) and the rest (`residual`: slippage and impact beyond the spread). Opportunity cost uses the day's last minute close. The convention gap does not apply.
- **Groups**: per order, strategy, sleeve (portfolio and strategy), ticker, portfolio or day.
- **Calibration** fits `cost_bps = half_spread_bps + impact_bps * sqrt(quantity / bar_volume)`. The half spread per asset class is the median quoted half spread. Impact is least squares through the origin on what each fill paid over arrival, less its own quoted half spread, clipped to `[0, max_impact_bps]`. Under 10 quotes or 10 fills keeps the current value and says so.
- **Point in time.** Quotes, bars, orders and fills after the end date are never read.
- **Never applied.** The result is a `[backtest.costs]` block for a person to review. With recorded quotes the minute fill model already adds the quoted half spread, so books filled that way set `half_spread_bps` to 0.
- No migration: it reads `orders`, `fills`, the `bars` store and the recordings.

## 17. Delayed quotes (paper accounts)

An IBKR account without a market data subscription gets delayed quotes, about 15 minutes behind the market. IBKR paper accounts often have nothing else. The IBKR source marks each such quote `delayed` (`QuoteTick.delayed`), and Stonks never treats it as live.

```mermaid
flowchart LR
  Q[delayed QuoteTick] --> A{accept_delayed_quotes}
  A -- off, default --> D[dropped and counted<br/>no bar]
  A -- on --> B[bar with delayed = true]
  B -. never .-> L[(bars lake)]
  B --> R[delayed gap]
  R --> F[REST backfill<br/>every delayed_backfill_seconds]
  F --> L
  B --> E[engine bar close]
  E --> G[stale-price guard<br/>bar counts as lag old]
  E --> M[MarkBook<br/>no mark]
```

- **Off by default.** A delayed quote builds no bar. `BarBuilder` drops it and counts it in `delayed_dropped`. A delayed bar a source delivers itself is dropped the same way.
- **The switch.** `[streaming] accept_delayed_quotes = true` lets delayed quotes build bars, in the stream runner and in the engine. A bar with any delayed tick in it comes out with `delayed = true`.
- **Kept out of the lake.** The `bars` table has no flag for a delayed bar, and the bar is stamped about 15 minutes late. So `BarWriter` and the engine never write it. They count it in `delayed_skipped`.
- **The backfill fills the lake.** The engine computes signals from the lake, not from the bars of the event. So the stream runner notes the minutes it keeps out as a `delayed` gap, and the REST backfill fills them with vendor bars every `delayed_backfill_seconds` (300). The newest `backfill_delay_seconds` wait for the next round, so the vendor has finished them. Signals therefore lag by up to about `delayed_backfill_seconds` plus `backfill_delay_seconds`. With `backfill = false`, or no REST source, nothing fills those minutes and intraday signals run on old history all day. Only the marks and exits move.
- **The stale-price guard.** The decision step counts a delayed bar as `delayed_lag_seconds` (900) older than its close. With the default `[engine] stale_after_seconds` of 180, a delayed price never opens a position in a live engine. Exits and the flatten window still work. To paper trade on delayed data, raise `stale_after_seconds` above the lag on purpose. Orders decided on a delayed price carry `delayed_price` in their decision context, so TCA and reviews can tell them apart.
- **Marks.** `MarkBook` ignores delayed bars as it ignores delayed quotes. Intraday P&L keeps the prior close until a live price arrives.
- **Health.** `StreamHealth` counts delayed and live events. `delayed_only` is true while a source has sent delayed data and nothing live. The runner logs `stream.delayed_only` once. `/metrics` has `stonks_stream_delayed_only` and `stonks_stream_delayed_events_total`, `/api/stream/status` has `delayed_only` and `delayed_events`, and the console's Intraday engine page shows a note.

The trade-off for paper accounts:

| Choice | What you get | What you give up |
|--------|--------------|------------------|
| Default (off) | No bar ever rests on a price 15 minutes old. The lake stays clean. | On a delayed-only account the engine sees no bar closes, so a paper book does nothing intraday. |
| `accept_delayed_quotes = true` | Bar closes, signals and exits on a paper account. Useful to test the wiring end to end. Signals need the REST backfill on. | Decisions lag the market by about 15 minutes, and signals lag by the backfill cadence too, so paper results look better or worse than live. New entries still need `stale_after_seconds` above the lag. |
| A market data subscription | Live quotes, no trade-off. | The subscription fee. |

The engine refuses to start when `accept_delayed_quotes = true` and any book trades a real-money portfolio (stage `live_small` or `live_scale`, or a real-money broker). Paper books run, and the monitor and each engine book carry the label "Delayed data" (ADV5, REQ-ADV-IRISK-8). Treat paper results built on delayed bars as a test of the wiring, not as evidence that a strategy works.

## 17a. Decisions of 2026-12-06

- **Exchange halts (ADV8).** A live engine reads the IBKR halt status of its tickers after each bar close (`engine/halt_feed.py`, `[engine] halt_feed`). A halted ticker goes into the `HaltTable` with reason `exchange` or `luld` and gets no orders. When the feed says it trades again, the halt ends. A feed error changes nothing, and the stale data gate stays as the second guard.
- **Engine and daily run on one portfolio (ADV10).** An engine book on a portfolio the daily trading run also trades must list `tickers`. The engine owns those tickers: the daily run drops their signals and orders and treats the positions as outside its book. With no tickers the engine refuses to start, so no position is left without an owner (`engine/book_checks.py`, `production/ownership.without_sleeve`).
- **Trader view of engine books (ADV4).** `GET /api/stream/engine-books` lists the engine books on the person's own portfolios (all of them for an admin) with the day's P&L, open orders, halts and the delayed data label. `POST /api/stream/engine-books/{id}/stop` is Stop trading on that book's portfolio, for its owner or an admin. The console shows these books as the Intraday engine books card on Portfolio > Portfolios, with Stop this engine book (a reason is required) and a link to resume trading.
- **Switches (ADV11).** `streaming.enabled`, `engine.enabled` and `production.options.live` are console settings under "Intraday and options": admin only, a fresh second factor, a reason, and an `audit_log` row with the old and new value.

## 18. Work packages

All built. Shared files (`config.py`, `config/default.toml`, `cli.py`, router mounts, the MCP server, `pyproject.toml`, the docs) changed only in the integration step after each wave.

| WP | Scope | Owns | Status |
|----|-------|------|--------|
| 21.1 Streaming data | The `StreamingSource` seam and registry, EODHD websocket and IBKR sources, bar builder, writer, recorder, replayer and the supervised runner. | `core/stream.py`, `streaming/*` | done |
| 21.2.1 Event driver | `EventDriver` over any `StreamingSource`, the `FakeClock` hand-off, bar-close dispatch, and `LakeBarSource` that turns lake bars into `StreamBar` events. | `engine/driver.py`, `streaming/sources/lake_bars.py` | done |
| 21.2.2 Decision step | Decide on a bar close through `Strategy.decide` and a minute `PointInTimeLake`, then `build_orders` per book. The intraday backtest runs on the driver. | `engine/step.py`, `backtest/intraday.py` | done |
| 21.2.3 Intraday router and fills | Orders through the state machine, next-bar fills with the participation cap and the half spread, day orders at IBKR, reconciliation of intraday fills. | `engine/router.py`, `engine/sim_broker.py`, `backtest/fills.py` (additions), `execution/brokers/ibkr/orders.py` (day orders) | done |
| 21.2.4 Session rules | Regular hours only, no entries at the open and close edges, flatten before the close, per-ticker trading halts, early closes. | `engine/sessions.py` | done |
| 21.2.5 Engine process | The always-on process, scheduler jobs to start before the open and stop after the close, startup reconcile, restart and state recovery, the runner inside it. | `engine/process.py`, `scheduling/jobs.py` (jobs), SQLite migration 041 | done |
| 21.3.1 Intraday strategies | Opening range breakout, VWAP reversion and intraday momentum with hypothesis cards, lab windows by session. | `strategies/examples/intraday_*.py`, `lab/dataset.py` (session windows) | done |
| 21.3.2 Intraday risk | The per-minute loss limit and `intraday_loss` halt kind, intraday drawdown scaling, orders per minute cap, the stale data gate, the kill switch per event. | `production/rules/intraday_*.py`, `production/intraday_halts.py`, `production/halts.py`, SQLite migration 042 | done |
| 21.3.3 Live marks and P&L | Minute marks from the stream, intraday P&L per book and strategy sleeve, intraday risk snapshots. | `production/intraday_pnl.py`, SQLite migration 043 | done |
| 21.3.4 Monitoring | Stream and engine metrics on `/metrics`, the engine dead-man, latency from event to order, alerts, a live panel in the console. | `scheduling/metrics.py`, `api/routers/stream.py`, `web/src/app/pages/live/*`, SQLite migration 044 | done |
| 21.3.5 Intraday TCA | Spread from recorded quotes, arrival at the next minute, cost model calibration for minute trading (section 16). | `production/intraday_tca.py`, `backtest/cost_calibration.py` | done |

Waves:

1. 21.1.
2. 21.2.1, 21.2.4 and 21.3.1 in parallel.
3. 21.2.2, 21.2.3 and 21.3.2.
4. 21.2.5, 21.3.3, 21.3.4 and 21.3.5.

## 19. Live prices for everyone's own use (LEAD7)

Built for the Live prices and Intraday trading rows of [lead.md](../requirements/lead.md) (gap 5).

```mermaid
flowchart LR
  WS[one vendor stream] --> H[stream host<br/>app/stream_host.py]
  H -->|lake_write lane| L[(bars, stream_bars)]
  H --> F[LiveFeed]
  F --> A[price alerts]
  F --> S[app/live_prices.py]
  B[a person's own<br/>broker login] --> PP[app/personal_prices.py] --> S
  S -->|prices events| C[that person's open pages]
  F --> E[engine host<br/>app/engine_host.py]
  E --> LG[session log]
  LG --> P[replay after the close<br/>engine/parity.py]
  L --> P
  P --> G[real-money checklist<br/>production/live/intraday_gate.py]
```

- **Who may use live prices** (`streaming/access.py`). The install has one data key. Until the vendor agrees in writing, its live prices are for the key's holder only: the earliest active admin. An admin records the answer with its date in Settings, System (`live_price_agreements`, SQLite 177, append-only). `agreed` opens the prices to everyone who signs in, `refused` closes them again. Every price route asks `may_use_live`, and the chart and bars routes leave out the minutes the stream wrote for anyone else until the vendor's final ones replace them.
- **The pages** (`app/live_prices.py`, `GET /api/live-prices`). A page names its tickers and asks again every minute. In between, `prices` events on the console stream carry what moved, only for the tickers that person has open. A price carries its time and venue. In the console it stops reading as real time after 60 seconds, and once the market has closed.
- **A person's own broker login** (`app/personal_prices.py`). While someone with their own IBKR gateway has prices on screen, a thread reads their gateway through the read-only `stream` role. The prices stay in memory, for that person alone, and are never written to the lake. The shared stream refuses a gateway that is somebody's own.
- **Nothing stored changes.** Live prices never reach a daily bar: `aggregate_bars` skips any coarser bar that would hold a streamed minute. `tests/integration/test_live_prices_never_trade.py` runs the daily trading run with and without the stream and compares orders, fills, returns, closes and tax rows.
- **The stream host** checks every 15 seconds whether live prices should run and restarts what stopped. A key without the stream is asked again after a day, a failure after 5 minutes. The key's holder gets one notice in the app and no other channel.
- **Symbols** (`streaming/symbols.py`). Open orders, holdings and intraday portfolios come first, then price alerts, then watchlists, then what someone has open, up to `max_symbols`. The limit counts subscriptions as the vendor does: a stock takes two when quotes are on. European stocks come over the `eu` feed under their full name (`SAP.XETRA`). A change is followed on the open socket, so no feed reconnects.
- **Gaps** (`streaming/gaps.py`, `sources/eodhd_history.py`). A ticker with missing minutes is marked and opens nothing. The vendor's `history` address serves the newest 120 closed minutes of the same day for US and European stocks, and the mark goes once they are filled in. Currencies and crypto have no such source, so their marks last until the final bars.
- **Partial volume** (`stream_bars`, `features/usual_volume.py`). A streamed minute says whether its volume is the whole market's, one venue's or missing. Fill caps and VWAP then use the median volume of that minute over the last sessions with final bars. The `stream_final` job puts the vendor's final minutes in place of the streamed ones.
- **Setting it up** (`app/intraday_setup.py`, `engine/stored_books.py`, SQLite 160). `GET`, `PUT` and `DELETE /api/portfolios/{id}/intraday` keep one row per paper portfolio. The settings loader adds each row to `engine.books`, so the engine, its checks and the pages see one list. An intraday strategy trades one ticker, so a book on three tickers runs `name@TICKER` three times.
- **The engine host** starts the engine on a thread when `engine_start` fires. The engine reads a copy of the bars in memory (`engine/live_lake.py`), so the app stays the only writer of the lake. No deploy or restart is allowed while it runs. When the app went down in the session all the same, its next start goes on with the day, unless a person had stopped the engine.
- **The session log** (`engine/session_log.py`) writes each decision to `<control dir>/sessions/<day>.jsonl`: what the book held and paid, the tickers with missing minutes, the orders and which were sent. Files are kept 30 days.
- **The replay** (`engine/parity.py`, P21) runs after the close in the engine host, once the last minutes are stored. It rebuilds each decision from the stored minutes and the logged holdings with the same `DecisionStep`, and compares orders by minute, ticker, side and quantity. Tickers marked as missing minutes are left out for those minutes. It also checks that the ledger holds exactly the orders the engine sent. One row per portfolio and day goes to `intraday_sessions`, and a difference sends the owner one alert. When the app was off for the check the day reads `not_checked`.
- **The checklist** (`production/live/intraday_gate.py`, S10). 20 finished paper sessions, 30 filled orders, no unexplained drift in the last 20 sessions and a mean fill cost within 1.5 times the backtest's cost model. The four checks are part of the gate report for a real-money stage, and the engine refuses a real-money book until they pass.

Limits:

- The engine reads the shared stream only. A person whose live prices come from their own broker login sees them, but cannot trade during the day on them yet.
- An intraday portfolio set up in the console trades on paper, through the simulated broker. A broker portfolio still needs `[[engine.books]]`.
- An engine in its own process writes no session log, so its days are not replayed and do not count for the checklist.
- The replay compares decisions on the minutes the stream stored. A bar the stream changed after the decision (a late trade) can show as a difference.
