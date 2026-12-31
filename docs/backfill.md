# Full backfill from EODHD

`stonks ingest backfill` fills the lake with everything an EODHD All-in-one plan offers that Stonks has tables for. It covers every exchange and every symbol, delisted ones too. Free sources (SEC EDGAR, IBKR's short stock files, DefiLlama) run as phases too, outside the EODHD budget. That is far more than one day of API calls, so the backfill runs for days. It keeps its place in the state database, stays inside the daily call budget and starts again where it stopped.

```mermaid
flowchart LR
  P[Phases in order] --> U[Units: an exchange, a ticker, a calendar, a pair]
  U --> B{Budget left today?}
  B -->|yes| F[Fetch on at most 2 threads]
  F --> W[Write through the ingest pipeline]
  W --> S[(backfill_units in state.sqlite)]
  B -->|no| Z[Sleep to midnight UTC, or exit with --until-budget]
  Z --> B
```

## Before the first run

1. Back up `data/lake.duckdb` and `data/state.sqlite` (`stonks backup backup`).
2. Run `uv run stonks db init`. The backfill needs the lake's `instruments` table, lake migrations 026 and 043 and state migration 061. An install that ran an earlier backfill must run it again before the new phases.
3. For a big lake, move bars to Parquet first: `uv run python -m stonks.store.bars_migrate --to parquet`.
4. Tell Stonks the plan. The shipped default is the free plan, which the backfill refuses. Set it in your own config or the environment, never in the shipped `config/default.toml`:

```toml
[ensure.plans]
eodhd = "all_in_one"
```

or `STONKS_EODHD_PLAN=all_in_one` in `.env`. The ensurer then also serves full history, bulk calls and intraday bars.

5. Pick where it runs. DuckDB lets one process write the lake, so either the app runs the backfill (below, the usual way) or `stonks ingest backfill run` does with `stonks serve` stopped.

## Running it

```bash
uv run stonks ingest backfill run                    # runs for days, sleeps through each reset
uv run stonks ingest backfill run --until-budget     # exits when today's budget is spent
uv run stonks ingest backfill run --phases daily,actions --exchanges US,LSE
uv run stonks ingest backfill run --max-calls 5000   # a short trial
uv run stonks ingest backfill status [--json]
uv run stonks ingest backfill failed [--phases daily] # what failed, with the last error
uv run stonks ingest backfill retry [--phases daily] --reason "vendor is back" # failed units get new attempts
uv run stonks ingest backfill preview                # what reading older insider reports again would take
```

Use `--until-budget` when a scheduler starts the run each day. Without it the process sleeps until 10 minutes after midnight UTC and goes on. Start a long run hidden and at low priority, for example on Windows:

```powershell
Start-Process -WindowStyle Hidden -FilePath uv -ArgumentList "run","stonks","ingest","backfill","run" -PassThru |
  ForEach-Object { $_.PriorityClass = "BelowNormal" }
```

`--exchanges` limits ticker phases to those exchange codes. Market-wide phases (calendars, macro, indices, Treasury, borrow, TVL) still run.

## Running it inside the app

The app (`stonks serve`) can run the backfill itself. It is then the lake's one writer, so people keep using the console, run lab tests and fetch data while the backfill goes on. Turn it on in config:

```toml
[ingest.backfill]
run_in_app = true
auto_start = true      # start it when the app starts
daily_budget = 95000
```

or `STONKS_BACKFILL_IN_APP=true` and `STONKS_BACKFILL_AUTO_START=true` in `.env`. Then start, pause and resume it from the CLI (it asks the running app) or the API. Both need an admin, so set `STONKS_CLI_TOKEN` to a personal API token with the admin scope:

```bash
uv run stonks ingest backfill start [--phases daily,actions --exchanges US --budget 50000] --reason "first fill"
uv run stonks ingest backfill pause --reason "quiet evening"
uv run stonks ingest backfill resume --reason "go on"
uv run stonks ingest backfill status [--json] --server http://127.0.0.1:8000
```

Start, pause, resume and retry need a reason. Each one writes an audit row with who did it and why (`backfill.start`, `backfill.pause`, `backfill.resume`, `backfill.retry`).

The CLI finds the app at `--server`, else `STONKS_API_URL`, `[scheduler].api_url` or `[mcp].api_url`. `status` reads the app only when `--server`, `STONKS_API_URL` or `[scheduler].api_url` names it; otherwise it reads the state database as before.

| Route | What it does |
|---|---|
| `POST /api/ingest/backfill/start` | starts it (`reason`, plus `phases`, `exchanges` and `budget`, all three optional) |
| `POST /api/ingest/backfill/pause` | stops it once the batch in flight is stored (`reason`) |
| `POST /api/ingest/backfill/resume` | starts it again with the same phases (`reason`) |
| `GET /api/ingest/backfill/failed` | the failed units with their last error, newest first in each phase (`phase` limits them to one) |
| `POST /api/ingest/backfill/retry` | failed units get new attempts (`reason`, and `phases`, default every phase) |
| `GET /api/ingest/backfill/preview` | what the phase `insider_lines` would read again, and about how long it takes (`phase=insider_lines`) |
| `GET /api/ingest/backfill/status` | what `status --json` prints, plus `state` (`off`, `idle`, `running`, `pausing`, `paused`, `finished`, `stopped`, `failed`), `running`, `paused`, and `summary_age_seconds` and `note` (below) |

The MCP read tool `backfill_status` returns the same status.

The status answers within about 2 seconds even when the state database is slow (P49). One background read at a time refreshes the per phase counts. When it takes longer, the status serves the counts from the last read that finished, with `summary_age_seconds`, and `note` says the status is being refreshed. The app starts serving before the backfill reads anything. Crash recovery runs on the backfill's own thread.

```mermaid
flowchart LR
  T[backfill thread] -->|fetch, lane not held| V[EODHD]
  T -->|one write batch| Q[lake_write lane queue]
  J[ingest, universe and other lake jobs] --> Q
  Q --> L[(lake)]
  R[API reads, lab runs] -->|read while writes go on| L
```

How it shares the lake:

- It runs the same phases, budget and crash guard as `run`, on a thread of its own, and sleeps through each budget reset.
- Each write batch queues on the `lake_write` lane, the queue every other lake writer of the app uses. It holds the lane for one batch, then queues again, so a job waiting on the lane runs between two batches. Fetching never holds the lane.
- A bulk day lets other lake writers in between its chunks. When a short write (a universe create or edit, an index history import) or a job waits for the lane, the backfill stores the chunk in hand, keeps the last ticker as the unit's cursor, clears its in-flight mark and lets the waiting work go first. Then it queues again and stores the rest of the same fetched day from the cursor. It stores at least one chunk per turn, so it always moves on. A short write waits at most one chunk (about 15 s at 100 tickers) instead of the hours a whole day took, and gets HTTP 409 only after waiting 60 s.
- It never sits silent. While it waits (for the lane, a fetch or a budget reset) it moves `progress.alive_at` every few seconds and `detail` says what it waits for, for example `waiting for the lake writer: another job holds the lake_write lane (40 s so far)` or `storing daily_topup EUFUND:2026-11-16: 3,000 of 72,262 tickers`. A lane wait longer than `lane_wait_minutes` stops the run with that reason, and it starts again by itself.
- A run that ends by itself, after an error or a long lane wait, starts again after a pause: one minute, then twice as long each time, up to 30 minutes. `detail` and the health report say why it stopped and when it starts again. Pause, resume, a backup and an app stop work as usual meanwhile. Only a setup problem (no key, a plan too small) waits for a person.
- Reads never wait for it: DuckDB lets them read while a write goes on.
- It does not set `duckdb_memory_limit` or `duckdb_threads`: those would apply to the whole app.

Pause and stop come between batches, never inside a write, so no unit is left marked in flight. A bulk day is stored differently. One `daily_topup` unit of a big exchange (EUFUND has about 72,000 funds) took over two hours to store ticker by ticker, so it is stored in chunks of `write_chunk_tickers`, and a pause ends it after the chunk in hand. The unit keeps the last ticker stored as its cursor, and the next run fetches the day again and stores the rest. A pause also stops a wait for the lane at once, and a fetch that does not answer within two minutes of a pause is left behind with its unit as it was. What it was doing (running, paused or finished, with its phases) is kept in `backfill_app.json` next to the state database. When the app starts again, a backfill that was running carries on from `backfill_units`, and a paused one stays paused. `auto_start` starts it when nothing was saved yet, or after it finished.

`start` refuses with HTTP 409 while `run_in_app` is false or the disk is too full (below), and with 503 on a plan other than All-in-one.

### It pauses itself when the disk fills up

Before each batch the backfill checks the disk that holds the lake. When free space falls below the floor of the `disk_space` health check (`[production.health] min_free_disk_pct`, 15, and `min_free_disk_gb`, 20, both editable [while it runs](runbooks/disk-full.md#change-the-floor)), it stores the batch in flight and stops. Inside the app it is then `paused`, `last_stop` is `disk`, and `detail` says how much is free and how much it needs. The audit log has a `backfill.pause` row from `service:backfill`.

It stays paused until an admin resumes it, over restarts and with `auto_start` on. Start and resume refuse while the disk is still too full. Free space with [runbooks/disk-full.md](runbooks/disk-full.md). The standalone `run` stops the same way and exits with code 1. The short `backfill_topup` job has no such guard: it adds one day of prices, and `disk_space` fails long before that fills a disk.

### When it stalls

The run writes `backfill_pulse.json` next to the state database: when it last listed a phase or stored a unit or a chunk, and until when it waits on purpose (the budget reset, a retry that is not due). When a running backfill moved nothing for `[production.health] stalled_backfill_minutes` (90), the `backfill_stalled` health check fails and alerts once per stall. Waiting on purpose is not a stall, and neither is a run whose process is gone. Pause and resume it, or restart the app, and read `detail` in the status for what it was doing.

## Phases

Phases run in this order. Each is one module in `src/stonks/ingest/backfill/phases/`, so a new phase is one new module.

| Phase | Units | What it stores | Calls per unit |
|---|---|---|---|
| `symbols` | each exchange | `instruments`: asset class, equity kind, ISIN, delisted flag | 2 |
| `daily` | each instrument | full daily history in `bars` | 1, or 2 when the answer may hold a split |
| `daily_topup` | each exchange and weekday, and the weekend days it trades on | recent days by one bulk call, for tickers fetched before that day. The last stored day before it is fetched too, once per exchange and ten minutes, so a split or dividend since the last fetch rescales the bars already stored and a series keeps one adjustment basis. A day that fills a hole also comes with the next stored day after it | 100, or 200 with the day before (100 more for each holiday in between, and for a hole) |
| `actions` | each equity | `dividends`, `stock_splits` | 2 |
| `daily_volume` | each daily series with a split whose volume basis is not known | the volume of its bars from before the last split. **Runs only when you name it**, see [Volume before splits](#volume-before-splits) | 2 |
| `fundamentals` | each common stock, ETF and fund | profile, analysts, holders, officers, shares outstanding, ESG, statements with versions (stocks), fund holdings (ETFs, funds), market cap (active stocks), insider trades (only on `insider_exchanges`) | 10 to 30 |
| `index_constituents` | each index on `INDX` (about 1,700) | `index_constituent_snapshots` and `index_constituent_changes`: members today and every past member with its dates, delisted names too | 10 |
| `exchange_details` | each exchange | `exchange_details` (hours, time zone, MICs, with versions) and `exchange_holidays` (from `exchange_holidays_start` to a few years ahead, early closes too) | 1 |
| `treasury` | each Treasury curve and year from `treasury_start_year` | `treasury_rates` with versions: bill rates, nominal and real par yield curves, long-term rates | 1 |
| `calendar_extra` | IPOs, splits | `ipo_calendar` and `split_calendar` with versions, from `calendar_start`, a month a step | 1 a month |
| `id_mapping` | each exchange with instruments | ISIN, CUSIP, CIK, FIGI and LEI on `instruments`, a page of 1,000 a step (a NULL never clears a value) | 1 a page |
| `calendars` | earnings, dividends, economic | the three calendars from `calendar_start`, a month a step | about 1 to 6 a month, and dividends one a day (EODHD takes one exact day for the whole market) |
| `macro` | each country and indicator | `macro_indicators` | 10 |
| `fx` | each six-letter pair on FOREX | `fx_rates` | 1 |
| `news` | each active stock and ETF | `news`, `news_sentiment` | 10 |
| `intraday_1h`, `intraday_5m`, `intraday_1m` | each common stock and ETF on `intraday_exchanges` | `bars` at that interval, a request window a step | 5 a step |
| `edgar` | each active US stock, each manager in `edgar_filers` | `corporate_filings` (every form), insider trades from Form 4, `institutional_holdings` from 13F, each with its acceptance time | free |
| `borrow` | each IBKR short stock market | `borrow_rates` (the files hold today only) | free |
| `tvl` | each DefiLlama chain | `defi_tvl`, the whole series each time | free |
| `insider_lines` (only on request) | each ticker with insider reports stored before their lines had numbers | `insider_transactions` line by line, the old rows kept in `insider_transactions_replaced` ([edgar.md](edgar.md#insider-trades-and-amendments)) | free |

`daily_volume` and `insider_lines` repair rows stored earlier. They never run with the others: name them in `--phases`. Look first at what they would do: [Volume before splits](#volume-before-splits) for the first, `stonks ingest backfill preview` for the second. In the app, start the backfill without `--phases` afterwards, since the app keeps the phases it was last started with.

Within a phase, stocks run first, then ETFs, then funds, and active names before delisted ones. Large indices (S&P 500, Nasdaq 100, FTSE, DAX and others) and the US exchange come first in their phases. Forex pairs and money market rates are not instruments (`skip_exchanges`). One `/fundamentals` call fills the profile, the statements and the holdings together, so a stock never pays for it twice.

## Free sources

`edgar`, `borrow` and `tvl` read free sources with their own rate limits. EDGAR waits at least 0.125 seconds between requests and DefiLlama 0.5 seconds (`[sources.defillama] min_request_interval_seconds`), across both fetch threads. When EDGAR answers 429, or 403 to every request, the run pauses a minute (longer after each refusal in a row) with no attempt counted, and the reason names `user_agent`, since the SEC also answers 403 to a client it does not accept. When it answers 403 for one page only, that unit counts an attempt and ends failed with the reason after the last one. A chain DefiLlama does not track is done with nothing stored. They spend no EODHD calls. They run in order after the intraday phases, and also whenever the day's budget is used up: then they keep going until the reset and give way to the EODHD phases again.

`edgar` skips with a message until `[sources.edgar] user_agent` (or `STONKS_EDGAR_USER_AGENT`) holds a name and a contact address, as the SEC asks. See [edgar.md](edgar.md). A ticker EDGAR does not list is done with nothing stored. `borrow` and `tvl` have one unit per market or chain and fetch it again every day.

## Budget

Costs are EODHD's, measured on an All-in-one account:

| Endpoint | Calls |
|---|---|
| `/eod`, `/div`, `/splits`, symbol lists, calendars (IPOs and splits too), economic events | 1 |
| `/exchange-details`, `/ust/*` (each Treasury year), each `/id-mapping` page | 1 |
| `/intraday`, `/news`, `/sentiments` | 5 |
| `/fundamentals` (index members too), `/historical-market-cap`, `/insider-transactions`, `/macro-indicator` | 10 |
| `/eod-bulk-last-day` | 100 |
| `/user` | 0 |

The new reference endpoints were measured on 2026-10-12 against the account's own count while another run shared the key. Index members cost 10 each time, and the others came out at about one call a request. EODHD's own docs also say one for the Treasury endpoints.

These costs are settings under `[sources.eodhd.call_costs]` (`other`, `intraday`, `news`, `sentiment`, `fundamentals`, `market_cap`, `insiders`, `macro`, `bulk_day`, `user`), so a change in EODHD's prices is a config change. The history window of each plan is `[ensure.history_days]` (`0` means no limit). A unit test pins the shipped values.

A key EODHD refuses (HTTP 401, or a 403 that is not the free-tier answer) stops the run at once. The run ends `error` with "The data key is missing or was refused.", and the Data page shows EODHD as not set up until the key changes. Every run's `error` is a plain sentence, and the provider's own error text is kept for admins.

Before each request the budget:

- paces requests to `requests_per_minute` (900, EODHD allows 1000),
- reads the account's count from `/user` at the start and every 10 minutes, so other processes on the same key count too,
- refuses a request that would pass `daily_budget` (95000) or the plan's own limit.

A refused request never leaves. The unit stays as it was and the next run picks it up. An HTTP 402 (allowance used) stops the day the same way. An HTTP 429 (too fast) is retried by the source after `Retry-After`. If the vendor still refuses, the unit is left as it was with no attempt counted, and the run pauses a minute, then twice as long for each refusal in a row, up to 15 minutes. A unit refused three times in a row waits 30 minutes and lets the others go first. It is never given up on. When a source refuses five batches in a row, its phase waits half an hour and the other phases run. The day starts again at midnight UTC, when EODHD resets its counter.

The next batch is fetched while the last one is stored, so it leaves room for the calls the batch in flight may still spend. A unit is never cut off half way by the budget.

## Failures

A unit that fails is tried again later, waiting 30 minutes and then twice as long each time. After 4 attempts it is marked failed. `stonks ingest backfill failed` and the console's Backfill page (admins) list the failed units with their last error, and `retry` or the page's Try again button gives a phase's failed units new attempts. A ticker the vendor does not know (HTTP 404) is done with nothing stored. A phase whose listing fails (the exchange list is down, say) is skipped for this pass and listed again on the next run. A write that raises is tried again one unit at a time, so only the unit that cannot be stored fails. The calls spent are stored however the run ends, Ctrl+C included. Every write goes through the ingest pipeline, so bars get the usual quality checks and quarantine, and each batch has an `ingest_runs` row.

## If the process crashes

A crash inside the lake engine kills the process with no Python error, so nothing after it runs and the unit is never recorded. Before the fix below, the hourly restart then wrote the same batch again and crashed again, forever. This happened with DuckDB 1.5.6: after a large edgar write into `insider_transactions` or `corporate_filings`, a checkpoint stopped the process (Windows code 0xC0000409, an internal "Duplicate key" error).

Two things deal with it:

- **The in-flight guard.** Before a batch is written, its units are marked in flight in `backfill_units` (and the attempt is counted). The mark is cleared when the write returns or raises. When a run starts, every unit still marked was being written when the last run died. After one such crash the unit runs again, written on its own so it cannot take a batch with it. After a second crash it is marked failed with "the process crashed while writing this unit", and the run moves past it. The log shows each one as `backfill.unit_crashed_process`.
- **The DuckDB fix.** DuckDB fixed this checkpoint bug in 2.0 (their pull requests 24755 and 26750). 1.5.6, the last 1.5 release, does not have it. Stonks now needs DuckDB 2.0.1 or later. The guard stays, so a future engine crash still cannot loop.

To try failed units again, for example after a DuckDB upgrade:

```bash
uv run stonks ingest backfill retry --phases edgar --reason "DuckDB upgrade"
```

`retry` also resets the crash count. A running backfill gets to the retried units before it ends. Otherwise they wait for the next run.

## Keeping it current

The `backfill_topup` scheduler job (off by default) runs the `daily_topup` phase each day at 03:30 UTC through the running server, so prices stay current once the backfill is done. To move the app onto the backfill lake and turn the job on, follow [runbooks/switch-lake.md](runbooks/switch-lake.md).

Everything else that changes is fetched again once it is old enough:

| Phase | Fetched again after |
|---|---|
| `borrow`, `tvl` | 18 hours, so every day |
| `symbols`, `actions`, `index_constituents`, `treasury`, `calendar_extra`, `fx`, `edgar` | 7 days |
| `exchange_details`, `id_mapping`, `macro`, `news` | 30 days |
| `fundamentals` | 90 days |
| `daily`, intraday bars, `calendars` | never. Prices have the top-up, the calendars their own daily job |

- When a phase starts, its units that are due go back in the queue. Within a phase, units never fetched go first. The phases keep their order, so while a long first fill still runs, a refresh of an early phase (statements, dividends) spends part of the day before the later ones (intraday bars) go on.
- A refresh spends the same `daily_budget`. What does not fit today waits for tomorrow.
- Delisted names, and Treasury years before last year, are fetched once.
- `edgar` asks only for the filings since its last fetch, a week over. A kind you add to `edgar_kinds` later therefore starts from there. `stonks ingest edgar` fills its older years.
- `calendar_extra` starts a month before its last fetch.
- A refresh that fails is tried again like any unit. One that is given up on is due again after the same time. The stored data stays as it was.
- `refresh_days` under [Settings](#settings) changes the days of a phase or turns it off.

On a full lake of about 100,000 active names the refresh takes roughly half of the daily allowance, most of it for news, company facts and corporate actions.

The backfill does this whenever it runs. Once it has finished, the `backfill_refresh` scheduler job starts it again each day at 04:15 UTC. The job is off by default, because it spends the vendor's allowance. An admin turns it on under Schedule. It needs the backfill inside the app (`run_in_app`) and the All-in-one plan. It leaves a paused backfill paused, and it never starts the first fill. It runs the phases the backfill was last started with, so start it once without `--phases` after a run of named ones. Without the app, `stonks ingest backfill run` fetches what is due.

## Volume before splits

EODHD restates its daily volume for every split and leaves the close as traded. Stonks turns the volume back when it fetches bars. That needs the splits, so a history with a step in its adjusted close costs one call more, and a bulk day one call for the split calendar.

Bars stored before that rule can still hold restated volume. Before a ten for one split it is ten times too high, and so is every figure that multiplies price and volume. The `daily_volume` phase corrects them. It never starts by itself.

1. **Look first.** Stop the app, or point `--lake` at a copy. This changes nothing. It lists the splits where the money traded per day jumps by about the split ratio, and says how many series and calls a correction takes.

   ```bash
   uv run python -m stonks.ingest.volume_repair check [--tickers AAPL.US] [--lake COPY]
   ```

   It also counts, per market, how many splits and reverse splits show the jump. The vendor [says](https://eodhd.com/help/methodology) that it multiplies the volume before a split and divides it before a reverse split. We checked that on large US splits only. If most splits of a market or of one direction show **no** jump, do not correct yet: the rule would be wrong for them.

   Series already on record as traded are measured too. A few of their splits jump by chance. Run the check again after the correction, and the count tells you whether it worked.

2. **Correct.** Splits must be in the lake, so the `actions` phase comes first. Then name the phase, in the app or with the app stopped:

   ```bash
   uv run stonks ingest backfill start --phases daily_volume --reason "volume before splits"
   uv run stonks ingest backfill run --phases daily_volume
   ```

   It fetches each history again and replaces only the volume of bars from before the last split that differ by more than 1%. Prices stay as they are. Weekly and longer bars built from them are built again. It pauses, resumes and keeps to the daily budget like the other phases, and a series it finished is not done twice.

3. **Go back if you must.** The old volumes are saved first, in `repairs/daily_volume` next to the lake. With the app stopped:

   ```bash
   uv run python -m stonks.ingest.volume_repair restore [--tickers AAPL.US] --yes
   ```

   A bar that changed since the correction is left alone.

Lab results that used the old volume no longer match their data. `stonks lab verify` reports them, and a new run gives the figure on the right volume.

## After a long stop

Say the app stood still for 14 days. On the first start:

1. **The backfill goes on by itself** when it was running before the stop, or when `auto_start` is on. A paused one waits for `resume`. If only the `backfill_topup` job is on, the scheduler runs its latest missed run at once.
2. **The symbol lists are read again**, because they are older than `symbols_relist_days`. New listings get their full history first.
3. **`daily_topup` lists every day it has not stored**, ten weekdays for each exchange here, and the weekend days for crypto and Sunday markets. It fetches them oldest first, so nothing is left out however long the stop was.
4. **Each series ends on one adjustment basis.** Every day is stored together with an earlier day that is already in the lake. If a share split or paid a dividend during the stop, the two disagree and all other stored bars are scaled once. The earlier day is fetched again only every ten minutes.
5. **Old gaps are filled too.** When a missing day lies behind days stored earlier, the next stored day after it is fetched as well, so the bars on both sides of the gap end on the same basis.

It costs about 100 calls for each exchange and missed day, and 100 for the earlier day. The largest exchanges cost up to twice that, because storing one of their days takes longer than ten minutes. With 70 exchanges, 14 days take roughly 80,000 calls, inside one day's budget of 95,000. The `backfill_topup` job stops at its own cap (`max_calls`, 20,000 a run), so it needs four or five runs, one a day. To do it in one go, start the backfill once. Exchanges go in alphabetical order, so the US comes late.

Prices for trading do not wait for this. The daily `ingest_prices` job looks back 7 days, and asks from a ticker's last stored bar when that is older. So the universe has no missing days after its first run, also without the paid plan and the backfill.

**One limit.** A share that did not trade on the last stored day has no bar to compare. If it went ex-dividend or split before its first bar after the stop, its older bars keep the old basis. This only concerns shares that trade rarely.

## Status

`status` reads only the state database, or the running app with `--server` (see above). Per phase it shows units done, failed, waiting to retry and left, the calls spent, and the calls the rest should take at the average cost of the done units. It shows when the phase last fetched a unit, how many of the units left are waiting for a new fetch, and after how many days it fetches them again. It also shows today's calls and the days left at the daily budget.

## Settings

Under `[ingest.backfill]`, all optional:

| Key | Default | Meaning |
|---|---|---|
| `refresh_days` | none | days before a phase fetches its units again, by phase, e.g. `{ news = 90, macro = 0 }`. 0 turns that phase's refresh off |
| `daily_budget` | 95000 | calls a UTC day may reach |
| `run_in_app` | false | the app (`stonks serve`) runs the backfill and `start` works |
| `auto_start` | false | with `run_in_app`, start it when the app starts |
| `requests_per_minute` | 900 | request pace |
| `network_threads` | 2 | requests in flight, at most 2 |
| `max_attempts` | 4 | tries before a unit fails |
| `retry_backoff_minutes` | 30 | first wait before a retry |
| `usage_check_seconds` | 600 | how often `/user` is read |
| `reset_margin_minutes` | 10 | wait after midnight UTC |
| `duckdb_memory_limit`, `duckdb_threads` | `1GB`, 2 | DuckDB limits during the run |
| `skip_exchanges` | `FOREX`, `MONEY` | exchanges whose symbols are not instruments |
| `extra_exchanges` | none | codes to list besides the exchange list |
| `symbols_relist_days` | 7 | how often symbol lists are read again |
| `topup_days` | 10 | not used any more: the top-up lists every trading day since an exchange's first fetched ticker, so a long stop leaves no hole |
| `write_chunk_tickers` | 100 | tickers of a bulk day stored between two pause checks. In the app it is also the longest a waiting lake writer waits for the backfill |
| `lane_wait_minutes` | 60 | in the app, longest wait for the `lake_write` lane before the run stops with the reason |
| `market_cap_delisted` | false | market cap for delisted stocks too |
| `insider_exchanges` | none | exchanges whose stocks get insider trades. Off because EODHD answered empty lists for AAPL on 2026-10-12. `stonks ingest edgar` has US insider trades |
| `calendar_start` | 2000-01-01 | first day of the calendars |
| `macro_countries`, `macro_indicators` | all | which macro series |
| `news_limit` | 1000 | articles per news request |
| `intraday_exchanges` | `US` | exchanges with intraday bars |
| `intraday_delisted` | false | intraday bars for delisted names too |
| `intraday_start` | 1h and 5m 2020-10-01, 1m 2004-01-01 | first day per interval |
| `intraday_window_days` | 1h 7200, 5m 600, 1m 120 | days per intraday request |
| `index_codes` | all | index codes to fetch, e.g. `GSPC` |
| `exchange_holidays_start`, `exchange_holidays_years_ahead` | 2000-01-01, 2 | the holiday window |
| `treasury_start_year` | 1990 | first Treasury year (a year before a curve starts costs one call and stores nothing) |
| `id_exchanges` | all with instruments | exchanges for identifiers |
| `edgar_kinds` | `filings`, `insiders` | what EDGAR fetches per stock. Add `facts` for the statement figures as filed |
| `edgar_filers` | none | 13F managers by CIK |
| `borrow_markets` | all | IBKR short stock markets, e.g. `usa` |
| `tvl_chains` | all | DefiLlama chains |

## Tables

Lake migration 026 adds `exchange_details`, `exchange_holidays`, `treasury_rates`, `ipo_calendar` and `split_calendar`. All but the holidays keep a `_versions` twin with `known_at`, so a revised value never shows at a decision made before Stonks saw it (P12). A Treasury rate's first version counts from the day after its date, so a curve loaded years later still serves backtests. A revision counts only from when Stonks saw it. Index members use the tables of migration 016 and identifiers the `instruments` columns.

The Treasury phase reads this year and the last one again every week, and older years once. The earnings, dividend and economic calendars stop at the day they reach, and the daily `calendars_refresh` job goes on from there.

State migration 061 adds `backfill_units` (one row per unit with status, attempts, calls, rows, cursor and last error), `backfill_phases` (when each phase last listed its units) and `backfill_calls` (calls per UTC day and the vendor's own count). State migration 063 adds `in_flight_at` and `crashes` to `backfill_units` for the in-flight guard. State migration 065 adds a covering index for the status counts and a partial index on the units in flight. State migration 162 adds `fetched_at`, the day a unit was last fetched in full.
