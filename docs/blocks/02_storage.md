# Block 2: Storage (DuckDB lake and SQLite state)

## Purpose

Two separate stores, each behind a small class:

- **`DuckDBLake`** (`data/lake.duckdb`): market data. Bars, statements, metadata, macro, TVL. Large, columnar, read by backtests and the lab.
- **`SqliteState`** (`data/state.sqlite`): everything that changes as Stonks runs. Strategies, survival reports, ticks, orders, fills, snapshots, jobs, alerts, accounts, scheduler, notifications, broker connections.

Neither needs a server. The column lists of every table are in `CLAUDE.md` under "Canonical schemas" and in the migration files themselves.

```mermaid
flowchart LR
  ING[ingest] --> LAKE[(DuckDBLake)]
  LAKE --> BARS[(bars: DuckDB table<br/>or Parquet files)]
  LAB[lab and backtest] --> LAKE
  TICK[production tick] --> LAKE
  TICK --> STATE[(SqliteState)]
  API[API, scheduler, CLI] --> STATE
```

## `DuckDBLake`

```python
lake = DuckDBLake(Path("data/lake.duckdb"), read_only=False)
lake.migrate()
lake.upsert_bars(df, Interval.DAY_1)
lake.get_bars(ticker, interval, start, end)
lake.aggregate_bars(...)                      # build 1w from 1d, 4h from 1h, ...
lake.delete_bars(ticker, interval, stamps)    # drop bars (a stored spike)
lake.upsert_prices(df) / lake.get_prices(...) # daily shims over bars
lake.get_statement_history(...)               # current rows, available from the day after filing_date
lake.get_statement_versions(...)              # every version of each row, with known_at
lake.get_statements_as_of(...)                # the version known on a day
lake.get_corporate_actions(tickers)           # splits and dividends
lake.sql("SELECT ...")                        # escape hatch
```

- Every write is an idempotent upsert.
- Statement upserts use `COALESCE(EXCLUDED.col, table.col)`, so a NULL never wipes a stored value but a real restated value overwrites it.
- Statement upserts also keep versions. See "Statement versions" below.
- `read_only=True` opens an existing file without the write lock (lab workers use this on snapshot copies).
- DuckDB allows one writing process per file. While `stonks serve` runs, it holds the lake.

### Bar store

Bars live behind the `BarStore` seam (`store/bars.py`):

| Backend | Where | Use when |
|---------|-------|----------|
| `duckdb` (default) | the `bars` table in the lake file | one process at a time |
| `parquet` | `<lake dir>/bars/interval=<code>/ticker=<id>/year=<yyyy>/part-0.parquet` | other processes must read bars while `stonks serve` holds the lake |

The lake remembers its choice in the `lake_settings` table (key `bars_backend`), so every process agrees. Switch with:

```bash
uv run python -m stonks.store.bars_migrate --to parquet   # stop stonks serve first
```

The copy is checked per ticker and interval (row count and checksum) before the lake switches.

The table `bar_series_writes` (migration 031) says who wrote each series: one row per ticker, interval and source, with the first and last bar that source wrote, its latest ingest run and when. The newest row is the last writer, and the Data page shows it in a series' detail. After a fallback it reads `yahoo`, bars built from shorter ones read `aggregate:1h`, live bars read `stream`, and a write that named no source reads `unknown`. A series written before migration 031 has no row until its next write (`store/bar_writes.py`).

The table `stream_bars` (migration 044) marks each minute that came from a live stream, with how much of the market its volume covers: `full`, `venue` or `none`. A minute with no row is final. When a final bar from the vendor replaces a streamed one, its mark goes away (`store/stream_bars.py`).

A Parquet lake keeps a small index of its series, `bar_series` and `bar_partitions` (first bar, last bar, row count), updated on every write. Whole-store summaries read it instead of listing every file. A store that held bars before migration 027 is indexed once:

```bash
uv run python -m stonks.store.bars_migrate --rebuild-index   # stop stonks serve first
```

- Aggregated bars keep the adjustment: a weekly bar's `adj_close` is the last daily `adj_close` of the week, not its raw close.
- A reader (`open_bar_reader`) opened on an empty store writes the empty sentinel file first, so it sees bars written later. Only on a read-only disk does its view stay empty.
- Date windows end at 23:59:59.999999, so a bar in the last second of a day counts in that day.

## Lake migrations (`store/migrations_duckdb/`)

| # | Adds |
|---|------|
| 001 | `tickers`, `prices`, `fundamentals`, `ingest_runs` |
| 002 | profile columns on `tickers`; `dividends`, `insider_transactions`, `news`, `news_sentiment`, `analyst_estimates`, `analyst_ratings`, `shares_outstanding`, `employee_count`, `segmentation` |
| 003 | interval-aware `bars` (PK `ticker, timestamp, interval`); `prices` becomes a view over `interval = '1d'` |
| 004 | `stock_splits`, `market_cap_history` |
| 005 | identifiers and GICS columns on `tickers` (drops six old ones); `ticker_snapshots`, `institutional_holders`, `earnings_announcements`, `analyst_forecasts`, `esg_snapshots`, `esg_activities`, `cross_listings`, `officers` |
| 006 | full article columns on `news` |
| 007 | `tickers` renamed `instruments`, `asset_class`; `crypto_profiles`, `bond_profiles`, `bond_yield_history`, `commodity_contracts` |
| 008 | `fundamentals` replaced by `income_statement`, `balance_sheet`, `cash_flow_statement` |
| 009 | `macro_indicators` |
| 010 | `insider_transactions` rebuilt with a natural key |
| 011 | `defi_tvl` |
| 012 | `lake_settings` |
| 013 | `quarantined_bars`; `ingest_runs.quality_json` |
| 014 | `statement_flags` (statement audit, BL-36) |
| 015 | `universe_membership` (point-in-time universes, BL-37) |
| 018 | `income_statement_versions`, `balance_sheet_versions`, `cash_flow_statement_versions` (P12) |
| 025 | `macro_indicators_versions`, `fund_holdings_versions` (P12) |
| 030 | `instruments.delisting_reason`, `delisting_price`; `bar_revisions`; release columns on `quarantined_bars` |
| 031 | `bar_series_writes`, `lake_restores`, `instrument_ids`, `instrument_id_changes` |
| 032 | `universe_refresh_failures` |
| 033 | `filed_fact_versions` (statement figures as filed, REQ-LEAD-HIST-8) |
| 034 | `universe_definitions.rebalanced_through` (the last rebalance date a rule universe evaluated) |
| 035 | `corporate_action_failures` (tickers whose last splits and dividends fetch failed) |
| 036 | `fx_rates_versions` (P12) |
| 037 | `analyst_forecasts_versions`, `estimate_refreshes`, `evidence_grade` on the statement versions (P12) |
| 038 | `earnings_calendar_versions`, `dividend_calendar_versions`, `earnings_calendar.date_status` (P12) |
| 039 | `statement_flag_reviews` (statement flags an admin reviewed, REQ-DATA-QUAL-17) |
| 042 | `bar_series_writes.volume_basis` (in whose shares the volume of a series is) |
| 043 | `accession_number`, `line` and `form` on `insider_transactions`, `insider_transactions_replaced` (rows that gave way to the lines of their report) |
| 044 | `stream_bars` (which stored minutes came from a live stream, and how much of the market their volume covers) |

### Share volume

A bar's volume is the number of shares that traded that day, in that day's shares (**as traded**). It goes with the close as traded, so close times volume is the money that traded, and a later split never changes a stored bar (P12). It is the only basis the lake stores.

| Source | What it sends | What happens |
|---|---|---|
| EODHD, daily and bulk | The close as traded, the volume [restated](https://eodhd.com/help/methodology) for every split up to the moment of the fetch | The adapter divides the volume by the later splits the answer already holds (`ingest/share_volume.py`) |
| EODHD, intraday | Prices and volume as traded, never restated | Stored as sent |
| Yahoo, daily and intraday | Prices and volume both restated | The adapter turns both back |
| Live streams | The trades themselves | Stored as sent |
| Weekly and longer bars | Built from the stored daily bars | The sum of the daily volumes. A bucket with a split inside it mixes both share units, as its prices do |

- Each row says its basis (`RawPriceBar.volume_basis`), and the ingest pipeline refuses a row that is not as traded. The ticker then fails with the reason, or the fallback source answers.
- `bar_series_writes.volume_basis` (migration 042) keeps `as_traded` for a series all of whose bars came in that way. NULL means that the series holds bars nobody vouched for, such as bars from before the rule. A writer that does not name a basis takes the label off, and a rescale after a dividend passes on only what was known.
- `features/price_adjustment.py` is the only place that restates volume when bars are read, for signals, factors, risk rules, fills and the adjusted chart.
- Older bars are found and corrected on request: see [Volume before splits](../backfill.md#volume-before-splits).

### Statement versions

A vendor can restate a statement and keep the old filing date. The three statement tables hold the latest numbers, so a plain read would show the restated numbers from the old date. That is look-ahead.

Each statement table has a `_versions` twin with the same columns plus `known_at`: the time Stonks first saw that version (naive UTC).

- Every upsert that changes a row adds the full merged row as a new version. Sending the same numbers again adds nothing.
- `upsert_income_statement(df, known_at=...)` sets the stamp. The default is now.
- A decision reads, per period, the latest version whose `known_at` and filing date are both at or before it (`store/statement_versions.py`). `PointInTimeLake` and `get_statements_as_of` do this.
- The first version of a period is taken as filed. It counts from its filing date whenever Stonks saw it, so history loaded late stays usable. A vendor that only sends restated numbers still leaks on the first load.
- Migration `018` copied the existing rows in as first versions, stamped with their filing date.
- A row written straight to a statement table, with no version, reads as its first version.
- A later migration that adds a statement column must add it to the `_versions` table too.

```mermaid
flowchart LR
  U[upsert] --> C[income_statement: latest]
  U --> V[income_statement_versions: every change + known_at]
  V --> P[PointInTimeLake: version known at the decision]
```

### Macro and fund holdings versions

Vendors revise macro prints and fund lists in place too. Migration `025` gives `macro_indicators` and `fund_holdings` the same kind of `_versions` twin, with `known_at`.

- `upsert_macro_indicators(df, known_at=...)` adds a version when a value changes. `get_macro_series(..., as_of=...)` and `PointInTimeLake` read, per observation, the latest version seen by the decision. The first version counts from its publication date, like a first statement version.
- `get_macro_series_versions(...)` returns every version with `known_at`.
- `upsert_fund_holdings(df, known_at=...)` treats each `(fund, as_of, source)` in `df` as the whole list. A changed weight adds a version. A holding missing from the list gets a `removed` version and leaves the current table.
- `fund_holdings(funds, as_of=...)` reads, per holding, the latest version stored by the end of that day and skips removed ones.
- Migration `025` copied the existing rows in as first versions: macro rows stamped with their observation date, holdings with their own `known_at`.
- Each macro series has a default publication lag (`store/macro_lags.py`): monthly 15 days, quarterly 30, annual 90, a daily close such as the VIX none. A read with no lag uses it. A longer lag is fine; a shorter one raises unless the caller passes `allow_shorter_lag=True` (REQ-DATA-PIT-6).

### FX rate versions

Migration `036` gives `fx_rates` a `fx_rates_versions` twin with `known_at`. `upsert_fx_rates(df, known_at=...)` adds a version when a rate changes.

- `get_fx_rates(...)` reads the settled rate of each day: the last version seen within 7 days of the day, or else the first one seen. A later revision never moves a past figure.
- `get_fx_rates(..., known_at=...)` reads the rates exactly as stored then. Tax files use it.
- The existing rows became first versions, stamped with their own day.

### Bar revisions

Bars are last write wins, so a full bitemporal copy is not kept (Owner DATA4). Instead, when an upsert changes a stored bar's open, high, low, close or volume by more than a relative `1e-6`, the old and new values go to `bar_revisions` with `known_at`, the ingest run and the source (REQ-DATA-PIT-7). `adj_close` is left out: a split or dividend moves it on every past bar. Each bar store finds the changes where it already reads the old rows, so the log costs no extra file reads. `lake.bar_revisions(ticker, interval, known_by=...)` reads it. Retention never prunes it ([retention.md](../retention.md)).

### Statement audit and universe membership

`store/audit.py` runs accounting checks over the three statements in SQL. It flags a period when assets do not match liabilities plus equity, net income or cash differ between statements, gross profit does not match revenue minus cost of revenue, four quarters do not add up to the year, the filing date comes before the period end, or shares are negative. Flags land in `statement_flags`. The audit replaces the flags of the tickers it checks, so running it twice gives the same result. Statement rows are never changed. Readers skip error-flagged periods with `get_statements_as_of(..., exclude_flagged=True)`.

`universe_membership` records which tickers were in a named universe and when. `end_date` is the first day a ticker is out, and an open span has no `end_date`. Delisted names keep their rows. Read it with `members_as_of(universe_id, date)` and `members_between(universe_id, start, end)`.

`stonks db init` refuses a migration that would drop populated data (005 on an old lake) unless `STONKS_ALLOW_DESTRUCTIVE_MIGRATIONS=1`. Back up first.

## `SqliteState`

Deliberately thin: connection, migrations, introspection, `execute`, `sql` and `transaction()`. Domain helpers belong to the block that owns each table (registry, production, accounts, scheduling, notify, connections).

- Opens with `PRAGMA journal_mode=WAL` (several processes can share it) and `PRAGMA foreign_keys=ON`.
- `transaction()` is `BEGIN IMMEDIATE` / `COMMIT` / `ROLLBACK`. It takes the write lock first, so a read-then-write block waits for another writer instead of failing with `database is locked`. Connections wait up to 10 seconds for a lock.
- Both stores roll back on any exit by exception, Ctrl-C included, so the next transaction starts clean.
- Migration files are read as UTF-8 on every platform.

## State migrations (`store/migrations_sqlite/`)

| # | Adds |
|---|------|
| 001 | `strategies`, `survival_reports`, `tick_runs`, `orders`, `fills`, `portfolio_snapshots` |
| 002 | `shadow_decisions`, `shadow_portfolio_snapshots` |
| 003 | `jobs` (API background jobs) |
| 004 | `portfolio_snapshots.as_of` |
| 005 | `strategy_drafts` (Strategy Studio) |
| 006 | `orders.status_reason` |
| 007 | `alerts` |
| 008 | `lab_runs`, `lab_trials` (trial ledger) |
| 009 | `status_changes` (promotion audit) |
| 010 | `users`, `portfolios`, `subscriptions`, `audit_log`; `portfolio_id` on orders, fills and snapshots; owners on jobs and drafts; user columns on alerts |
| 011 | `scheduled_runs`, `scheduler_instances`, `scheduler_deadline_alerts` |
| 012 | `notification_outbox`, `notification_deliveries`, `push_subscriptions`, `notification_prefs`, `notification_settings` |
| 013 | `broker_connections`, `broker_credentials`, `broker_accounts`, `broker_positions`, `broker_activities`; `portfolio_snapshots.source` |
| 014 | `position_attribution` |

## Migration rules

- Files apply in lexical order. Each store tracks them in `schema_migrations`.
- Never edit an applied migration. Add a new one.
- SQLite migrations must be idempotent per statement (`IF NOT EXISTS`), because `executescript` commits each statement. DuckDB migrations run in one transaction.
- `uv run stonks db init` migrates both stores. `uv run stonks db info` lists tables and row counts.

## Backups

`python -m stonks.ops backup` copies both stores, the Parquet bars and the artifacts consistently. See [runbooks/restore.md](../runbooks/restore.md).
