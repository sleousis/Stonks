# Operations

How to run Stonks every day and know when something breaks. Server setup, updates, off-server backups and host monitoring are in [deploy.md](deploy.md). Incident steps are in the [runbooks](#runbooks). The platform watcher outside the app (CPU, RAM, disks, GPU, containers, logs) is in [monitoring.md](monitoring.md).

Stonks needs no broker. To get a strategy's signals on Telegram with no broker at all, follow [without-a-broker.md](without-a-broker.md). To show what Stonks looks like without an install, build the [sample tour](sample-tour.md).

## Local PC

Stonks 1.0.0 runs on the owner's Windows PC, not on a server. A hidden scheduled task named `Stonks app` runs `stonks serve` on `127.0.0.1:8001`, with `STONKS_DATA_DIR` on the full EODHD lake and the backfill running inside the app. Setup, the start script and upgrades: [deploy.md](deploy.md#local-pc-without-docker). There is no GitHub deploy, so the Deploy workflow skips after each release.

| Task | Command (PowerShell, from `C:\Git\Stonks`) |
|------|-------------------------------------------|
| Is the app up? | `curl http://127.0.0.1:8001/api/health` |
| Start it | `Start-ScheduledTask -TaskName 'Stonks app'` |
| Restart it, losing nothing | Operations, Deploys, Restart. Or `uv run stonks ops restart --reason "..." --server http://127.0.0.1:8001` ([Restart and stop](deploy.md#restart-and-stop)). Never `Stop-ScheduledTask` while it works. |
| Backfill progress | `uv run stonks ingest backfill status --server http://127.0.0.1:8001` |
| Pause or resume the backfill | `uv run stonks ingest backfill pause --reason "..." --server http://127.0.0.1:8001`, then `resume` |
| Backup while it runs | `uv run stonks backup backup --server http://127.0.0.1:8001` |
| Run a job now | The console's Schedule page, or `POST /api/schedule/{job}/run-now` with the `in_process` scheduler backend |
| Is the scheduler running? | The Dashboard's Scheduler check, or `GET /api/schedule` (`hosted: true`) |

Rules for this setup:

- The app is the lake's only writer, and DuckDB lets no other process open the lake while it runs. CLI commands that use the lake go through `--server` or the API, or wait until the task is stopped.
- Commands for this app need `$env:STONKS_DATA_DIR` set to the same folder, and an admin's personal API token in `STONKS_CLI_TOKEN` when they call the app.
- Every restart goes through Prepare for restart (the drain, `POST /api/ops/drain`): new jobs are held, data jobs (ingest, ensure, top-up, calendars) park after the ticker in hand and keep the tickers left, the backfill finishes its unit and stops, a lab run is waited for (with `long_jobs = "checkpoint"` it parks after its current trial and never repeats a finished one), chat streams pause between two events, and new orders are refused until the update is over. A tick running or due, a submit window, the intraday engine or a restore refuses the drain. Once drained the app exits with code 75 and its launcher starts it again; held and parked work resumes and admins get one notice listing it. See [design/auto-deploy.md](design/auto-deploy.md#12-graceful-drain-restart-without-losing-anything).
- The task starts at sign-in, so the PC must stay on and signed in for the daily jobs.
- The start script sets `STONKS_SCHEDULER_BACKEND=in_process`, so the app runs the scheduled jobs. Without it no job fires on its own.
- A hard stop (or an out-of-memory kill) leaves the data update in flight marked running. The next start, and every health run, closes such rows as `interrupted`, so they never count as stuck.

### Stopping the app

A stop signal (SIGTERM: `docker stop`, `docker compose stop`, a service stop) no longer shuts the app down at once. `stonks serve` starts a drain, the same one as Prepare for restart, and leaves when every block is at a safe point.

```mermaid
flowchart LR
  sig[SIGTERM] --> begin{drain starts?}
  begin -- tick running --> begin
  begin -- yes --> wait[wait until drained]
  wait --> exit[drain exit: restart manifest saved]
  begin -. deadline .-> stop[normal shutdown]
  wait -. deadline or 2nd SIGTERM .-> stop
```

- The deadline is `[api] signal_drain_seconds` (env `STONKS_SIGNAL_DRAIN_SECONDS`), 540 seconds by default. Compose gives the api `stop_grace_period: 12m`, so Docker never kills it first.
- A drain refused by a running tick is asked again every second, so a stop never cuts a tick off.
- A second SIGTERM, Ctrl+C, or `signal_drain_seconds = 0` shuts down at once, as before.
- The drain shows with origin `signal`. Once drained the app leaves as a stopped process, never with the restart code 75, so Compose does not start the old image again.
- `stonks serve --reload` (development) keeps the old behaviour.

**Windows ends the session.** A Windows shutdown, restart or sign-out gives the app about 5 seconds. `stonks serve` listens for these console events (`src/stonks/app/session_end.py`). It starts a fast drain with origin `windows`: new work is held, the backfill and checkpoint and lab-type jobs park, and after at most 4.5 seconds it saves the restart manifest and leaves. Jobs still running then end as `interrupted by the PC`, not as a crash, and the next start resumes what parked. Whether the hidden app task gets these events is not yet proven on the PC (REQ-OPS-CD-61).

### Exit codes

Every `stonks` command ends with one of these codes, so a script or a scheduled task can tell what happened. `ExitCode` in `src/stonks/cli_common.py` is the same table, and a test keeps the two in step.

<!-- exit-codes:start -->
| Code | Meaning | What to do |
|---|---|---|
| `0` | It worked. | Nothing. |
| `1` | A check failed or the work did not finish, for example a failed health check, drift over tolerance, a refused job or an ingest that failed for every ticker. | Read the line the command printed. |
| `2` | The command line was wrong, or Stonks refused the input. | Fix the option or value it names. `--help` lists the options. |
| `3` | Busy: the running app holds the lake, or `stonks serve` could not start. | Use the console or the API, see [below](#commands-while-the-app-runs), or free the port. |
| `4` | `stonks ask` only: the answer waits for your yes or your choice. | Open the console page it prints. The command never says yes for you. |
| `75` | `stonks serve` drained for a restart, and its launcher starts it again. | Nothing. Only `stonks serve` uses it. |
| `130` | Stopped with Ctrl+C, also at a prompt. | Run it again. Long commands such as the backfill resume where they stopped. |
<!-- exit-codes:end -->

### Commands in scripts and scheduled tasks

A command never waits for an answer nobody can give. With no terminal it ends with code 2 and one line:

- A yes or no question needs `--yes` (`stonks plan confirm`). A delete always needs it.
- Typed words for real money and trading (`PLACE LIVE ORDER`, `RESUME TRADING`, `APPROVE TICKETS`, the stage name) need a person. No option skips them.
- A new password comes from `STONKS_AUTH_PASSWORD`.

### What a command prints

- Results go to stdout. Errors, questions, log lines and progress go to stderr, so `stonks registry list > list.txt` holds only the list.
- Every list and show command takes `--json`. It prints JSON on stdout and nothing else.
- A command that changes data first names its data folder on stderr: `data folder: C:\Git\Stonks\data`. [Which `.env` is read](container-env.md#which-env-is-read) says where the folder comes from.
- Color is only for a terminal. Set `NO_COLOR=1` to turn it off there too. A status is always a word, so nothing is lost.
- A command that takes longer than a few seconds prints a line on stderr every 8 seconds with its current step.
- Ctrl+C stops a command with code 130 and one line on what is kept and how to go on.

[Shell commands and API routes](cli-parity.md) lists which route does the same work as each command.

### Commands while the app runs

DuckDB lets one process write the lake. While `stonks serve` holds it, a command that writes the lake sends its work to the app and says so. Long work becomes a job on the Jobs page.

- Set `STONKS_CLI_TOKEN` to a personal API token. The app acts as that person, so leave `--user` out. Ingest, backfill, health and retention need an admin.
- An order on a book that trades real money needs a fresh second factor, which a token never has. Place it in the console.
- An option the app has no field for (`--workers`, `--json-out`, `universe refresh --as-of`) ends with code 3 and one line. It is never dropped in silence.
- Commands that only read the lake end with code 3. Read the same thing in the console or through the API. Commands that use only the state database run as usual.

### Delivery numbers (DORA)

The Deploys view shows the four DORA numbers for the last 30 days. For a month by month view, run this on the PC:

```bash
uv run python -m tools.dora_report              # the last 12 months, as a table
uv run python -m tools.dora_report --months 6 --json
```

It reads `history.jsonl` in the deploy home (`--home` picks another one) and never writes. Each row is a calendar month in UTC:

| Column | Meaning |
|---|---|
| Releases | Deploys that reached the app, failed ones included. Skipped, superseded, docs-only deploys and restarts do not count. |
| Lead time | Median time from the merge to main to the release running. |
| Failed and change failure rate | Releases the gate rolled back, that failed down, that someone rolled back by hand, or that a fix replaced within 24 hours. A fix is a deploy whose title starts with "Fix" or "Hotfix". |
| Time to restore | Median time from a failed release to the deploy or rollback that ended the failure. |

## The daily loop

```mermaid
flowchart LR
  I[ingest prices] --> T[tick] --> R[report]
  H[health, every 4 h]
  T --> N[alerts and notifications]
```

| Step | Command | What it does |
|------|---------|--------------|
| 1 | `uv run stonks ingest prices --tickers AAPL.US,MSFT.US` | Pulls the latest daily bars, checks them, upserts them. |
| 2 | `uv run stonks tick` | Scores active strategies, trades one book per portfolio from its subscriptions (`pf_default` follows every active strategy), advances the model books, runs the hooks. |
| 3 | `uv run stonks report` | Writes the HTML report (`data/reports/report.html` by default). |
| 4 | `uv run stonks health --notify` | Checks data freshness and stuck or failed runs. Exits 1 and alerts when unhealthy. |

Run `uv run stonks db init` after every upgrade, before the first tick. It applies new migrations to both stores.

### One tick at a time

- Only one real tick runs per install. The API, both schedulers and `stonks tick` share a lock file next to `state.sqlite` (`state.sqlite.tick.lock`). The system drops it when the process ends, so a crashed tick never leaves it stuck. A second start is refused with a sentence that names the running tick. The local scheduler records that as a skip with reason `tick_running`. Dry runs never take the lock.
- A model swap takes the same lock without waiting. While a real tick runs, or while the intraday engine runs a session that trades the strategy, the swap is refused (409) and the next tick or session trades the new version.
- Inside the app a real tick holds the `lake_write` lane while it runs, so no ingest commits between its reads. It waits for the lane at most `[production] lake_wait_seconds` (600 by default), then ends with a plain refusal. The in-app backfill gives way between chunks.
- Each phase of a tick has a time limit under `[production]`. A read past it is interrupted. Scoring past `signal_timeout_seconds` (3600) ends the tick with an error before anything trades. A portfolio past `book_timeout_seconds` (900) ends as `error`, sends no further order, and the next portfolio runs. Orders already sent stay in the ledger and the next tick syncs them. Every broker request has its own limit: `[brokers.ibkr] request_timeout_seconds` (quotes `snapshot_timeout_seconds`, 13, and the tickers that answered by then are used), `[connections.etoro] timeout_seconds` and `[brokers.alpaca] timeout_seconds` (20).
- Each book's tick summary lists the session of the bar every price came from (`bar_sessions`). When the scheduler's `ingest_prices` run for the tick's session did not succeed, the tick summary says so in one sentence (`prices_job`).
- A strategy that could not be scored is never read as "sell": what it owns is held (REQ-STRAT-XC-1). That covers a strategy that did not load, a sandbox worker that stopped, a model that is not installed, daily prices that stopped for every name more than 11 days ago, and an error on one ticker, which then holds only that ticker. The run sells none of it, buys nothing for that strategy, and the other strategies go on with what they own. A position belongs to the strategies that bought it, from the day the order fills. What is held counts toward the portfolio's limits, and in a portfolio that splits its money between strategies the part of the broken one waits for it. So the others may buy less, and an order cut for that has the rule `unscored` in the run's adjustments. Risk rules, protective stops and your own orders still act. A rule strategy that could not score one name still sells it at the strategy's own stop-loss, trailing stop or take-profit, because that needs only the price. The portfolio's summary lists it under `not_scored`, the owner gets the alert "Positions held" with the tickers, and the admins get one warning that names the strategies. A test book of that strategy keeps its positions too.
- A book with nothing to trade, such as a first-time user's portfolio with no follows, ends with the decision "nothing to trade", never an error.
- A portfolio can be archived only with no working orders, no waiting tickets and no live stage above `sim_paper`.
### What each tick records

- **Timings.** The tick summary holds `timings`: seconds per phase (signals, portfolios, models, hooks) and per book. A real tick that runs longer than `[production] tick_budget_minutes` (10) sends one warning to the admin alerts. It never stops the tick.
- **Settings.** Each `tick_runs` row stores `settings_hash`, the SHA-256 of the effective settings (TOML plus console overrides, secrets masked), and `settings_overrides_json`, the overrides in force. Two ticks with the same hash ran with the same settings.
- **Construction.** Each `portfolio_runs` row stores the book's constructor and knob values. Portfolio > Portfolios shows the latest run's knobs and the ones that changed since the run before.
- **P&L corrections.** When a later snapshot changes a past day's value (such as a rerun of that day), a `pnl_corrections` row records the old and new value, the writer and the time. The P&L reads the newest snapshot per day, so that day and the next recompute. Portfolio overview lists the corrected days. A split or dividend that reaches the lake after its ex-date also corrects a simulated book: each day from the ex-date to the night it is booked gets a `pnl_restatements` row with the old and new value, the cause, the ticker and the ex-date. The snapshots stay as they were, because the next run reads the book from them. A fill the broker reports late does not restate the day before it is booked.

### First run: the starter set

A fresh install has no strategy, so new traders would have nothing to follow. `stonks users bootstrap` also installs the starter set (skip it with `--no-starter`). `stonks starter install` does the same later, and so does `POST /api/starter/install` (traders and admins). The trading universe is a setting of the whole server, so only the shell or an admin's install sets it. It is safe to run again.

| Starter | What it does |
|---------|--------------|
| `starter_buy_and_hold` | Buys SPY once and holds it: the yardstick. |
| `starter_trend` | Carver's EWMAC trend following over the universe. |
| `starter_momentum` | Holds the fund that rose most over six months, skipping the last month. |

Each starter is registered **On trial**, like any lab result. It runs its own test book every trading run and needs the go-live check (or an audited override) before it is approved. Traders can follow a starter in Alerts only or Paper mode right away. The strategy list marks each one with a `starter` title and summary.

When no trading universe is set, the install also sets `production.universe` to ten liquid ETFs (SPY, QQQ, IWM, EFA, EEM, TLT, IEF, GLD, VNQ, XLE) as a console override. Load about two years of their prices once, for example `uv run stonks ingest prices --tickers SPY.US,QQQ.US,... --since 2024-10-01`. The daily ingest keeps them fresh.

Every step is safe to rerun: ingest upserts, the tick reuses client ids for the same `as_of` and skips orders already placed (and model books already evaluated), and health only opens or clears the operational halt. Times are UTC. `tick` defaults `--as-of` to today's UTC date and refuses a date older than its latest snapshot.

- `stonks tick --tickers ...` (or `--asset-class`) runs a scoped tick. It trades only those tickers and leaves every other holding alone, not even selling it. A tick over `[production].universe` still sells a holding that left the universe. Add `--full` to trade the whole book over those tickers. The CLI and the API tick job run the same code.
- When the broker fills less than an order asked for (a simulated buy scaled down to cash), the order row keeps the filled quantity. Its `status_reason` says what was asked for.

### How paper books fill

A paper book fills the way a backtest does (principle P21). The tick decides after the close, and the order fills at the open of the next session.

```mermaid
flowchart LR
  D[tick on day t: decide at the close] --> W[order working, nothing filled]
  W --> S[tick on day t+1: fill at the open of t+1]
  S --> N[then decide again at the close of t+1]
```

- The tick that decides records each order as working (`pending`, state `accepted`). The snapshot of that day holds no new fills.
- The next tick fills it before it decides. It uses the first daily bar of the ticker after the decision day, with the same fill model (`[backtest.execution]`) and cost model (`[backtest.costs]`) as a backtest: the open as the price, the participation cap on that bar's volume, the gap guard, limit orders against the bar's range.
- What the fill model leaves unfilled is cancelled with the reason "replaced by the next decision", as a backtest replaces its queue at each rebalance. The fill that did happen stays.
- An order the fill model refuses outright (the gap guard, a limit not reached, no cash) expires.
- A split between the decision and the fill rescales the order.
- A halt in force when the next tick runs holds the working orders it blocks: all of them under `all`, those that do not reduce a position under `buys`. They are cancelled unfilled, as the kill switch cancels working orders at a broker.
- The fill is booked by the next tick, not by a job after the open. The daily bar with that open is only in the lake after the session's price ingest.
- `[production] paper_fills = "close"` keeps the old rule: fill at once at the latest close. Books at a broker are not affected. They send before the next open (tickets and the submit window).
- `tests/integration/test_paper_fill_parity.py` runs one strategy through the paper tick day by day and through a backtest, and checks the fills are the same, a capped partial fill included.

## Scheduler

The built-in scheduler runs the loop on the exchange calendar, catches up missed runs, alerts on missed deadlines and pings an external monitor.

```bash
uv run python -m stonks.scheduling run          # run until Ctrl+C / SIGTERM
uv run python -m stonks.scheduling next         # each job's next fire time
uv run python -m stonks.scheduling runs         # recent runs and their status
uv run python -m stonks.scheduling run-now tick --as-of 2026-09-25 --reason "missed the fire"
uv run python -m stonks.scheduling check        # deadline check once; exit 1 on a miss
uv run python -m stonks.scheduling metrics      # Prometheus text metrics
```

Run exactly one, as a long-lived process (systemd unit, Windows service, or the `scheduler` container). It acts as `service:scheduler`. A second `run` finds `scheduler.lock` taken and exits with code 2.

### Default jobs

| Job | When | Deadline |
|-----|------|----------|
| `universes_refresh`: refresh stored universes and fill their recent bars | close + 20 min | none |
| `ingest_metadata`: splits, dividends and company details for the universe and every held ticker, from EODHD on a paid plan and from Yahoo otherwise | close + 25 min | 60 min |
| `ingest_prices`: last 7 days of daily bars for `[production].universe`, every held ticker, every ticker a plan buys, and tickers with a price alert or on a watchlist (see [What the daily ingest covers](#what-the-daily-ingest-covers)) | close + 30 min | 60 min |
| `ingest_borrow`: IBKR's short stock files into `borrow_rates` (`[sources.ibkr_borrow] markets`) | close + 35 min | none |
| `account_cleanup`: delete accounts never confirmed, expired data exports, old sign-up limits and spent links ([signup.md](signup.md)) | 04:30 UTC daily | none |
| `retention`: delete log files after 90 days, quarantined bars and ingest rows after 2 years, warn then erase accounts dormant 24 months; never the audit log, trades or bars ([retention.md](retention.md)) | 04:45 UTC daily | none |
| `api_housekeeping`: delete finished jobs older than 30 days (their ids then answer `job_expired`) and Idempotency-Key answers older than 24 hours, and tell people about API tokens that expire within 7 days ([security.md](security.md)) | 04:45 UTC daily | none |
| `price_alerts`: every person's price alerts against the new closes | close + 40 min | none |
| `price_alerts_intraday`: the alerts of the data key's holder on the latest 1m bars, for a stream that runs in its own process. It skips while `[streaming] enabled = false`, and with `[streaming] run_in_app` (the default), since the app then checks them itself every few seconds | every minute | none |
| `notification_digest`: every daily summary whose local time has passed | every 15 min | none |
| `screen_alerts`: every due saved-screen alert on the new closes | close + 42 min | none |
| `plans`: the [regular investing](regular-investing.md) plans of the day: the deposit and the buys on a simulated portfolio, the list to buy by hand, or the order tickets at a broker. A date that has to wait for a running trading run stays open for the next one | close + 43 min | none |
| `price_check`: held and signalled tickers against a second source (see Second-source price check) | close + 42 min | none |
| `tick` | close + 45 min | 60 min |
| `futures_roll`: marks each paper futures book on the day's closes and rolls or closes what is due (see [Futures](futures.md)). It skips while no portfolio has one | close + 50 min | none |
| `report`: `reports/latest.html` next to the state DB | close + 90 min | none |
| `health`: checks, and opens or clears the operational halt | every 4 hours | none |
| `backup`: `[backup]` target and retention | 05:00 UTC daily | 120 min |
| `offsite_backup`: the newest backup, encrypted, to the `[backup.offsite]` bucket (see [Backups off the machine](#backups-off-the-machine)); skips while it is off | 05:45 UTC daily | 240 min |
| `restore_drill`: restore the newest copy from the bucket, or the newest local backup while off-machine backup is off, into a scratch folder, timed against the RTO. It runs when the last drill is 30 days old | Sunday 06:30 UTC | none |
| `connections_sync`: broker connections whose sync is due | every 5 minutes | none |
| `sample_check`: a random sample of stored prices, splits, dividends and statement values against a second source, both match rates stored, an alert to the admins under 99% or 97% (see [EDGAR](edgar.md#sample-check-against-a-second-source)). It runs when the last run is 28 days old and skips while `[production.sample_check]` is off | Sunday 07:30 UTC | none |
| `trial_reruns`: every strategy on trial, and each approved one somebody follows on paper, runs again over its days since it went on trial with today's data. It counts no look, and a past day that revised data moved is kept with its old and new value (see [Strategies](strategies/README.md#checked-again-every-week)) | Saturday 09:00 UTC | none |
| `record_timestamps`: an outside timestamp for the newest sealed entry of each record whose owner turned them on (see Declared and sealed records); skips while none has | every hour | none |
| `exchange_checks`: ask each crypto exchange what its connected keys may do and read the EU register of crypto firms again, stop orders where needed and alert the owner ([crypto exchanges](design/crypto-exchanges.md)); skips with no exchange connection | every 6 hours | none |
| `record_updates`: writes each public record again once after each month end, whatever its result (see [Public records](public-records.md)); skips while none is public | 06:00 UTC daily | none |
| `broker_health`: probes each IB Gateway (see Live trading) | every 5 minutes | none |
| `ibkr_reauth_reminder`: push to approve the weekly IBKR login | Sunday 18:00 New York | none |
| `live_sod_check`: reconcile each live portfolio with its broker (see Live trading) | open - 60 min | none |
| `live_eod_check`: the same after the close, before the tick decides | close + 15 min | none |
| `calendars_refresh`: earnings, dividend and economic calendars, then the event alerts (see [calendars](calendars.md)) | 06:00 UTC daily | none |
| `model_retrain`: refit strategies that learn from data into candidate versions (see [Model lifecycle](model-lifecycle.md)) | Saturday 06:00 UTC | none |
| `lab_verify`: rerun each active strategy's lab result on today's data and alert when a restatement moved it (see [Strategy lab](blocks/03_strategy_lab.md#lab-verify-roadmap-239)) | Sunday 07:00 UTC | none |
| `ideas_recheck`: run each built-in idea not checked for 30 days on current data, at most 10 a run, and alert when a result moved (see [Built-in ideas](strategies/ideas.md#checked-again-every-month)) | Sunday 09:00 UTC | none |
| `live_submit`: send approved order tickets (see Live trading) | open - 20 min | none |
| `live_submit_recheck`, `live_submit_last_check`: check the held tickets again | open - 12 min, open - 5 min | none |
| `live_submit_europe`, `live_submit_europe_last_check`: send the tickets of European listings, each in its own exchange's window | Xetra open - 20 min, - 5 min | none |
| `crypto_live_submit`, `crypto_live_submit_recheck`, `crypto_live_submit_last_check`: send the coin tickets in their own window after the 00:00 UTC close, on every day (see Live trading) | 00:10, 00:45 and 01:45 UTC daily | none |
| `crypto_reconcile`: reconcile each real-money portfolio that holds coins with its broker, weekends and holidays included. Skips while none holds a coin | 00:20 UTC daily | none |
| `live_stops`: protective stops for the entries the opening auction filled (see Protective stops) | open + 30 min | none |
| `stop_watch`: alerts the owner of a real-money entry with no confirmed stop an hour after its fill (see Protective stops) | every 5 minutes | none |
| `options_live`: book option assignments, plan expiry closes and rolls as held tickets (see Live options) | close + 55 min | none |
| `options_strategies`: one day of every running options strategy, on paper or as tickets that wait (see Options strategies that run each day); skips while none runs | close + 110 min | none |
| `controls_review`: remind the admins of the quarterly controls review until it is signed off (see [Controls review](#controls-review)) | Monday 08:00 UTC | none |
| `lab_stalls`: alert the owner and the admins, once, of a lab job with no progress for 30 minutes (see [Lab governance](#lab-governance)) | every 10 minutes | none |
| `platform_alerts`: send the platform monitor's warnings and a stale-backup warning to the admins, once per episode; skips with no monitor token or during a deploy ([monitoring.md](monitoring.md#alerts)) | every 5 minutes | none |
| `data_plan_reminders`: tell the admins 30, 7 and 1 days before a data plan's recorded end date, once per mark (see [Data plan](#data-plan-end-date)). It skips while no end date is set | 08:20 UTC | none |
| `strategy_reviews`: alert the admins, once per due date, of an approved strategy due for its periodic review (see [Lab governance](#lab-governance)), and record the hash of artifacts stored before hashes were kept | 08:15 UTC | none |
| `ingest_funds`: the holdings list of every fund held in any portfolio into `fund_holdings` (see [look-through](look-through.md)). Skips on the free EODHD plan and when no fund is held | Saturday 04:30 UTC | none |
| `ingest_fx`: the exchange rates the portfolios need into `fx_rates` (see [tax](tax.md#fx-rates)). Skips while every holding is in its portfolio's base currency | 02:30 UTC | none |
| `estimates_refresh`: the analyst estimates of the common stocks in every stored index universe whose last refresh is a week old, never asked first. It uses at most `[ingest.estimates] max_calls_per_day` (2,000, 10 a name) and always leaves `keep_free_share` (20%) of the day's vendor calls free. Each refresh that changes an estimate is kept as a version, so estimate factors build a point-in-time history. Skips on the free EODHD plan | daily 05:30 UTC | none |
| `pnl_agreement`: compare each book's realised P&L of the year in the journal, in tax (before wash sales, oldest lots first) and in the period report, per trade currency and in the book's own currency, synced and imported trades included, and alert the admins, once a day, when they differ by a cent or more. Nothing changes | 05:15 UTC | none |
| `slo_report`: warn the admins when a quarter's error budget is spent, once per service level, and send the 28-day results once a week ([slo.md](slo.md)) | 08:30 UTC | none |
| `options_expiry_watch`: alert on a short option still in the money on its expiry day (see Live options) | close - 60 min | none |
| `live_gate_days`: the live stages' gate metrics for the session, the real-money record's three returns and the gap between them split by cause (see Live trading) | close + 75 min | none |
| `live_margin`: the margin cushion of each margin account, with an alert when it is thin (see Margin accounts) | every 30 minutes | none |
| `algo_slices`: sends the due child slices of TWAP and VWAP orders Stonks works itself (see [execution algos](execution-algos.md)) | every 5 minutes | none |
| `halt_cancels`: sends the cancels the kill switch could not send while the broker gateway was down | every 2 minutes | none |
| `engine_start`: start the intraday engine, only when a portfolio trades during the day (see [intraday](design/intraday.md)) | open - 15 min | none |
| `stream_final`: replace the day's streamed minutes with the vendor's final ones | 04:15 UTC daily | none |
| `engine_stop`: ask the intraday engine to stop, and wait for it. Its working orders end then | close + 10 min | none |

Session jobs run on NYSE trading days. `price_check` skips while `[production.price_check] enabled = false`. The two engine jobs skip while `[engine] enabled = false`. While `[production.options] live = false` the two live options jobs still look after open positions and open nothing. The IB Gateway jobs skip while `[brokers.ibkr.gateways]` is empty (the two reconcile checks also while no gateway lists a portfolio, and `live_margin` while no portfolio has a margin profile). `ingest_metadata` picks its source by itself: EODHD with a key and a paid plan in `[ensure.plans]`, else Yahoo, since the free EODHD plan has no metadata (see [Splits and dividends](#splits-and-dividends)). `ingest_prices` reads EODHD once `EODHD_API_KEY` is set, and Yahoo while it is not, so an install with no key still gets its daily bars. A `source` param picks one for good.

The scheduler also runs the notification delivery worker (`[scheduler].deliver_notifications`, on by default). Don't add a cron `deliver` next to it.

`stonks serve` runs the delivery worker too while no scheduler delivers (`[notify] deliver_in_serve`). `auto`, the default, runs it when serve hosts no scheduler. Before each pass it checks the scheduler lock and sends nothing while a `stonks schedule run` holds it. So serve steps back when the scheduler starts after it, as in the Compose file, and takes over when the scheduler stops. `on` always runs it and `off` never does. Each worker claims its deliveries with a lease and its own token, so two workers never send one twice.

Listing any `[[scheduler.jobs]]` in the config replaces the whole default list:

```toml
[scheduler]
catch_up = "latest"          # none | latest | all
max_catch_up_runs = 3
catch_up_window_hours = 72

[[scheduler.jobs]]
name = "tick"
action = "tick"
deadline_minutes = 60
ping_url_env = "STONKS_PING_TICK"      # healthchecks.io-style URL, kept in .env
trigger = { type = "session", calendar = "XNYS", anchor = "close", offset_minutes = 45 }

[[scheduler.jobs]]
name = "crypto_tick"
action = "tick"
params = { tickers = ["BTC-USD.CC", "ETH-USD.CC"] }
trigger = { type = "daily", at = "00:30", timezone = "UTC" }
```

A job with its own `tickers`, like `crypto_tick`, runs a scoped tick: holdings outside its tickers are marked but never traded. A scheduled tick also buys a ticker only when the lake holds the bar of its latest session that closed by the fire time. When the price ingest failed, the tick still marks and sells, but buys nothing. (`crypto_tick` at 00:30 UTC needs the previous day's bar.)

Triggers:

- `session`: minutes after (or before) a calendar's `open` or `close`, on its trading days. The run is for that session's date.
- `daily`: a wall-clock time in an IANA time zone, optionally only on `weekdays` or a `calendar`'s trading days. DST gaps and repeats run once.
- `interval`: every `every_minutes` on a fixed grid from midnight UTC.

### What the daily ingest covers

`ingest_prices` and `ingest_metadata` take the production universe, then every ticker held in a portfolio that is not archived (a held option counts as its underlying) and every ticker a regular investing plan buys. `ingest_prices` also takes tickers with a price alert and then tickers on watchlists, short lists first, at most 1,000 of them. Set `params.max_watched` on the job to change that (0 leaves them out). Nothing is added past `[ingest.requests] max_tickers`, and the log says how many were left out. A job with its own `params.tickers` covers only those.

### Market calendars

Sessions come from `exchange_calendars` (wrapped in `scheduling/calendar.py`), with holidays, early closes and DST. Tickers map to calendars by suffix: `.US` is NYSE, `.LSE` London, `.XETRA` Xetra, `.COMM` CME, `.GBOND` a 24/5 calendar, and crypto (`.CC` or asset class `crypto`) trades 24/7. The tick and price ingest skip a day on which nothing in the universe trades. Turn that off per job with `params = { skip_closed_days = false }`.

### Backends

DuckDB allows one writer per lake, so `[scheduler].backend` picks where jobs run:

| Backend | Jobs run | Use when |
|---------|----------|----------|
| `api` | Through the running API (`POST /api/ingest/runs`, `POST /api/ticks`, then polling `GET /api/jobs/{id}`). Never opens the lake. | `stonks serve` runs, as in the Compose stack. |
| `in_process` | Inside the API process, on its job runner. | A single-process install. `stonks serve` starts and stops it with the app. |
| `local` | In the scheduler process, opening the stores like the CLI. | Nothing else holds the lake. |

`auto` (default) picks `api` when `STONKS_API_URL` or `[scheduler].api_url` is set, else `local`. `STONKS_SCHEDULER_BACKEND` (`auto`, `api`, `in_process` or `local`) overrides `[scheduler].backend`. When `stonks serve` resolves to `local` and no scheduler has a fresh heartbeat, it logs `scheduler.none` at start. The `api` backend sends `STONKS_API_TOKEN`, only over https, to loopback, or to hosts in `[scheduler].api_trusted_hosts` or the comma-separated `STONKS_API_TRUSTED_HOSTS` (Compose sets `api`).

### When a data provider is down

An ingest that gets no answer from its source (a timeout, a server error, an unreadable answer) for five tickers in a row stops instead of waiting on every other ticker. The fifth try is the last ticker of the list, so a bad stretch of tickers does not look like an outage. With a fallback source, a primary that is down is skipped and asked again now and then. The run ends `error` with "The data provider is not answering, so the update stopped.", keeps every ticker stored before that, and counts the ones not tried as failed. The next run asks for them.

### Runs and catch-up

Each fire is one `scheduled_runs` row keyed by job and run key (session date, local date, or UTC instant), so a fire never runs twice, even across restarts or two schedulers. At start, `catch_up` decides what happens to fires missed within `catch_up_window_hours`: `none` drops them, `latest` (default) runs the newest, `all` runs up to `max_catch_up_runs`, oldest first. A job that never ran has nothing to catch up.

The daily `retention` job removes old run records: after 120 days, and after 7 days when a job that fires all day had nothing to do. Runs that could trade stay, and so does the newest run of each job ([retention.md](retention.md)). `uv run stonks retention run --dry-run` counts what would go. The state file does not shrink, it fills the freed space again.

**Retries.** The idempotent data jobs (`ingest_prices`, `ingest_metadata`, `calendars_refresh`, `universes_refresh`) have `retries = 3`: a failed try runs again after 30 s, then 2 min, then 5 min (`[scheduler] retry_backoff_seconds`, the last value repeats). A retry is skipped when it could not finish before the job's `deadline_minutes`. The run stays one `scheduled_runs` row with `attempts` in its detail, and only the last failed try alerts. An action that already sent its own alert is not retried. `ingest_prices` also has `retry_outages`: when the data provider does not answer at all, it goes on past those tries, waiting 5 minutes each time, until its deadline. Other jobs, the tick and every order job among them, are never retried on their own; a failed run alerts and you rerun it with `run-now`. If the scheduler stops while an API job runs, the job keeps going in the API; check `GET /api/jobs/{id}` before rerunning.

**A crash or a power cut.** A run cut off with its process is marked `failed` ("interrupted") at the next start. Jobs that may run twice for the same day then start again under the same row, within `catch_up_window_hours`: those with `retries`, the `tick`, `price_alerts`, `screen_alerts` and `price_check`. The cut off run counts as a try, so a run that takes the process down with it does not do so for ever: a job without retries starts again once. The newest fire wins, as in the catch-up, and `catch_up = "none"` starts nothing again. Any other cut off run sends the usual "scheduled job failed" alert at the start, unless the job fires again within the hour. A job can set `repeat_interrupted` to true or false. Never set it to true for a job that sends orders.

**An app that does not answer.** A scheduler with the `api` backend keeps asking about the same job for 10 minutes when the app gives no answer or says 502, 503 or 504, so a short restart of the app does not fail the run. After that the try fails and names the job, which may still be running. A retry first waits for that same job, and starts a new one only when the app no longer has it or it ended without its work done. So a retry never doubles the calls to the data provider.

**Late runs.** A PC that wakes from sleep runs the newest missed fire of each job at once. A job with `late_grace_minutes` skips it when it is later than that, with `missed_window` in the detail of the row. By default these are `engine_start` and `briefing_pre_open` (not after the open) and `briefing_post_close` (4 hours). The other jobs are useful late, `live_stops` above all, and an order ticket has an expiry of its own. The `missed_fires` health check warns about both.

**Restarts.** While the app prepares to restart, a run at work is waited for. A run that only waits, for a job the restart holds back or for its next retry, gives way instead. Its row reads `skipped` with `paused_for_restart` and `rerun` in its detail. It starts again under the same row after the restart, or when the restart is called off, and goes on with what was left. `universes_refresh` does not do the finished universes again. This holds for `catch_up = "none"` too, within `catch_up_window_hours`.

**Time limits.** Every run has one. A job's own `timeout_minutes` applies when it is shorter than `[scheduler] job_timeout_minutes` (180). Past the limit the run is recorded `failed` with `timed_out` in its detail, one alert goes out, and the scheduler moves on to the next job. At its limit a price or metadata ingest is asked to stop: it keeps what it stored, ends, and frees the lake for the next job. Python cannot stop any other action, so it keeps going in the background. The job's next fire is skipped ("previous_run_still_running") until it ends. A timed out run is not retried.

**Trading lane.** The scheduler runs jobs one at a time on two lanes. `ingest_metadata`, `ingest_prices`, `price_alerts`, `price_check`, `plans`, `tick` and `live_submit` (`[scheduler] trading_actions`) run on the `trading` lane, its own thread, in that order: a slow price ingest holds the others back, so none of them reads yesterday's prices. A list of your own in `trading_actions` replaces this one. By default `ingest_metadata` stops after 60 minutes, `price_alerts` and `plans` after 10 and `price_check` after 20, so a source that hangs lets the tick go on. Everything else (backups, the backfill top-up, lab checks, reports) runs on the `general` lane. A long backup therefore never delays the tick. A job may name its lane with `lane = "trading"` or `lane = "general"`. The `local` backend writes the lake from the scheduler process with nothing else to keep two writers apart, so there the lanes take turns on one thread. Inside `stonks serve` the scheduled metadata and price ingests also go first on the `lake_write` job lane: each starts as soon as the lake write running now ends, ahead of older waiting writes such as a lab ensure.

A tick killed mid-run (container stop, out of memory, reboot) leaves its `tick_runs` row at `running`, and the `stuck_ticks` check then holds the operational buy halt. The next start of the process that runs ticks (`stonks serve`, or the `local` scheduler) closes such rows as `error` ("interrupted"). Each running row names the host and process that run it, so a tick that is still running (a CLI tick, say) is left alone. A row from another host is closed once it is 12 hours old. The next health run then clears the halt. Run `stonks health` to clear it at once. The scheduler starts the cut off tick again. A same-day rerun of the tick is safe.

### Dead-man checks

- **Deadlines.** A watchdog checks every `watchdog_seconds` that each job with `deadline_minutes` succeeded (or was skipped) in time. A miss sends one error alert, recorded in `scheduler_deadline_alerts` so restarts don't repeat it. A job that has never run (just added or switched on) is only watched from the scheduler's start.
- **Missed trading run on Today.** A trading run that has not finished 15 minutes after its due time shows on Today with the reason (did not start, still running or failed). `GET /api/schedule` carries it as `missed_trading_run`.
- **Pings.** With `ping_url_env`, a job POSTs `<url>/start`, then `<url>` or `<url>/fail`. The external monitor alerts when pings stop, which also covers a dead scheduler or server. Logs show only `scheme://host/***`. The run id goes along as a UUID (`rid`), so the monitor pairs a start with its end.
- **The scheduler's own ping.** With `HC_PING_SCHEDULER` in `.env`, the scheduler calls that URL every `alive_ping_minutes` (5) right after it wrote its heartbeat. When the machine is off, asleep or crashed, or the scheduler stopped, the calls stop and the outside service alerts (REQ-OPS-HLT-10). Set it up with [deploy.md, Outside check](deploy.md#outside-check).
- **Engine dead-man.** The same watchdog checks each live intraday engine. When no bar close was dispatched for `[streaming.monitor] deadman_minutes` (5) while the engine's market is open, it sends one error alert per silent stretch. Silence counts from the last bar close, the engine's start or today's open, whichever is latest. A stopped engine or a closed market never alerts. The alert is recorded in `scheduler_deadline_alerts` as job `engine:<id>`, so restarts don't repeat it. `python -m stonks.scheduling check` runs it once too.

## Health and metrics

`stonks health` exits 0 when healthy and 1 otherwise. A warning shows as `warn` and keeps exit code 0. Thresholds are under `[production.health]`:

| Check (console name) | Fails when | Setting (default) |
|-------|------------|---------|
| `freshness:<ticker>` (Price data is up to date) | More than N sessions of the ticker's own exchange are missing, or there is no daily bar. A session counts once it closed 26 hours ago and a daily update ran after it, so holidays and weekends never count. An exchange without a known calendar falls back to calendar days. It opens the operational halt once the last bar is also older than `max_bar_age_days`, so one late ticker or a short outage stops nobody else. | `max_missed_sessions` (0), else `max_bar_age_days` (4) |
| `coin_freshness:<ticker>` | A coin that a real-money portfolio holds has no daily bar from the last N days, weekends included. It alerts but never opens the operational halt. | `max_coin_bar_age_days` (2) |
| `stuck_ticks` (Stuck trading runs) | A tick has been `running` for more than N minutes. | `stuck_tick_minutes` (60) |
| `stuck_ingest_runs` (Stuck data updates) | An ingest whose process still runs it has made no progress (no heartbeat) for more than N minutes. A long ingest that keeps going is not stuck. Rows left by a process that died are closed as `interrupted` instead (at start and on every health run). | `stuck_ingest_minutes` (180) |
| `ingest_failures` (Recent data update failures) | An ingest failed in the last N hours. | `ingest_failure_lookback_hours` (24) |
| `var_violations` (Risk estimate accuracy) | A portfolio's rolling 95% VaR violation ratio is outside 0.5 to 1.5, after at least 60 scored days. It never opens a halt. | see Live risk below |
| `lab_queue` (Lab workers) | Lab worker jobs waited more than N minutes with no live worker, or a running one lost its worker. It never opens a halt. | `stuck_lab_queue_minutes` (30) |
| `signup_email` (Sign-up email) | Fails when an admin set sign-up to Open (`[accounts.signup] mode = "open"`) and this server can't send the verification email, so `stonks health` exits 1 (REQ-OPS-DEP-24). With sign-up unset or Approval an admin approves every new account, so the same problem is only a warning. It is added after the operational halt is decided, so trading never stops for mail. | [signup.md](signup.md) |
| `signup_waiting` (Accounts waiting) | A warning: an account waited more than 48 hours for approval, or the proxy setup looks wrong. | [signup.md](signup.md) |
| `broker:<gateway>` (Broker gateway) | The IB Gateway did not answer the latest `broker_health` check. It never opens the operational halt. | `[brokers.ibkr.health]` |
| `disk_space` (Disk space) | The disk that holds the lake has less than N percent or less than N GB free, on every install, Windows included. It never opens the operational halt. Free space with [runbooks/disk-full.md](runbooks/disk-full.md). | `min_free_disk_pct` (15), `min_free_disk_gb` (20), both also in System, Settings |
| `scheduler_heartbeat` (Scheduler heartbeat) | A scheduler has run here and its heartbeat is older than N minutes, or it stopped. The heartbeat has its own thread, so a long job keeps it fresh. No check with `[scheduler] enabled = false`. It never opens the operational halt (REQ-OPS-HLT-14). | `scheduler_heartbeat_minutes` (5) |
| `missed_fires` (Late scheduled runs) | A warning: a scheduled run in the last N hours started more than M minutes after its time. The usual cause is a PC that slept or an app that was down (REQ-OPS-DEP-20). | `late_fire_lookback_hours` (24), `late_fire_minutes` (30) |
| `outside_watch` (Outside check) | A warning: a scheduler runs here and `HC_PING_SCHEDULER` is not set, so nothing outside the machine notices when it is off (REQ-OPS-HLT-10). It says only that an address is set, the outside service shows whether the calls arrive. | [deploy.md](deploy.md#outside-check) |
| `access_rates` (Sign-ups and failed sign-ins) | Always shows sign-ups and failed sign-ins in the last 24 hours. A warning at N failed sign-ins (REQ-QUAL-OBS-6). | `failed_signin_warn_per_day` (50) |
| `vendor_budget` (Data calls left today) | Always shows the vendor calls left today under `[ingest.backfill] daily_budget` and the vendor's own limit. A warning at zero (REQ-QUAL-OBS-6). | `[ingest.backfill]` |
| `deputy` (Someone else can stop trading) | A warning while a portfolio trades real money and no active deputy with a second factor is named, or none signed in for this many days (REQ-OPS-ABS-1). It never names the person. | `deputy_sign_in_days` (90) |
| `deputy_practice` (Practice stop) | A warning while a portfolio trades real money and the deputy never practised a stop on a paper portfolio, or not for this many days (REQ-OPS-ABS-6). | `deputy_practice_days` (365) |
| `deploys` (Automatic updates) | A warning while automatic deploys are on and an update failed and left the app stopped, updates waited more than a day, or the deployer is silent. `stonks health` shows it too (REQ-OPS-CD-39). | `[deploy]` |
| `mail_domain` (Mail address setup) | A warning: the domain of `STONKS_SMTP_FROM` has no SPF, DKIM or DMARC record in DNS (REQ-QUAL-OPEN-26). Read in the background every 6 hours. A DNS failure never warns. No check while email is not set up. | [signup.md](signup.md) |
| `power` (Power) | A warning: the machine runs on its battery or UPS, or `expect_power_backup` is on and the system sees none (REQ-QUAL-PORT-7). Connect the UPS by USB so the system sees it. | `expect_power_backup` (false), `STONKS_EXPECT_POWER_BACKUP` |
| `disk_encryption` (Disk encryption) | A warning, for admins only: a disk that holds the market data or the state database is not encrypted, or its encryption is paused (REQ-QUAL-THR-3). Turn on BitLocker or device encryption in the Windows settings, and keep the recovery key away from the PC. Read in the background every 6 hours. No check where the machine cannot tell, such as inside a container. It never opens a halt. | none |
| `notification_backlog` (Notifications waiting) | A notification has been due for more than N minutes. Rows held by quiet hours or a retry are not due yet. It never opens a halt. | `delivery_waiting_minutes` (5) |
| `notification_worker` (Notification sender) | No delivery worker ran for N minutes. A warning while nothing waits, and fine on a machine where none ever ran and nothing waits. It never opens a halt. | `delivery_waiting_minutes` (5) |
| `notification_dead` (Notifications given up) | A delivery went dead in the last 24 hours, counted per channel. Always a warning. | none |
| `notification_channel_push`, `notification_channel_email`, `notification_channel_telegram` (Push notifications, Alert email, Telegram) | The install cannot send on that channel: no VAPID keys (or keys that are not a pair), no SMTP host and sender, no bot token, or a bot token Telegram refused. Always a warning: an install may run on the in-app feed alone (REQ-NOTIF-OPS-6). | environment |
| `notification_push_old_key` (Devices on an old push key) | Live push devices still subscribed with an older VAPID public key. Each moves to the new key without a prompt the next time it opens the console. Always a warning (REQ-NOTIF-PUSH-13). | none |
| `lake_open` (Market data file) | DuckDB cannot open the lake file. The detail names the file and why: damaged, written by a newer DuckDB, or held by another process. It opens the operational halt, and while it fails no halt clears, since nobody can say the data is fresh. The checks that read the lake are left out until it opens. | none |
| `backfill_stalled` (Backfill is moving) | A running backfill stored nothing for more than N minutes, waits on purpose (the budget reset) left out. It never opens the operational halt. See [backfill.md](backfill.md#when-it-stalls). | `stalled_backfill_minutes` (90) |
| `data_job:<job>` (Scheduled update) | A scheduled data job (prices, metadata, universes, calendars, borrow) last succeeded more than N days ago, or its newest run failed. A warning: it never makes the report unhealthy. The watchdog sends the alert for a missed run. The Data page shows the same ages (`GET /api/data/jobs`). | `max_data_job_age_days` (4) |
| `offsite_immutable` (Locked off-site copy) | A warning while `[backup.offsite]` is on and `lock_days` is 0: the copies in the bucket can be deleted with the app's key (REQ-OPS-BAK-15). See [Backups off the machine](#backups-off-the-machine). | `lock_days` (0) |
| `key_locations` (Where the keys are kept) | A warning: nobody recorded where the keys are kept, or the last confirmation is older than N days. It never names the place. See [Where the keys are kept](#where-the-keys-are-kept). | `key_location_confirm_days` (365) |
| `clock` (Server clock) | The server clock is more than N seconds off a time server (NTP). A time server that does not answer is a warning. `stonks serve` also asks once at start and logs a skew. It never opens the operational halt. Empty `clock_server` turns it off. See [runbooks/health-check-failed.md](runbooks/health-check-failed.md). | `clock_server` (`pool.ntp.org`), `max_clock_skew_seconds` (2) |

On a fresh install (no bar in the lake and no trading run yet) each `freshness:<ticker>` check is a warning that says "no data yet" and names the first data update, so the report stays healthy and no halt opens.

`risk_halts` (Trading stops) lists the halts in force and fails while one is. Passing `var_violations` says `not enough days yet` until a portfolio has enough scored days, and `within band` after; the console shows the first as "Not enough data yet". The console's Health page gives every check its name, a one-line meaning and the detail in plain words (`health-state.ts`), and admins get a link to act on a failing one.

### Degraded, not failed (P49)

Some parts of the app keep serving while they are slow or down. The report lists each one under `degraded_blocks` with a plain sentence, sets `degraded`, and stays 200 with `healthy` unchanged. A degraded block never opens a halt. The console's Health page shows them under "Slow or offline".

| Block | Listed when | Setting (default) |
|-------|-------------|-------------------|
| `lake` | The lake file does not open. See [A lake that does not open](#a-lake-that-does-not-open). | none |
| `backfill_status` | The backfill status read runs past its wait or failed, so the counts shown are older. The sentence gives their age. | none |
| `state_queries` | A state database query took longer than 1 s in the last N minutes. | `slow_query_window_minutes` (15) |
| `assistant_model` | The assistant is on and its model endpoint does not answer `GET /models`. Pinged at most once a minute. | `[assistant]` |
| `lab_job` | A running lab job has not started or changed its progress for N minutes. | `stalled_lab_job_minutes` (30) |
| `backfill` | The last backfill run in the app stopped with an error. What it stored is kept. | none |
| `lab` | The last 3 lab jobs in a row crashed within 24 hours. | none |
| `notifications` | Most recent sends on a channel failed, or they wait too long. One entry per channel. | `[status_board]` `delivery_*` |
| `streaming` | `[streaming]` is on and a live engine stopped reporting, or its price stream is down. | `[streaming.monitor] stale_after_seconds` (120) |

Each check waits at most 2 s and then serves its last result. `GET /api/health` adds only the `degraded` flag, from the last results, so the probe never waits on a check.

**Slow reads.** The routes over a slow source (coverage, summaries, the health report, live risk and margin, the IB Gateways) answer within `[api] slow_read_wait_seconds` (3). A read that takes longer goes on in the background, once however many people ask. Meanwhile the route sends the last answer, up to an hour old, with its age in the `X-Stonks-Age-Seconds` header. With no answer yet it sends 503 `still_reading` with `Retry-After`. The console asks again by itself, and says when figures are old. The list is in `src/stonks/api/slow_reads.py`.

### A damaged bar file

A power cut or a failing disk can leave one Parquet bar file that nobody can read. It costs one ticker, not the whole update:

- The other tickers keep their prices, and the daily run goes on for them. A book that holds the ticker fails its run, because it cannot be valued without a price. A strategy that reads the bars of all its tickers in one query has no new signals until the file is back.
- `freshness:<ticker>` fails and says that a bar file is damaged. Like a ticker with no bars, it opens the operational halt, which stops new buys in every book and clears by itself once the file is back.
- The next daily price update fetches the whole series of that ticker again and writes the file anew. The damaged file moves to `<lake dir>/bars/_damaged/`, so nothing is lost. You can delete it once the ticker is healthy.
- When the source no longer has the whole year, the file stays where it is and the ticker keeps failing. Restore that one file from a backup (`lake/bars/interval=1d/ticker=<ticker>/year=<year>/`) while the app is stopped.
- Intraday updates fetch only the last days, so they do not repair a file by themselves. Run a backfill or a lab run with `--ensure-data` over the whole year, or restore the file from a backup.

### A lake that does not open

`stonks serve` starts even when DuckDB cannot open `lake.duckdb`. Sign-in, settings, orders already stored and everything else in the state database keep working. Whatever reads market data answers HTTP 503 (`lake_unavailable`) with the file and the reason, the `lake_open` check fails, and `GET /api/health/ready` answers 503.

The app tries the file again by itself, at most every 15 seconds, so fixing the file needs no restart. What to do depends on the reason:

- **Another process has it open.** Close that process (often a `stonks` command or a notebook).
- **A newer DuckDB wrote it.** Update Stonks, or restore a backup this version wrote.
- **The file is damaged.** Follow [runbooks/restore.md](runbooks/restore.md). Never delete the file or its `.wal` first.
- **A storage error stopped it.** This one can happen while the app runs, most often on a full disk. DuckDB then refuses every later read and write of the process. Free some space. The app lets go of the broken database and opens the file again by itself. A job that is still using the old connection holds it back, so wait for that job to end or stop it. A backfill that loses the lake ends at once and shows as failed. Start it again, and the units it was writing run again.

Two cases still stop the start. A migration that fails on a lake that did open means the code and the data do not fit. The deployer's rehearsal of a new release (`docs/deploy.md`) must fail on a lake it cannot open, so a bad release never goes live.

Freshness covers the tickers you pass, else `[production].universe`. A universe id there is resolved to its members on today's date, the same way the tick does. When nothing resolves (the universe was never refreshed), no freshness check runs, so it never opens the operational halt.

The API serves `GET /api/health` (liveness, used by Docker and Caddy) and `GET /api/health/report` (the full report). The report only reads: it lists open halts but never opens or clears one, whatever tickers it is asked about. `POST /api/health/run` (admins, `operations.run`) runs the checks and syncs the operational halt, recorded under the caller. The `api` scheduler backend uses it.

`GET /api/ticks` and `GET /api/ticks/{id}` show everyone each tick's status, counts, winner and shadow results. Orders, clipped orders, stale buys, halts and per-portfolio details show only for your own portfolios, admins included. `?portfolio_id=` picks one of yours. The MCP tools `list_ticks` and `get_tick` read the same.

`python -m stonks.scheduling metrics` prints Prometheus text from the state DB: tick counts, duration and last success; orders by status and rejections; API jobs and queue depth; each scheduled job's last success, last status and next run; the scheduler heartbeat. Per IB Gateway it adds `stonks_broker_connected` and `stonks_broker_last_ok_timestamp_seconds` (labelled by gateway and mode, never by account). Per live portfolio it adds `stonks_reconcile_drift_items` (material and warning items of the latest reconcile check), `stonks_reconcile_last_status` and `stonks_reconcile_last_check_timestamp_seconds`. `GET /metrics` adds the lab worker queue (see below). `--data-age` adds universe data age buckets but opens the lake, so use it only when `stonks serve` is not running.

`stonks serve` serves the same set, data age included, at `GET /metrics`. Scrapes from a loopback peer need no token. From anywhere else they need the scrape-only bearer token `STONKS_METRICS_TOKEN`. The API token is not accepted there, so Prometheus never holds an admin credential. `STONKS_METRICS_ALLOW_LOOPBACK=false` requires the token on loopback too.

A useful alert: `time() - stonks_scheduled_job_last_success_timestamp_seconds{job="tick"} > 26 * 3600` on weekdays.

### Request metrics

`GET /metrics` of `stonks serve` also shows how the API itself is doing. Routes are named by their template (`/api/jobs/{job_id}`), never the real path, and a group is the first part after `/api/`. The counters start at zero on every restart.

| Metric | What it tells |
|---|---|
| `stonks_http_requests_total{group,method,route,status}` | Requests answered (the rate) |
| `stonks_http_errors_total{group,status_class}` | Error answers, `4xx` and `5xx` |
| `stonks_http_request_duration_seconds` (histogram) | Time to answer, per route and status class. Event streams are left out |
| `stonks_http_latency_recent_seconds{group,quantile}` | The p50 and p95 of each group over the last 5 minutes |
| `stonks_http_requests_in_progress`, `stonks_http_streams_open` | Requests being answered now, and open live streams |
| `stonks_lane_waiting{lane}`, `stonks_lane_oldest_wait_seconds{lane}` | Work waiting for a job lane, such as `lake_write`, and for how long |
| `stonks_api_start_seconds` | Seconds the last start took to migrate and open the stores |

Paths no route takes share the label `unmatched`, and the console's own files share `console`. Useful alerts:

- `stonks_http_latency_recent_seconds{quantile="0.95"} > 0.5`
- `rate(stonks_http_errors_total{status_class="5xx"}[5m]) > 0`
- `stonks_lane_oldest_wait_seconds > 300`

### Request ids

Every answer carries an `X-Request-Id` header. The log line `api.request` has the same `request_id` with the method, the route, the path, the status, `duration_ms` and the caller's `user_id`. Every other line written while that request ran carries the id too, so search the log for it when someone reports an error. The server makes the id, unless a signed-in caller sends its own `X-Request-Id` (8 to 64 letters, digits, `.`, `_` or `-`). The MCP server and the scheduler do this and log the id when a call fails. An id from anyone who is not signed in is ignored.

### Reading the log

**System > Logs** (`/ops/logs`) shows admins the app's last 500 log lines, newest first, with no shell. Pick warnings and errors, or errors only, or type a run, tick, job or request id to see one action from start to end. A line opens to its other fields and its error trace. `/ops/logs?run=<id>` opens on one id.

- The app keeps the lines in memory: the last 5,000, plus the last 1,000 warnings and errors. A restart starts the list again. The files and the container logs still hold the rest.
- The list holds what the app process wrote. A scheduler, engine or lab worker that runs as its own process keeps its own log.
- The server replaces secrets, emails, chat ids and names with `***` before a line leaves it.
- It needs an admin in a signed-in browser (`platform.read`), never an API token. The route is `GET /api/ops/logs`.

### Intraday engine monitoring

The intraday engine runs inside `stonks serve`, or in its own process with `[engine] run_in_app = false`. Its monitor writes one `engine_status` row (SQLite migration 044) every `publish_seconds` (15) and when it stops. `GET /metrics` renders it, labelled by `engine` and `source`, never by key or account:

| Metric | What it tells |
|---|---|
| `stonks_stream_up`, `stonks_stream_state` | The stream is connected (0 when the engine stopped reporting) |
| `stonks_stream_last_event_age_seconds` | Seconds since the last trade, quote or bar |
| `stonks_stream_bars_written_total`, `stonks_stream_late_ticks_total` | Bars built from the stream, late prices dropped |
| `stonks_stream_connects_total`, `_disconnects_total`, `_gaps_total`, `_backfills_total` | Connection churn and gap repair |
| `stonks_stream_silent_feeds` | Feeds of the source that send nothing while their market is open |
| `stonks_stream_gaps_open` | Gaps the REST backfill did not fill. It asks again for 8 hours after an error, not after an empty answer |
| `stonks_engine_up` | The engine runs and reported within `stale_after_seconds` (120) |
| `stonks_engine_last_dispatch_age_seconds` | Seconds since the last bar close was dispatched |
| `stonks_engine_bar_closes_total`, `_bars_total`, `_late_bars_total` | Driver counters |
| `stonks_engine_handler_errors_total{handler}` | Steps that raised on a bar close |
| `stonks_engine_dispatch_lag_seconds` (histogram) | Clock time from a bar's settle time to its dispatch |
| `stonks_engine_event_to_order_seconds` (histogram) | Time from a bar close dispatch to the order it caused |

`GET /api/stream/status` (`data.read`) and the MCP tool `get_stream_status` show the same with the dead-man state. The console shows it on Intraday engine (`/live`). Useful alerts:

- `stonks_engine_up == 0` during market hours.
- `histogram_quantile(0.95, rate(stonks_engine_event_to_order_seconds_bucket[15m])) > 2`.
- `rate(stonks_engine_handler_errors_total[5m]) > 0`.
- `stonks_stream_silent_feeds > 0` for 10 minutes: one feed is dead while the others go on.
- `stonks_stream_gaps_open > 0` for an hour: minutes are missing and the vendor does not fill them.

Settings live under `[streaming.monitor]`: `deadman_minutes`, `stale_after_seconds` and `publish_seconds`.

Two more families measure the decision step: `stonks_engine_decision_step_seconds` (histogram), the wall time all books took on one bar close, and `stonks_engine_decision_budget_breaches_total`, the closes past `[engine] decision_budget_seconds` (5). A breach is logged as `engine.decision_budget_breached` and never stops the engine.

### Starting, stopping and the engine history

An admin starts and stops the engine on Intraday engine (`/live`) under Engine control, or with `POST /api/stream/engine/start` and `POST /api/stream/engine/stop`. Each needs a reason, which goes to the audit log and the engine history. The same page lists the history: every start, stop, crash, flatten and halt with the time, who and why (`GET /api/stream/engine/history`). `python -m stonks.engine run` and `stop` still work and write the history too.

**Crash limit.** Three crashed or failed runs within 10 minutes (`[engine] crash_limit`, `crash_window_minutes`) stop every further start, open an operational halt on each engine book and alert the admins. Find the cause in `engine.log`, clear the halts in Stop and resume, and start the engine again once the window has passed.

**Restores.** A restore refuses to run while the engine runs. Stop it first.

### Replaying a session

`python -m stonks.engine replay PATH --session D` plays a recording through the engine on a fake clock, with simulated books only. It never touches the live ledger: it runs on a copy of the state DB under `engine_replays/` beside it, with its own lock, so it can run while the live engine trades. The summary prints the copy's path as `state`. Read the replayed orders there, and delete the folder when done. `--state F` resumes a replay on its earlier copy.

Over HTTP, `GET /api/health/live` (the process, plus the scheduler when `stonks serve` hosts it) and `GET /api/health/ready` (both stores migrated, the lake held open) are open to everyone, like `GET /api/health`. They answer 200 with each check's name and `ok`, or 503 naming the failing checks; details go to the log, not the response.

The app listens before its startup work ends. Migrations, job recovery, the scheduler, the bot and the backfill start on a thread, so `/api/health/live` answers within 2 seconds of the process start. While that work runs, `/api/health/ready` answers 503 `not ready: starting`, and every other request waits for it, up to `[api].startup_wait_seconds` (60). After that the request gets 503 `starting` with `Retry-After`. A failed start answers 503 `start_failed`, and the liveness probe fails too, so Docker or the service manager restarts the app. The log line `api.ready` gives the startup time.

Before anyone can sign in (no person with a password, no API token, no `STONKS_API_TOKEN`), every `/api` route other than health and the probes answers 503 `not_configured`. Run `stonks users bootstrap` on the server first.

With `[scheduler] backend = "in_process"`, `stonks serve` starts the scheduler with the app and stops it (after the running job) on shutdown. `GET /api/schedule` lists the jobs, their next fire and recent runs; `POST /api/schedule/{job}/run-now` (token, audited as `schedule.run_now`) starts a `manual:` run in the background. While the job has a `running` row (the scheduler's run, another process's or an earlier run now) it is refused with 409 and the time the running one started, and `stonks schedule run-now` exits 2 with the same sentence. A `running` row more than a day old was left by a crash and does not block.

A job that sends real-money orders (`tick`, `live_submit`, `live_stops`, `algo_slices`, `options_live`) while a portfolio trades real money needs a `reason` and the typed words `RUN LIVE JOB` in the body. `GET /api/schedule` names those portfolios in `live_portfolios`, and the audit row keeps the reason and the portfolio ids. Other jobs need neither.

`GET /api/schedule/jobs/{job}/runs` lists one job's last 30 runs (`limit` up to 100) with the same fields. The console's Schedule page shows them under Run history, with a job picker (REQ-OPS-SCHED-23).

`GET /api/schedule` also says:

- `running`: a scheduler heartbeated in the last few minutes (hosted or on its own), or a scheduled run is in progress. The console's Schedule page warns when none runs, since jobs then only start by hand.
- `origin` on each recent run: `schedule`, `run_now`, or `outside` for a trading run started from the console's Orders page, the API or the CLI. Those come from `tick_runs` without a scheduled run and are named after the trading run job, so its Last run counts them. They carry the status (`succeeded`, `partial`, `failed`), the day and the tick id, never order counts.
- `actor`, `duration_seconds` and `error` on each run: who started it (`scheduler`, `admin` for Run now, `outside`), how long it took, and the plain sentence of a failed run. A run that waited on an app job takes that job's plain error. Admins also get `error_detail`, the raw error, and `actor_name`, the admin who pressed Run now. Nobody else does.
- `off_reason` on each job whose feature is off: `engine_off` (`[engine] enabled = false`), `live_prices_off` (`[streaming] enabled = false`), `no_intraday_portfolio` (nobody set one up), `checked_in_app` (`price_alerts_intraday`, the app checks those alerts itself), `options_off` (`[production.options] live = false`), `no_option_strategies` (no options strategy runs) or `no_gateway` (no `[brokers.ibkr.gateways]`). The job still fires and skips; the console folds it away from Run now.

## Lab worker

With `[lab.offload] executor = "worker"` (env `STONKS_LAB_EXECUTOR=worker`) the API queues lab runs, sweeps and Studio lab runs for a separate process instead of running them. Setup and the flow are in [deploy.md](deploy.md#10-lab-offload).

```bash
python -m stonks.lab.offload worker          # run until SIGTERM (the lab-worker service)
python -m stonks.lab.offload worker --once   # at most one job, then exit
python -m stonks.lab.offload status          # queue and workers as JSON, exit 1 when unhealthy
python -m stonks.lab.offload snapshot        # publish a lake copy now (only while serve is down)

# on another machine, through the API (token with the lab_worker scope only)
STONKS_LAB_WORKER_TOKEN=stk_... python -m stonks.lab.offload worker --api https://stonks.example.com
```

| Metric | Meaning |
|--------|---------|
| `stonks_lab_queue_jobs{status}` | Worker jobs queued and running. |
| `stonks_lab_queue_oldest_queued_seconds` | How long the oldest queued job has waited. |
| `stonks_lab_queue_stale_running` | Running jobs whose worker stopped sending heartbeats. |
| `stonks_lab_workers_alive` | Workers with a heartbeat in the last `lease_seconds`. |
| `stonks_lab_worker_jobs_total{outcome}` | Jobs finished by workers: succeeded, failed, cancelled. |

A useful alert: `stonks_lab_queue_oldest_queued_seconds > 1800 and stonks_lab_workers_alive == 0`.

- A worker writes a heartbeat every `heartbeat_seconds` (10). A running job with no heartbeat for `lease_seconds` (120) fails as `worker lost`. The next worker poll does that.
- Stopping the worker cancels its running job at the next checkpoint. Restarting the API leaves queued worker jobs alone.
- Snapshots live in `<lake dir>/lab_snapshots`. The newest two are kept, plus any a worker still reads.
- A remote worker (`--api`) shows up in `status` and the metrics like a local one, with its host as `remote:<name>`. It keeps its own copy of the snapshot in `<data dir>/lab_worker` (`--work-dir`) and fetches a new one only when a claim names it.
- A remote worker takes lab runs and sweeps. Studio lab runs and lab runs of a registered strategy wait for a worker on the server. If one waits too long, `python -m stonks.lab.offload status` shows it queued; start the `lab-worker` service or run the job with `STONKS_LAB_EXECUTOR=in_process`.
- A lab run that trains a model file goes to a worker on the server while one is up. A remote worker's upload is checked first, and one the server cannot use fails its job with "The lab worker sent a result this server cannot use". Update the worker to the server's version ([deploy](deploy.md#a-worker-on-another-machine)).
- Revoke a worker's token in Profile. Its running job then fails after `lease_seconds`, like a lost worker.

## Memory

On 2026-12-08 two backtests grew `stonks serve` to 103 GB and the PC ran out of memory. The strategy ranked every name in the lake, and a running backtest could not be cancelled. These rules now stop that.

- **Backtests read only their own names.** An API, MCP or Studio backtest lists only its universe, the strategy's reference tickers and the benchmark to the strategy, like a lab backtest. A strategy with an empty `universe` param never ranks the whole lake.
- **So does production.** The trading run, the intraday engine, the replay before a stage change and a Studio check list the same names to a strategy that ranks: the run's universe, the tickers the strategy declares and the `[lab] benchmark` (REQ-PORT-TICK-25). `stonks tick --tickers` trades only those tickers and still ranks them in the configured universe.
- **Running backtests and sweeps can be cancelled.** Cancel stops a backtest within one bar and a sweep between tasks. It also interrupts the lake query in flight. The job ends `cancelled`.
- **DuckDB has a cap.** The lake and every scratch DuckDB database get a `memory_limit`. Past it DuckDB spills to disk (`<lake>.tmp` next to the lake file, `.tmp` for scratch databases), so a big query slows down instead of failing.
- **A memory guard watches the app.** Every few seconds it reads the app's private memory, minus what DuckDB holds, plus the memory of the lab's worker processes. Over the limit, it stops every running backtest, lab run and sweep. Each ends `failed` with a plain sentence that names the memory used and the limit. Ticks, ingests and backups are never stopped. The log line is `jobs.memory_limit`, and admins get one notice per trip.
- **New research jobs wait while memory is short.** While the guard reads memory over 85 percent of its limit, or after a trip until memory falls back under that level, a queued backtest, lab run, sweep or model fit stays queued and starts once memory is free. Ticks, ingests and backups never wait. A queued job that waits can still be cancelled.
- **Background jobs have a time limit.** A job that runs past `[jobs] timeout_minutes` (24 hours) stops at its next safe point, for example between two bars or two tickers, and ends `failed`. A trading run and a restore are never stopped half way. The log line is `jobs.time_limit`.
- **Each person has a cap on heavy jobs.** One person has at most 5 data fetches, universe refreshes, exports, factor tear sheets and signal checks waiting or running. One more is refused (429 `heavy_queue_full`). Admins are exempt. Lab jobs have their own cap.
- **A job cut off by a server stop ends `interrupted`.** It did not fail by itself. Start it again.
- **Lab pools share one cap.** Every lab pool in the app takes its worker processes from one budget, the `[lab.parallel] max_workers` cap. The budget is also no larger than what fits the memory guard's limit at `worker_memory_gb` each. Two lab jobs running side by side never start more processes than the cap. A pool that would get fewer than two runs in-process instead. The log line is `parallel.budget_limited`.

| Setting | Default | Meaning |
|---------|---------|---------|
| `[lake] duckdb_memory_limit` | `""` | DuckDB memory cap, a size like `"8GB"`. Empty is the smaller of 12 GiB and 40 percent of RAM. A bad value such as `"8G"` is ignored with a warning at start, so the app still starts. |
| `[lake] duckdb_threads` | `0` | DuckDB threads. 0 is one per core. |
| `[jobs] memory_limit_gb` | `0` | The guard's limit in GB. 0 uses `memory_fraction`. |
| `[jobs] memory_fraction` | `0.5` | Share of RAM the app and its lab workers may hold outside the app's DuckDB before the guard stops jobs. With `memory_limit_gb = 0`, 0 turns the guard off. |
| `[jobs] memory_check_seconds` | `5` | How often the guard reads the app's memory. |
| `[jobs] timeout_minutes` | `1440` | The longest a background job may run. Past it the job ends `failed` with a sentence that names the limit. 0 turns the limit off. Trading runs and restores always run to their end. |
| `[jobs] max_heavy_per_person` | `5` | Data fetches, exports and tear sheets one person may have waiting or running. 0 turns the cap off. |

The guard reads the whole app, because jobs run as threads and their memory cannot be told apart. It leaves DuckDB out. DuckDB keeps the blocks it reads cached after a query ends, up to its own `memory_limit`, and that cache counts in the app's private memory. DuckDB is capped by that limit, a job's Python heap is not. So the guard subtracts the memory DuckDB reports (`duckdb_memory()`) for each open lake file. It reads through its own cursor, so it never waits on or blocks an app query. Short scratch databases count as the job's memory. If DuckDB cannot be read, the guard counts all private memory.

Tuning and the robustness tests run in worker processes of their own, so the guard adds the private memory of each one. A worker's own DuckDB cache counts too, because the app cannot ask the worker for it.

On 2026-12-09 the guard did count DuckDB. On a 31 GB PC with no settings, DuckDB may cache 25 GB (80 percent of RAM), but the guard stopped jobs at 15.6 GB (half of RAM). The in-app backfill filled the cache to about 19.9 GB, and every new backtest was stopped within seconds. Now the same PC keeps both numbers, and the guard trips only when the memory outside DuckDB passes 15.6 GB. A runaway job's heap, like the one on 2026-12-08, still trips it.

Since 2026-12-09 the default DuckDB cap is the smaller of 12 GiB and 40 percent of RAM. The app, Ollama's model (about 9 GB with overhead) and Windows share one PC, and DuckDB's own default took 80 percent of RAM.

| PC RAM | Before | Now |
|--------|--------|-----|
| 31 GB | 25 GiB (DuckDB's 80 percent) | 12 GiB (the cap) |
| 16 GB | 12.8 GiB | 6.4 GiB (40 percent) |
| 8 GB | 6.4 GiB | 3.2 GiB (40 percent) |

On the 31 GB PC that leaves about 6 GB for the app's own heap after DuckDB, the model and Windows. A container's `STONKS_DUCKDB_MEMORY_LIMIT` or a set `[lake] duckdb_memory_limit` replaces the default.

Freed memory does not always go back to the system at once, so the guard does not stop every new job while memory stays high:

- Before it stops anything, it frees garbage and reads memory again.
- It trips once. Then it waits until memory falls below 85 percent of the limit before a rise over the limit counts as a new trip.
- While tripped, a job that started after the trip runs on, unless memory keeps growing past the trip reading.

The CLI backfill sets its own `[ingest.backfill] duckdb_memory_limit` for its process. The in-app backfill sets none, so `[lake]` owns the app's lake. Jobs on a lab worker (`[lab.offload]`) run in their own process and are capped there by `worker_memory_gb`.

## Trial ledger

Every lab run is a row in `lab_runs` and every trial a row in `lab_trials` (P2). The deflated Sharpe and PBO read these counts, so the ledger must not miss a trial.

- Trials are written as they finish. A cancel, a crash or a broken pool keeps the trials that already ran.
- A finished run with no recorded trial counts its whole budget. A run that crashed before its first trial still counts as searched.
- A live run touches its row every quarter of `[lab.offload] lease_seconds`. A row left without a verdict past the lease belonged to a process that died. The worker's queue reaper and the start of the next lab run close it as `error` ("The run was stopped before it finished.") and its budget counts.
- When every trial of the search fails, the run ends as `error` with "Every trial of the search failed". Admins see the first trial error in the run's details. Look there for a missing table or a strategy bug.
- The run stores the tuner's winner (`best_trial_index`, `best_params_json`), never a heatmap cell, and each trial's seed.
- `[lab.parallel] max_workers` caps every pool in the run: the tuner, the heatmap and every survival test. Set it to 1 to keep a run in one process.
- `[lab.parallel] worker_memory_gb` also caps the pool by memory: at most `(machine memory - memory_reserve_gb) / worker_memory_gb` workers, at least one. It is 2.0 by default, and 0 turns it off. A wide universe runs out of memory before it runs out of cores: one `investments_swing` backtest on the 720 S&P 500 members (2016 to 2023) peaks at about 1.5 GB. On a 31 GB PC that keeps 8 GB free, a command starts at most 11 workers. In the app at most 7 fit the memory guard's limit of half the RAM. If your runs are small, a lower `worker_memory_gb` such as 1.0 allows more. In a container the machine memory is the container's limit.

## Backups and restore

```bash
uv run stonks backup backup             # backup, verify, prune (--reason "..." for the audit log)
uv run stonks backup list
uv run stonks backup verify <backup-id>
uv run stonks backup restore <backup-id> --data-dir /srv/stonks/data-restored --reason "bad ingest"
uv run stonks backup prune
```

`python -m stonks.ops <command>` is the same tool without the rest of the CLI. It also has `restore-snapshot` and `check-restore`, which the off-server restore scripts use.

A backup is one folder `stonks-<UTC time>Z` with the state DB, the lake, Parquet bars (hard-linked), artifacts and a `manifest.json` of hashes and row counts. It goes to `[backup].dir`, or `backups/` next to the lake. Pruning keeps the newest backup of each of the last 7 days, 4 weeks and 12 months. It also keeps the backup a deploy took until the new version has passed one full trading day ([deploy.md](deploy.md#5-upgrade)). A backup that finds no state DB or no lake (wrong data paths) fails, and nothing is pruned.

Parquet bars are millions of small files, so a backup copies them without opening them. They are hard-linked, and `lake/bars.index.tsv.gz` lists each one with its size. The manifest holds the SHA-256 of that index and of every other file. The index is written from the live store, and verify compares the files in the backup with it in one folder walk. Writers never change a bar file in place, so the size check covers all of them. Verify also decodes about 500 of them, others each time, to find files a disk or a power cut damaged. `stonks backup verify` and the Verify button name such a file and fail. The backup is still kept and can be restored, because the live store holds the same file and everything else in the backup is sound. The Parquet bar row count is not in the manifest, because counting would read every file.

A backup job shows its steps in the console (state, lake, bar files, manifest, verify, prune) with counts. Cancel stops it within seconds, except during the single DuckDB copy of `lake.duckdb`. A cancelled or failed backup is renamed `<id>.deleting` and removed in the background. Pruned backups are removed the same way, so a backup is done as soon as it is checked and stored. The next backup goes on with any `.deleting` folder left behind, also in the background, and clears away the `<id>.partial` folder of a run that a crash or a forced restart cut off. Neither is ever listed. The `stonks backup backup` command waits for the removal, because it ends after it.

**Links are used again.** Most bar files do not change from one day to the next. So the bar links of a pruned backup stay as `bars.spare` in the backups folder. The next backup moves that folder into itself, compares every file with the live store by size and time, and links only what is new or changed. The result is the same complete folder as before: a backup never needs another one, and a restore works as it always did. Without a spare (a new install, or a day when nothing was pruned) every file is linked.

Measured on a synthetic store of 70,000 bar files in 5,000 series on the owner's PC (2026-12-14):

| Step | Before | Now |
|---|---|---|
| List, link and index the bar files | 31 s | 15 s without a spare, 4 s with one |
| Delete a pruned backup, inside the job | 31 s | 0 s (in the background, or kept as the spare) |
| A whole nightly backup | 70 s | 8 s with a spare, 20 s without |

The time grows with the number of files. At 4.3 million files these figures come to about 70 minutes before and 8 minutes now with a spare. The full lake itself was not measured.

**One backup or restore at a time.** A backup and a restore both hold `.ops.lock` in the backups folder while they run, and write `.ops.running.json` with the backup id and the start time. A second backup or restore, from the console, the scheduler or a `stonks backup` command, is refused at once with the id of the one running, never queued behind it (REQ-OPS-BAK-22). In the app a second request gets HTTP 409. The operating system drops the lock when a process dies, so a crash never leaves the folder locked.

**The backfill waits.** A backup or a restore the app runs stops the in-app backfill after its batch in flight and starts it again when it ends, whatever the outcome. A backfill that was paused by hand stays paused. The intraday engine is not stopped for a backup: the copies are consistent snapshots, and stopping a running engine could send an order late. A restore refuses to start while the engine runs (REQ-OPS-XC-14).

**When each store was copied.** The state DB and the lake are copied one after the other. `manifest.json` records both moments under `copied_at`. A restore warns when they lie more than 5 minutes apart, because orders and runs in the state may then point at bars the lake does not have yet. The CLI prints the warning, and the console names the gap in minutes (REQ-OPS-BAK-24).

The preparation of the next backup's bar links shares `.backup.lock` with the backup itself. A backup waits for a preparation that runs. You can delete `bars.spare` by hand while no backup runs: the next backup then links everything again. It takes no room for data, only the folder entries of one backup. When the backups sit on another disk, or the bars are not in the Parquet store, no spare is kept.

Before a backup writes anything it checks the free space on its disk. It needs room for the state DB, the lake, their WAL files and the artifacts, plus the Parquet bars when they sit on another disk (on the same disk they are hard links), plus `[backup] space_margin_pct` (10). When the disk is too small the backup fails with a sentence that names the space it needs and the space that is free. Older backups are kept.

Every backup step writes an `audit_log` row: `backup.create`, `backup.verify`, `backup.prune` and `backup.restore`, with the actor, the backup id and `outcome` (`succeeded` or `failed`). The console and API rows name the admin (`user:<id>`), the scheduler's rows `service:scheduler`, and the `stonks backup` commands `cli:<os user>`. A failed audit write is logged and never fails the backup.

A data load, a top-up, a retention run and a backup keep a reason in their `audit_log` row (REQ-QUAL-LIFT-2). The console always asks for one, and the API answers 422 to a person who gives none, except for a backup asked with an API token. At the shell, pass it as `stonks ingest --reason "a gap in May" prices ...`, `stonks retention run --reason "..."` or `stonks backup backup --reason "..."`. Without it the row says nobody gave one, so a script never stops.

### A restore that was cut off

A restore moves the live data aside, copies the lake, the bars and the artifacts, and puts the state DB in place last, when its sessions have ended and its live portfolios are halted. A power cut or a killed process in the middle leaves `restore-in-progress.json` beside the state DB. While that file is there, `stonks serve` and `stonks db init` refuse the folder and name the two ways out:

- `uv run stonks backup undo-restore` removes what was copied and puts the old data back (`--data-dir` for another folder).
- The same restore again with `--force` does that first and then starts over. Account deletions are read from the data people used last, not from the half restored one.

The disaster restore from a restic snapshot goes through the same steps and checks, so it also refuses data from a newer version, and it refuses to run while the intraday engine runs on that data.

### What a restore does to the restored data

A backup is older than the data it replaces, so a restore makes the restored state safe before anything starts on it. That holds for every way back: `stonks backup restore`, the console's restore, the server's disaster restore, a deploy that puts its snapshot back, `rollback.sh --with-data` and `stonks-deploy rollback --restore`:

- **Sessions end.** Every browser session in the restored state is revoked, also one still waiting for the second factor. A session revoked after the backup cannot come back, and everyone signs in again (REQ-ACCT-OPS-8).
- **Deletions are replayed.** Each `account.deleted` row in the state the restore replaces is applied again, so a person who deleted their account after the backup stays deleted (REQ-QUAL-PRIV-4). A restore with `--force` reads the data it moves aside. A restore into another folder (`--data-dir`, the console's staged restore) reads the live state DB.
- **Revoked API tokens stay revoked.** Token hashes and the audit log come back as they were backed up. A token revoked after the backup is revoked again, read from the same replaced state. Each active person gets one notice in the restored app that names the tokens that still work and those made after the backup, which are gone (REQ-API-OPS-10). It goes out when Stonks starts on the restored data. A restore drill sends nothing.
- **Purged chats stay purged.** Each assistant chat purged after the backup (its tombstone in `assistant_purges` of the replaced state) is purged again in the restored state, with its messages and file rows. To bring them back, pass `--keep-purged-chats` to `stonks backup restore`, or `keep_purged_chats: true` to the API. The restore report (`purged_chats_back`, and the CLI line) says how many the backup held either way (CHAT-PRIV-11).
- **Chat share links close.** Every read-only link to an assistant chat stops working, because one that was stopped after the backup would open again. People make a new link when they still want to share (CHAT-LIST-9).
- **The lake is marked.** The restored lake gets one `lake_restores` row: the backup, when it was taken and when it was restored. Every lab run and tick after it records that mark, and `stonks lab verify` names the restore next to a score that moved (REQ-DATA-GOV-7).
- **Books at a broker stop.** Every portfolio at `broker_paper` or above, and the default book when the system broker is live, gets a `broker_drift` halt that stops buys and sells (REQ-OPS-BAK-18). Only an admin can clear it, with a reason, and only after a reconcile since the restore came back `clean` or `warn` and no ticket from before the restore still waits to be sent. Run `uv run stonks reconcile run --portfolio <id>`, reject old tickets, then clear the halt.
- **Halts come back as they were, and buys wait for a health check.** Every halt that was open in the backup is open again, with its reason. The global `operational` halt is on after every restore, so no portfolio buys until a health check passes on the restored data (REQ-PORT-CC-10). Nobody clears it by hand. Run `uv run stonks health` or wait for the scheduled job. A halt turned on after the backup was taken is not in it: turn it on again if you still need it.
- **The lake is not rewritten.** `known_at` and every `_versions` row come back exactly as backed up, so point-in-time reads match (REQ-OPS-BAK-19).

### Backup health

`stonks health`, the Health page and the scheduled health job show `local_backup`: the age of the newest verified local backup. It fails when it is older than `[status_board] backup_late_hours` (26), or when the last backup attempt failed after it. A new install with no backup yet shows a warning until its first nightly backup. The health job sends one alert to the admins when it starts failing and a daily reminder while it lasts. It never stops trading (REQ-OPS-BAK-23). With off-machine backup on, `offsite_backup` does the same for the copy in the bucket.

The `restore_drill` job runs on every install. Without a bucket it restores the newest local backup into a scratch folder, checks that the state DB is there, not empty and holds at least the rows the backup counted, then deletes the scratch folder (REQ-OPS-BAK-12). Run one by hand with `uv run stonks backup offsite drill --local`.

Execution history is never pruned (REQ-EXEC-ORD-11, owner decision EXEC10: at least 7 years). Orders, fills, tickets, halts, stage changes, kill switch drills and reconcile reports stay in the state DB for good: a database trigger refuses any delete, so no retention job can remove them, and every backup holds the whole state DB. Backup pruning only removes old backup folders, never rows. An account deletion keeps orders and fills under a pseudonymous id.

`stonks serve` holds the lake, so a backup from another process cannot copy it. While the server runs, ask it to take the backup: `uv run stonks backup backup --server http://127.0.0.1:8000` (needs an admin's personal API token in `STONKS_CLI_TOKEN`). The server copies the lake in one DuckDB transaction and the state DB through SQLite's online backup, so nothing stops. The scheduler's `backup` job does the same on the `api` and `in_process` backends. `[backup]` in the config sets the folder and the retention. Off-server encrypted copies (restic) are covered in [deploy.md](deploy.md#6-backups). Full steps: [runbooks/restore.md](runbooks/restore.md).

### Backups off the machine

A backup on the same disk is lost with the disk. With `[backup.offsite]` on, the `offsite_backup` job sends an encrypted copy of the newest backup to a bucket each night at 05:45 UTC, after the 05:00 backup. Any S3-compatible bucket works: Backblaze B2 or Cloudflare R2 cost cents a month at this size. An SFTP server (a NAS, a second PC, a rented storage box) or a mounted folder works too. Each kind is one store behind the same `ObjectStore` seam (`src/stonks/ops/offsite/stores/`), chosen with `store` (REQ-OPS-BAK-14). Restic stays in the Docker deploy scripts only.

**Recovery targets.**

| Target | Value | How Stonks meets it |
|---|---|---|
| Recovery point objective (RPO) | 24 hours: at most one day of data is lost | One backup a night, sent off the machine the same night. `stonks health` fails when the newest copy in the bucket is older than 48 hours (`stale_hours`). |
| Recovery time objective (RTO) | 4 hours: the app runs again within 4 hours of a lost machine | The monthly restore drill times a full download, decrypt, verify, restore and check, and fails when it takes longer than 4 hours. |

```mermaid
flowchart LR
  A["backup job<br/>05:00"] --> L[("local backups")]
  L --> O["offsite_backup job<br/>05:45"]
  O -->|"tar, AES-GCM with STONKS_BACKUP_KEYS"| B[("bucket<br/>B2 or R2")]
  B --> D["restore_drill<br/>monthly"]
  D --> R["drills.jsonl<br/>time against RTO"]
```

**Set it up.**

1. Make a private bucket, and a key that can read, write, list and delete in that bucket only.
2. Make the backup key: `uv run stonks backup offsite keygen`. Put the line in `.env` and in your password manager. Without it the copies cannot be opened. Keep `STONKS_SECRET_KEYS` in the password manager too: a restored state database needs it to open broker credentials.
3. Put the bucket key in `.env` as `STONKS_OFFSITE_ACCESS_KEY_ID` and `STONKS_OFFSITE_SECRET_ACCESS_KEY`. Keys never go in TOML.
4. Turn it on in your local config:

```toml
[backup.offsite]
enabled = true
endpoint_url = "https://s3.eu-central-003.backblazeb2.com"   # R2: https://<account id>.r2.cloudflarestorage.com
bucket = "my-stonks-backups"
region = "eu-central-003"                                     # R2: "auto"
# retention: 7 daily, 4 weekly, 12 monthly copies, as for local backups
```

5. For a folder or an SFTP server, connect the disk or the share and run `uv run stonks backup offsite setup` once. It makes the folder and marks it with an empty `.stonks-offsite` file. A push refuses a folder that is gone or not marked, so an unplugged disk never turns into a copy on this one. A folder used before this mark existed needs the command once too. Its old copies can be listed and fetched without it.
6. Send the first copy now and run a drill: `uv run stonks backup offsite push`, then `uv run stonks backup offsite drill`.

| Task | Command |
|---|---|
| Make a disk, share or server ready, once | `uv run stonks backup offsite setup` |
| Send the newest backup now | `uv run stonks backup offsite push` |
| What is in the bucket | `uv run stonks backup offsite list` |
| Age of the newest copy, last drills | `uv run stonks backup offsite status` |
| Restore drill into a scratch folder | `uv run stonks backup offsite drill [--keep]` |
| Get a copy back for a real restore | `uv run stonks backup offsite fetch --to D:\restore`, then `uv run stonks backup restore <folder> --data-dir <new folder>` |

How it works:

- A copy is one object `stonks/<backup id>.tar.sbk`: the backup folder as a tar stream, sealed in 4 MiB chunks with AES-GCM under a fresh data key, which the backup key wraps. A chunk that is changed, moved or cut off fails to open. Nothing but the backup time is readable in the bucket.
- `push` reads only the backups folder, so it runs while the app holds the lake. It checks the local backup again before sending, sends nothing the bucket already has, and prunes the bucket by `[backup.offsite.retention]`. A failed push, whatever the reason, keeps every local backup and is written to `<backups>/offsite/status.json`, so the health detail names it.
- `stonks health` (and the scheduled health job) shows `offsite_backup`: the age of the newest copy against the RPO. It reads the status file, never the network, and never stops trading. The status page shows "Backups off the machine".
- The `restore_drill` job checks each Sunday and runs when the last drill is 30 days old (`drill_every_days`). It never touches the live data, and appends each result, passed or failed, with its time per step, to `<backups>/offsite/drills.jsonl`. A failed drill fails the job, which alerts.
- To change the backup key, put the new one first in `STONKS_BACKUP_KEYS` and keep the old one after it until the old copies have aged out of the bucket.
- On B2, set the bucket's lifecycle to keep only the last version of each file, or deleted copies keep costing space.
- **A copy nobody can delete (REQ-OPS-BAK-15).** Create the bucket with Object Lock on (B2: "Object Lock" when you make the bucket, AWS S3: the same), then set `lock_days` in `[backup.offsite]`, for example `lock_days = 30`. Each upload is then locked for that many days in `compliance` mode (`lock_mode`), so even a stolen app or bucket key cannot delete it. A copy still under its lock is not pruned, and `push` lists it as kept. Once the lock ends, a prune removes every version of it, so nothing stays behind and costs space. A push refuses to upload to a bucket without Object Lock while `lock_days` is set, so a copy never looks safe when it is not. Until `lock_days` is set, health shows the warning `offsite_immutable`. Cloudflare R2 has no per-object lock through this API: use B2 or S3 for the locked copy.
- The `folder` store (`store = "folder"`, `path = "E:/stonks-backups"`) writes the same encrypted copies to a USB disk or a network share instead. Run `uv run stonks backup offsite setup` once while the disk is connected.
- The `sftp` store sends them to a server over SSH. Install its package first with `uv sync --extra sftp`. The password, or the passphrase of the key file, goes in `.env` as `STONKS_OFFSITE_SFTP_PASSWORD`, never in TOML. The server's host key must already be in `known_hosts` (connect once with `ssh` and check the fingerprint): an unknown or changed key is refused, never added. Each copy is written under a temporary name and renamed, so a dropped connection leaves nothing that looks like a backup.

```toml
[backup.offsite]
enabled = true
store = "sftp"
sftp_host = "nas.local"
sftp_user = "stonks"
sftp_dir = "/volume1/stonks-backups"        # made by `stonks backup offsite setup`
# sftp_port = 22
# sftp_key_file = "C:/Users/me/.ssh/stonks_backup"   # sign in with a key instead of the password
# sftp_known_hosts = "C:/Users/me/.ssh/known_hosts"  # default ~/.ssh/known_hosts
```

Full restore steps after a lost machine: [runbooks/restore.md](runbooks/restore.md#from-the-bucket-after-a-lost-machine).

## Upgrading an older lake

`stonks db init` refuses a migration that would drop stored data. A lake from before migration 005 that still holds the old `tickers` columns needs `STONKS_ALLOW_DESTRUCTIVE_MIGRATIONS=1`. Back up first (`uv run python -m stonks.ops backup`).

## Full backfill

On an EODHD All-in-one plan, `uv run stonks ingest backfill run` fills the lake with every exchange, every symbol (delisted too), daily history, splits and dividends, fundamentals, index members, exchange hours and holidays, Treasury rates, IPO and split calendars, identifiers, calendars, macro, FX, news and intraday bars. Free sources (SEC EDGAR, IBKR borrow rates, DefiLlama TVL) run outside the EODHD budget. It runs for days inside a daily call budget and resumes where it stopped. `stonks ingest backfill status` shows the progress. Set `STONKS_EODHD_PLAN=all_in_one` first. Run it as its own process only while `stonks serve` is stopped, or let the app run it (`STONKS_BACKFILL_IN_APP=true`, then `stonks ingest backfill start`), as the [local PC](#local-pc) setup does. Details: [backfill.md](backfill.md#running-it-inside-the-app).

## Bar series index

A Parquet lake keeps one row per bar series (ticker and interval) in the lake tables `bar_series` and `bar_partitions`: first bar, last bar and row count. The market coverage page and the last day with prices read it, so they never list the millions of Parquet files. Every bar write and delete updates it.

A store that already held bars before lake migration 027 needs a one-time fill. Until then those pages read the bars as before, which takes minutes on a full lake, and `db init` logs `lake.bar_series.not_ready`.

```bash
# stop stonks serve first: the rebuild needs the lake's write lock and no other writer
uv run python -m stonks.store.bars_migrate --rebuild-index
```

It reads every file once, in batches, and prints progress. On the synthetic 20,000 ticker test lake it took about a minute. If it stops part way, run it again: it starts over, and readers use the slow path until it finishes. A lake on the DuckDB table store needs no index.

## Share volume before splits

Daily bars stored before lake migration 042 can hold too much volume for the days before a split. `uv run python -m stonks.ingest.volume_repair check` lists what it finds and changes nothing (stop the app first, or give it a copy with `--lake`). Correcting is your decision and never starts by itself. The steps, the backup and the way back: [backfill.md](backfill.md#volume-before-splits).

## Data quality

Every `ingest prices` and `ingest intraday` batch is checked before it is stored:

- **Quarantined** (kept out of `bars`, written to `quarantined_bars` with reasons): missing or non-positive prices, high below low, close outside the bar's range, duplicate timestamps, one-bar spikes that revert. A vendor row with a null or missing price costs only that row, not the ticker.
- **Stored spikes**: a daily ingest stores one bar at a time, so a bad tick is stored before the next bar shows it up. When the next batch takes its move back, the stored bar moves to `quarantined_bars` and leaves `bars`.
- **Warnings** (kept): extreme moves that stick, stale series, flat price streaks, zero-volume streaks, calendar gaps (a day whose only bar was quarantined counts), and `no_data` when the source returned nothing.
- **Unfinished bars**: a daily bar whose session has not closed yet is dropped. The next ingest after the close stores it.
- **Checker off**: with `[ingest.quality] enabled = false` nothing is quarantined, but a row with a missing price is still dropped and logged. It never overwrites a stored bar.
- **Adjustment basis**: a daily batch whose `adj_close / close` differs from the stored bars it overlaps means a split or dividend. The older stored bars are scaled onto the new basis, and the summary lists the ticker under `readjusted` (see [universes.md](universes.md)).

Each run stores a summary in `ingest_runs.quality_json` and alerts when it quarantines a bar, when 5 or more tickers warn, or when a fallback source supplied data. Set the thresholds under `[ingest.quality]`. Set a fallback source per primary under `[ingest.fallback]`, for example `sources = { eodhd = "yahoo" }`. Every ingest command, the scheduled ingest and the ensurer use both. Triage: [runbooks/data-stale.md](runbooks/data-stale.md).

### Second-source price check

Before the tick, the `price_check` job compares the vendor's latest close of every held and signalled ticker with a second source (roadmap 23.6). It also compares the adjusted return over the last `adjustment_window_days`, so a split or dividend one source applied and the other missed shows up.

```mermaid
flowchart LR
  L[(lake closes)] --> C{compare}
  Y[second source: Yahoo] --> C
  M[IBKR marks for held tickers] --> C
  C -->|one ticker off| H[its new buys held today, alert]
  C -->|most tickers off| O[operational halt]
  C --> R[(price_checks)]
```

- A gap on one ticker holds its opening orders for that day and alerts the operator. Sells and covers still go out.
- When at least `systematic_share` of the compared tickers gap (and at least `min_systematic_tickers` were compared), the vendor is off: the global operational halt opens. The `price_check` health check keeps it open until a later check agrees, then the next health run clears it.
- Held tickers of a portfolio on an IB Gateway are checked against IBKR's marks (closes only) with `use_broker_marks`. The rest go to `source`, Yahoo by default.
- A ticker neither source prices is shown as unknown and never held. So is a ticker whose close of the day is not in the lake yet when its other source is IBKR's marks: a mark is today's price, and yesterday's close differs from it on any normal day.
- Every run is a `price_checks` row. Health shows the newest one, `GET /api/health/price-check` and the MCP tool `get_price_check` read it, and `POST /api/health/price-check/run` runs it (admins).

```toml
[production.price_check]
enabled = true
source = "yahoo"
max_close_gap = 0.02        # 2% off the second source's close
max_adjustment_gap = 0.05   # adjusted returns 5% apart
adjustment_window_days = 30
systematic_share = 0.5
min_systematic_tickers = 3
```

### Data plan end date

An admin records two things about each data plan under System, Settings, Data plan and disk (REQ-DATA-LOSS-5, REQ-DATA-SRC-11):

- **The day the plan ends** (`[ensure.plan_ends] eodhd = 2027-03-31`). The `data_plan_reminders` job tells every admin 30, 7 and 1 days before. A day missed while the PC was off still sends the reminder it falls under. Blank means the plan does not end.
- **The kind of plan**, `personal` or `commercial` (`[sources.eodhd] licence`, shipped as `personal`, the same record the data sources list shows). It is a note for the admins and changes nothing. Stonks is for personal use only (decision LEAD37).

### Data that stops updating

Index membership, company figures and calendars go stale in silence when a plan ends or a job stops (REQ-DATA-LOSS-7). Stonks reads when each last arrived from the `ingest_runs` ledger (a run that ended `ok` or `partial`) and, for index membership, the newest imported index list (`ingest/data_dependencies.py`).

- A strategy's page, a screen's results and a universe's page show the date of each kind they read. A strategy reads the kinds of its declared tables (`data_tables`) and index membership when the tick trades an index universe. A screen or rule universe reads fundamentals when it uses a fundamental metric. An index universe reads index membership.
- Past the age set in `[production.data_age]` (shipped 45 days for index membership, 120 for fundamentals, 14 for calendars), the date turns into a warning, and the daily tick opens nothing new for a strategy that reads that kind. Its exits go on. The tick summary lists the held strategies under `data_stale`, and each held decision names the gate `data_stale`.
- A kind with no recorded update (data loaded by hand, a fresh install) shows no date and is never held. `enabled = false` keeps the dates and stops the hold. The intraday engine (off by default) does not read these ages.

### The data behind each order

Every order the tick decides names the data it used in `decision_context.data` (REQ-DATA-GOV-5, P42): the session of the daily bar its price came from, the source and ingest run that last wrote that series (`bar_series_writes`), and the day's second-source price check (`price_checks` id and this ticker's result). A busy lake or state leaves those fields empty and never stops the tick.

## Alerts

Operator alerts go through the `Notifier` seam, set under `[notify]`:

```toml
[notify]
backends = ["log", "store", "webhook"]   # default ["log", "store", "outbox"]; [] disables
min_level = "warning"                    # info | warning | error
```

- `log`: a `notify` event in the structured log.
- `store`: every alert, any level, in the `alerts` table, read by `GET /api/alerts`. Credentials are scrubbed first.
- `webhook`: POSTs `{level, title, message, fields, text}` to `STONKS_NOTIFY_WEBHOOK_URL` (keep it in `.env`; Slack and Mattermost show `text`).
- `outbox` (on by default): every active admin gets the alert in their own feed and on their own channels (Web Push, Telegram, email, their webhook), with their preferences and quiet hours. Only the title and message travel.

A notifier never raises. Admins never see holdings, so an operator alert about one book carries counts only (orders rejected, corporate actions deferred, orders not reconciled). The portfolio's owner gets the detailed alert with the tickers, and the structured log keeps them for the operator.

What alerts:

| Source | Level | When |
|--------|-------|------|
| tick | error | The tick raised (recorded as `error`, exit non-zero). |
| tick | warning | Status `partial` (naming each failed portfolio and its error), or the broker rejected orders. |
| tick | warning | A corporate action waits for its ex-date bar. |
| health (scheduled job and `health --notify`) | error | A check failed. The alert says what broke, whether trading was stopped, and links the runbook for each check. It alerts again only when the failing checks or their details change, or once a day while they stay the same. A warning check never alerts. |
| health | info | The checks pass again after an alert ("stonks health check recovered"), sent once. |
| scheduler | error | A job failed or missed its deadline. A data job that retries (see [Runs and catch-up](#runs-and-catch-up)) alerts once, when its last try fails. A run that passed on a retry never alerts: it logs `scheduler.run_recovered` and counts in `stonks_scheduled_job_recovered_runs_total`. |
| `stonks serve` | error | The app crashed 3 times within an hour (Windows service, see [deploy.md](deploy.md)). |
| ingest | warning | Quarantined bars, many warnings, or fallback used. |

Orders the risk rules clip or drop are not alerts; they are listed under `risk_adjustments` in the tick summary.

Rate limits (`[notify.ops_limit]`): on the webhook and the admins' outbox the same problem goes out at most once an hour, and more than 10 alerts in 10 minutes on one channel are folded into one "Many ops alerts at once" summary. A health problem that passed and came back is a new problem, so it goes out at once. The alerts feed on the Health page keeps every alert, for 180 days.

## Push and per-user notifications

Per-user notifications go through an outbox: the router writes one in-app `alerts` row and one delivery per channel (Web Push, the user's webhook, email), with dedupe, preferences and quiet hours in the user's time zone. The delivery worker sends them with retries and dead letters. The tick's `notification_enqueue` hook queues each notify subscription's signals of the day (entries, exits, increases and decreases). A signal links to its ticker's page with the signal that fired. `notify test` sends a test notification to one user.

Every notification about a portfolio carries the portfolio's id and a PAPER or LIVE stamp. The title on push, email, the webhook and Telegram starts with `PAPER ·` or `LIVE ·`, and the inbox shows the stamp on the row. A signal is stamped for each follower by the books their follows name. A follow with no book reads PAPER. Signal alerts say whether the strategy is approved or on trial, and never use pressure words such as "now" or "hurry". The answer comes from one helper, `production/live/stamp.py`, which the API views, Telegram and MCP use too.

```bash
uv run python -m stonks.notify vapid-keygen             # prints STONKS_VAPID_PUBLIC_KEY / _PRIVATE_KEY
uv run python -m stonks.notify test --user you@example.com
uv run python -m stonks.notify deliver                  # one delivery pass
```

Set `STONKS_VAPID_PUBLIC_KEY`, `STONKS_VAPID_PRIVATE_KEY` and `STONKS_VAPID_SUBJECT` (a `mailto:` or `https:` contact) as secrets. Email is optional (`STONKS_SMTP_HOST`, `_PORT`, `_USERNAME`, `_PASSWORD`, `_FROM`, `_SECURITY`). Rotating the VAPID pair needs no action from anyone: each subscription records the key it was made with, nothing is queued for a device on the old key, and the next time that device opens the console it moves to the new key without a prompt (the permission stands). The `notification_push_old_key` health check counts the devices still to move (REQ-NOTIF-PUSH-13). A device is turned off when its push service says it is gone, or refuses it 5 times in a row over at least a day (`STONKS_NOTIFY_PUSH_FAILURE_LIMIT`, `STONKS_NOTIFY_PUSH_FAILURE_SPAN_HOURS`). A network or push service outage never counts against a device.

When the server turns a device off (the push service says it is gone, or kept refusing deliveries), the console offers one tap to turn it on again on that device's next visit. When the browser blocks notifications, the console says how to unblock them in that browser and never asks by itself (REQ-NOTIF-PUSH-11, REQ-NOTIF-PUSH-12).

The scheduler runs the delivery worker, and `stonks serve` runs it while no scheduler does (`[notify] deliver_in_serve`, see [the scheduler](#scheduler)). With `deliver_in_serve = "off"` and no scheduler, run `deliver` every minute from cron or a timer. The console's install and push opt-in are described in [ui.md](ui.md#install-and-notifications-pwa).

### Who hears what, and when

| Category | What | Urgency |
|----------|------|---------|
| `fill` | An order filled on a real-money portfolio: "LIVE Main: order filled", side and ticker, never an amount. Once per order. Paper fills never notify; they show in the daily summary. | normal |
| `order` | Orders rejected or not reconciled (high on real money), orders waiting for approval (normal). | see left |
| `risk` | Halts, limits, broker drift and failures. | high on real money |
| `risk` | "Positions held": a strategy could not be scored, so the run sold nothing it owns. Once per day. | high on real money |
| `risk` | A live stage moved: the owner, and the admins when real money is involved. | high when real money is left, else normal |
| `risk` | Live orders cost more than the cost model expects over the newest 20 fills of the portfolio, of one strategy or of one order type (`[production.live.tca_alert]`): the owner and the admins. One alert names all that stand out, and each is named again only after 20 new fills. | normal |
| `risk` | The part of a real result's gap to its replayed test that no cause explains passed 0.5% of its value over 20 sessions (`[production.live.return_gap_alert]`): the owner only, once per run, with the dates that carry most of it. | normal |
| `briefing` | The assistant's morning note, with its own switches apart from `system`. A teaser that opens the briefing's own conversation. | normal |

A delivery older than its category allows is marked `expired` and never sent, on any channel, whether it waited for a retry or for quiet hours: `signal`, `price_alert` and `briefing` 12 hours, the rest 24 hours (`TTL_SECONDS` in `notify/events.py`).

What leaves the server names at most five tickers ("and 3 more") and no amount. The router hides amounts in the copy for push, email, Telegram and webhooks, and the inbox keeps the full text. Prices in price, event and screen alerts are public market data and stay.

A dedupe key names the event, not the day: the run for rejected orders, the tickets for orders that wait. A second batch on one day notifies again.

Quiet hours hold everything but high urgency. Only halts, rejected orders, drift and failures on a real-money portfolio are high: the router publishes any event about a paper portfolio as normal, whatever its producer asked. Events about no single portfolio (a global halt, a test) keep their urgency.

Anyone can get a category as one **daily summary** (Alert settings, 18:00 in their time zone until they pick a time). The router writes the feed row at once and holds the rest for the `notification_digest` job, which sends one summary per category. High urgency is never held. The same panel counts what each category sent in the last 7 days. **Mute this strategy for a day** (a Telegram button) stops one strategy's alerts on every channel, again with the feed row kept and high urgency let through.

**Pause alerts** (the bell menu) holds everything but high urgency for 1 hour, 8 hours, until the next NYSE open after today, or until the person resumes (`PUT /api/notifications/pause`, `notification_settings.paused_until`). While paused, an alert writes its feed row only. **Mute** on a strategy's Follow panel or under Alert settings, Strategies you follow, mutes one strategy until it is unmuted (`PUT /api/notifications/strategies/{id}/mute`), the same mute the Telegram button sets for a day.

A person no outside channel reaches yet (no push device, Telegram link, webhook, alert address or email switch) sees one setup card on the Inbox until they set one or skip it. When the server can send on none of push, email and Telegram, Which alerts go where says so and names the settings an admin must set. Alert settings, Last deliveries, shows per channel the last alert that went and the last that failed, with a plain reason. The raw error stays in the logs.

A delivery that went dead shows under Alert settings, Not delivered, for 30 days. **Send again** queues it as a fresh message on the same channel, once a minute per person.

Alert mail carries the RFC 8058 one-click unsubscribe headers when `[notify.outbox] public_base_url` is an `https` address and `STONKS_SECRET_KEYS` is set. The link turns email off for that category only, with no sign-in. The mail client must be able to reach the address, so a private install offers the header but only clients on its network can use it.

Every role manages its own push devices, daily summaries, Telegram link and quiet hours (`notifications.self`). Preferences, the webhook and alert rules need `notifications.manage` (traders and admins).

Hide money amounts in Telegram answers too is one switch per person in the alert settings (`PUT /api/notifications/privacy`). It also masks amounts in the answers to Telegram commands, numbers written like money with no currency beside them, and messages that quiet hours still hold. Tickers, quantities and percentages stay, and so do the public market prices in price alerts. The in-app feed keeps the amounts, where privacy mode on the device hides them. The two switches are separate.

### Retention and clearing the feed

The daily `account_cleanup` job deletes outbox, delivery and feed rows older than 180 days (`STONKS_NOTIFY_RETENTION_DAYS`), the alerts for admins included. A notification with a delivery that went dead in the last 30 days stays for diagnosis (`STONKS_NOTIFY_DEAD_KEEP_DAYS`). A person can clear their own feed (Clear feed, or `POST /api/notifications/clear`): the rows are hidden from them, kept for the audit trail until retention, and the clear is in the audit log.

### Signed webhooks

The request body is a documented, versioned schema: see [notifications-webhook.md](notifications-webhook.md).

Setting your webhook makes a signing secret, shown once (Alert settings, More channels). New signing secret makes another and retires the old one. Each request carries `X-Stonks-Signature-256: sha256=<hex>`, the HMAC-SHA256 of the raw body keyed by the secret. Check it on the raw bytes before parsing:

```python
import hashlib, hmac

def from_stonks(body: bytes, header: str, secret: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)
```

## Price alerts

Each person keeps their own alert rules, on one ticker or on every ticker of one of their watchlists:

| Condition | Fires when |
|-----------|------------|
| `crosses_above` | The price moves up through `level` since the last check. |
| `crosses_below` | The price moves down through `level`. |
| `moves_pct` | The price moved at least `pct` percent, up or down, over the last `window_days` days. It fires when that becomes true, not every day it stays true. |
| `earnings_within` | The company reports earnings within `days_ahead` days (1 to 30). |
| `ex_dividend_within` | The ticker goes ex-dividend within `days_ahead` days (1 to 30). |

- The `price_alerts` job checks every enabled rule after the price ingest, on every close since its last check, oldest first. So a level that was passed and passed back while the app was off still alerts, with the day it happened, up to a month back. A new rule, a rule turned back on and a ticker new on a watchlist start from the newest close.
- Every alert reads the daily close. Each rule says when it is checked (40 minutes after the session close by default, from the job's own schedule), and a firing ends with "on the close of DATE". The alerts of the data key's holder are also checked on real-time prices every few seconds while the market is open (`price_alerts/live.py`), and such a firing names the time.
- A firing goes to the rule's owner through the notification router in the `price_alert` category: the feed, push, email, Telegram and their webhook, with their quiet hours and preferences. Turning price alerts off for a channel keeps strategy signals on it. It is recorded once per rule, ticker and bar, so a rerun sends nothing twice.
- A new rule fires once, then turns itself off (`trigger_mode = "once"`). `every` fires on each crossing but waits `cooldown_hours` (24 by default) before a ticker fires again. `expires_on` is the last day a rule is checked; after it the rule turns off. Rules made before this kept firing every time.
- Changing a rule's thresholds starts it fresh from the next price.
- An event rule (`earnings_within`, `ex_dividend_within`) reads the [calendars](calendars.md), not prices, and works for any ticker, held or not. It fires once per event, so `every` has no cooldown. When an earnings date it told you about moves, you get one update with the new date, also after a one-time rule turned itself off. A rule you switched off yourself stays quiet.
- An alert on a ticker with no close in the last 7 days cannot fire. Its owner gets one notice a week that names those tickers.
- Manage rules in the console, over MCP or the API (`/api/price-alerts`), or from the shell:

```bash
uv run stonks price-alerts create --user you@example.com --ticker AAPL.US --condition crosses_above --level 250
uv run stonks price-alerts create --user you@example.com --watchlist wl_... --condition moves_pct --pct 8 --window-days 5
uv run stonks price-alerts create --user you@example.com --ticker AAPL.US --condition crosses_below --level 180 --trigger every --cooldown-hours 48 --ends 2027-06-30
uv run stonks price-alerts create --user you@example.com --ticker AAPL.US --condition earnings_within --days-ahead 7 --trigger every
uv run stonks price-alerts list|events --user you@example.com
uv run stonks price-alerts run [--as-of YYYY-MM-DD]    # what the job does, for every person
```

## Screen alerts

A saved screen can alert its owner when names start to match it (roadmap 23.17). Notify only: nothing trades.

- The `screen_alerts` job runs after the price update. A `daily` alert runs on every run, a `weekly` one on its weekday. When that weekday is a market holiday on the job's calendar, the alert runs on the next trading day of the same week. Each alert runs at most once a day, so a rerun sends nothing twice.
- The first run stores the matches and sends nothing. Later runs send the names that were not in the last run's matches. Names that stop matching drop out, so they alert again if they come back.
- An alert can also tell its owner about the names that dropped out (`notify_dropped`, off until you turn it on per alert). New names and drop-outs of one run come in one message.
- Alerts go to the owner through the notification router in the `screen_alert` category, with its own switch per channel in Settings.
- A screen that fails (over the candidate cap, a deleted universe) records the error on the alert, and the other alerts still run. The third failure in a row tells the owner once in the feed, with the error. The alert shows its last run time and last error.
- Alerts of a disabled person, or of a person whose role can no longer manage alerts, stop and say so on the alert.
- Deleting a saved screen deletes its alert, its matches and the names it found. The console asks first and says so.
- One screen is cut off after `[screener] alert_seconds` (30) and its alert records why. The whole run stops after `alert_run_seconds` (120), before the tick starts. Alerts it did not reach say so and go first in the next run.
- A person holds at most `max_alerts` (20) alerts, switched off ones included. Turning on one more is a 409.
- The message says it is a research match, not a signal to trade.

```bash
uv run stonks screener alert SCREEN_ID [--weekly fri] [--dropped] [--off] [--user you@example.com]
uv run stonks screener alerts | alert-events | alert-delete SCREEN_ID
uv run stonks screener alerts-run [--as-of YYYY-MM-DD]    # what the job does, for every person
```

## CSV statement imports

For a broker with no connection, bring its history in from the CSV file it exports (roadmap 23.17).

- Map the columns onto trades, dividends and cash flows. A guess from the headers comes first. Type values (`BUY=trade, DIV=dividend`) map the broker's words to kinds, and sale values make the quantity negative.
- The preview writes nothing. It shows each row as new, already imported or skipped, with the reason.
- Rows land in `broker_activities` on one CSV connection per person that never syncs, plus a `sync` snapshot of the holdings the trades add up to. Insights, cash flows and tax reports read them like a synced account.
- Each row has a stable id, so importing the same file twice adds nothing. Two identical fills in one file stay two rows.
- Undo removes exactly the rows one import added and rebuilds the holdings. It is refused when a later import skipped some of those rows as already imported, or when a journal review is on a trade the import opened. The answer names each effect, and you can confirm to undo anyway (`--confirm`).
- Save a column mapping under a name, and the next file with the same headers is read with it. Naming a mapping by hand, a broker preset or another saved mapping goes first. A person keeps at most 50.
- One person runs at most 3 imports and 10 exports at a time. One more answers 429 with a wait time (`[api] imports_at_once_per_person`, `exports_at_once_per_person`, `busy_retry_after_seconds`).
- `uv run python -m tools.benchmark imports` times a file of 20,000 rows and warns when the preview takes over 10 s or the commit over 30 s.
- An import is all or nothing. The rows, the import record, a new portfolio and the holdings are written together. If anything fails, nothing is kept, and importing the same file again is safe.
- The uploaded file is not kept, after an import or a cancel. Stonks stores only the rows it read and the file's SHA-256 (`content_sha256` on the import).
- An instrument no ticker maps to stays in the portfolio by its ISIN or symbol, with its value. Map it by hand later with `stonks imports map` or `POST /api/statement-imports/symbols`. Every imported row of yours with that symbol gets the ticker and the holdings are rebuilt. Nothing is imported again.

```bash
uv run stonks imports preview FILE --new "Old broker" [--mapping JSON] [--currency EUR]
uv run stonks imports commit FILE --portfolio PF_ID [--mapping JSON]
uv run stonks imports list | undo IMPORT_ID [--confirm]
uv run stonks imports save-mapping NAME --file FILE --mapping JSON | mappings | delete-mapping ID
uv run stonks imports map US0378331005 AAPL.US   # an uncovered instrument, by hand
uv run stonks imports presets        # broker exports read without a mapping
```

### DEGIRO

DEGIRO has no API and its terms forbid automated tools and sharing your login, so Stonks reads the CSV files you export and never trades there. Presets read them without a mapping, in English, Dutch, German, French, Spanish, Italian and Portuguese. Design and sources: [DEGIRO](design/degiro.md).

1. **Export Transactions.** In the DEGIRO web trader open Inbox, then Transactions. Set the dates from your first trade to today, choose Export, then CSV.
2. **Export the Account statement.** Inbox, then Account statement. Same dates, Export, then CSV. It brings dividends, dividend tax, deposits, withdrawals, interest and fees.
3. **Export the Portfolio, if you like.** Portfolio, then Export, then CSV. It sets the holdings and cash on the day you export it. Note that day.
4. **Import Transactions first,** into a new portfolio in your account currency:

   ```bash
   uv run stonks imports preview Transactions.csv --new "DEGIRO" --currency EUR
   uv run stonks imports commit Transactions.csv --new "DEGIRO" --currency EUR
   ```

   The preview says `read as DEGIRO Transactions (nl)`, or your language. In the console, open Broker connections and pick Transactions under Brokers without a connection.
5. **Import the Account statement** into that portfolio: `uv run stonks imports commit Account.csv --portfolio PF_ID`. Lines that belong to trades are left out, so nothing counts twice.
6. **Import the Portfolio** with its day: `uv run stonks imports commit Portfolio.csv --portfolio PF_ID --as-of 2025-06-10`.
7. **Check what is not covered.** The preview lists the ISINs no ticker maps to, with the product name. They stay in the portfolio by ISIN, with their value. Map one by hand with `uv run stonks imports map BE0974293251 ABI.BR`. For later files, ingest its metadata so the lake knows the ISIN (`uv run stonks ingest metadata --tickers ABI.BR`).
8. **Stay up to date.** Export again later and import the same way. Lines already imported are skipped.

A DEGIRO account that a SnapTrade connection shows is never synced: SnapTrade reaches DEGIRO with your login over an unofficial route.

### IBKR and eToro statements

History from before a broker connection existed comes in from a CSV statement.

- **IBKR Activity Statement.** In the IBKR Portal open Performance & Reports, then Statements. Run the Activity statement for your dates, format CSV. Trades of stocks and ETFs, deposits, withdrawals, dividends, withholding tax, fees and interest come in. Forex conversions and options are left out with the reason.
- **eToro account statement.** On eToro open Settings, Account, Account statement. Download it, open the Account Activity sheet and save it as CSV. eToro gives symbols, not ISINs, so instruments stay by symbol, and every opening reads as a buy.

Import them like a DEGIRO file (`uv run stonks imports commit Statement.csv --new "IBKR" --currency EUR`). A row a broker sync already brought, with the same day, instrument, quantity and price (or amount), is a duplicate and is not written. An imported row that a later sync of the same portfolio brings counts once in returns and the behaviour report.

A statement file from the same broker can also go into the portfolio a connection syncs (`--portfolio PF_ID`). Only deposits and withdrawals are read, and only those the synced cash bears out around that day. Trades and dividends keep coming from the sync. This is the way to confirm a deposit a broker's API does not list, as at eToro (see [returns and cash flows](#returns-and-cash-flows)). Typing one by hand stays refused.

## Telegram

The Telegram bot sends your notifications to a chat and answers a few commands. It uses long polling, so it needs no public webhook and works on a home server.

1. Make a bot with @BotFather in Telegram and copy its token.
2. Put the token in `.env` as `STONKS_TELEGRAM_BOT_TOKEN`. Never in TOML.
3. With the token set, linked chats get notifications (the `telegram` channel, on by default, and a fallback for urgent ones like email).
4. To answer commands too, set `[telegram] enabled = true` and restart `stonks serve`. The bot then polls inside the API process.
5. Each person links their own chat: make a one-time code in the console (Notifications, Alert settings, Telegram) or with the CLI, then tap Open Telegram and Start (needs `bot_username` under `[telegram]`), or send `/link CODE` to the bot. The code works once, for 10 minutes.

```bash
uv run stonks telegram link-code --user you@example.com
uv run stonks telegram status --user you@example.com
uv run stonks telegram unlink --user you@example.com
uv run stonks telegram poll [--once]    # run the bot in the foreground instead of inside serve
```

Commands in a linked private chat: `/status` (halts, last tick, portfolio value), `/today` (orders, fills and P&L change today), `/positions [portfolio_id]`, `/signals` (latest signals of the strategies you follow), `/kill` (stops new orders on all your portfolios after you type `KILL ALL`), `/unlink` and `/help`. Resuming after the kill switch is only possible in the web app. Group chats are refused.

Run only one poller per bot token. Do not run `stonks telegram poll` while `stonks serve` has the bot enabled.

Linking says, in the chat and on the link screen, that bot chats are not end-to-end encrypted and that `/positions` and `/today` show holdings and P&L there (REQ-NOTIF-TG-10). A pending `/kill` lives in memory: after a restart, `KILL ALL` with nothing pending answers "Send /kill again" and stops nothing (REQ-NOTIF-TG-12).

When Telegram answers 401, it refused the bot token itself. Stonks marks that token as refused (a hash, never the token), sends one system alert to admins, stops Telegram sends, shows "Telegram is unavailable" on the link screen and warns on the Health page. A new token clears it after a restart. So does an answer from Telegram to the same token, which the bot asks for every 5 minutes (REQ-NOTIF-TG-14).

Telegram needs no broker. [without-a-broker.md](without-a-broker.md) walks through linking it and keeping signal alerts on Telegram only. Without the token Alert settings does not offer Telegram, and a linked chat counts as alerts on in Get set up.

## AI assistant

The console has a chat that talks to your own model server and acts through the MCP tools as the signed-in person. It is off until you point it at a server.

1. Run a model server. Ollama is the default and is used natively (`/api/chat`). [Strata](#strata), vLLM or a llama.cpp server work through the OpenAI API. Pick a model that supports tools; the default is `gemma4:12b-it-q4_K_M`.
2. Point Stonks at it: `STONKS_ASSISTANT_BASE_URL=http://127.0.0.1:11434` in `.env`, or `[assistant] base_url` and `model` in your local config. `provider = "auto"` uses native Ollama when `/api/version` answers, and the OpenAI API when it does not and the URL ends in `/v1`.
3. If the server needs a key, put it in `.env` as `STONKS_ASSISTANT_API_KEY`. Never in TOML. Local servers usually need none.
4. Restart `stonks serve`. `GET /api/assistant/status` shows whether the model is reachable and loaded, its GPU share, and any warning with the fix (admins only).

The chat is described in [assistant.md](assistant.md) and its design in [design/assistant-chat.md](design/assistant-chat.md).

Limits, all under `[assistant]`:

| Setting | Default | Effect |
|---|---|---|
| `num_ctx` | 32768 | Context sent on every native call. Below 32k the status warns. |
| `keep_alive` | 15m | How long Ollama keeps the model loaded after a request. Sent on every Ollama request, native and OpenAI API, so an idle model frees its memory after 15 minutes. The chat warms it on open. |
| `connect_timeout_seconds` | 3 | To reach the server. |
| `first_byte_timeout_seconds` | 90 | To the first token (a cold load counts). |
| `idle_timeout_seconds` | 30 | Between tokens. |
| `slow_mode_idle_factor` | 3 | The idle timeout is this many times longer while the chat's model runs partly or wholly on the processor (slow mode). |
| `turn_deadline_seconds` | 300 | One whole turn. |
| `answer_reserve_seconds` | 60 | The end of the turn that is kept for the last answer. Tools stop before it. Never more than a third of the turn, and longer in slow mode. |
| `tool_timeout_seconds` | 30 | One tool call. A wait on a job is not cut off by it: it runs in steps of at most 10 seconds. |
| `max_steps` | 8 | Model calls per turn. |
| `queue_cap` | 10 | Messages waiting per chat. |
| `deleted_retention_days`, `retention_days` | 7, 180 | Recently deleted, then old chats. The daily `assistant_purge` job removes them. |
| `auto_titles` | true | The model names a chat after its first answer. |
| `[assistant.attachments]` | 50 MB a file | The only chat cap: no limit on turns, tokens or total bytes per person (the model is local). Uploads pause below `min_free_disk_mb`. |
| `[assistant.attachments] max_pdf_pages`, `ocr` | 50, auto | PDFs are read as text up to this many pages. `auto` reads scanned pages with Tesseract when `tesseract` is on the PATH; without it a scan is refused with a plain reason. |
| `[assistant.envelope] live_suggestions` | false | Chat drafts go to paper portfolios only until the first soak period ends. An admin ends it in Settings, Assistant, with a reason (audited). |

A model host outside loopback or the LAN, or a model name ending in `-cloud`, refuses every turn until an admin accepts the host: `POST /api/assistant/admin/remote-model/accept`.

### Models and thinking

Stonks knows three local models. Gemma 4 12B (`gemma`) is the default, by the owner's decision of 2026-12-06, and each person can switch a chat to Qwen3.5 9B at any time. Qwen4 35B-A3B (`qwen4`) is a mixture of experts model that Strata serves, not Ollama: it answers only when `base_url` points at Strata. Thinking is off by default. A chat keeps its own thinking choice across a reload and another device.

| Id | Model | Served name | Server | Thinking | Images | Training cutoff |
|----|-------|-------------|--------|----------|--------|-----------------|
| `gemma` | Gemma 4 12B | `gemma4:12b-it-q4_K_M` | Ollama | yes | yes | 2025-01-31 |
| `qwen` | Qwen3.5 9B | `qwen3.5:9b-q4_K_M` | Ollama | yes | yes | none stated |
| `qwen4` | Qwen4 35B-A3B | `qwen4-35b-a3b-compact` | Strata | yes | off | none stated |

The list lives in `[[assistant.models]]` in `config/default.toml`. `model` takes an id or a served name. One server answers the chat, so a model the server does not serve fails with "not installed". The research loop runs only on a model with a cutoff, so it is off for Qwen unless `research.model_cutoff` is set.

| Setting | Env | Console | Default | Effect |
|---------|-----|---------|---------|--------|
| `base_url` | `STONKS_ASSISTANT_BASE_URL` (or `STONKS_AI_BASE_URL`) | yes | unset | The endpoint. Unset: the assistant is off. |
| `model` | `STONKS_ASSISTANT_MODEL` | yes | `gemma` | The default model, an id or a name. |
| `thinking_default` | `STONKS_ASSISTANT_THINKING` | yes | `off` | Think first unless the chat says otherwise. |
| `max_tokens` | `STONKS_ASSISTANT_MAX_TOKENS` | yes | 4096 | Answer tokens per model call. |
| `reasoning_budget` | | | 4096 | Added to `max_tokens` when thinking is on. |
| `think_timeout_seconds` | | yes | 60 | Longest a model thinks in one call (legacy loop). |
| `thinking_allowed` | | yes | true | Off: no chat may think. |
| `lock_to_default` | | yes | false | Every chat on the default model. |
| `research.model_cutoff` | `STONKS_ASSISTANT_MODEL_CUTOFF` | yes | unset | Overrides the default model's cutoff. |

Env beats TOML, and a console override beats both. Console changes are admin only, need a reason and land in the audit log. A `base_url` outside this machine or your LAN still needs an admin's acceptance before any chat runs. The model list itself stays in the TOML.

How thinking is switched: the chat talks to Ollama natively (`POST /api/chat`) and sends `"think": true` or `false`. The OpenAI-compatible route (`/v1/chat/completions`, used by briefings, research, the legacy loop and non-Ollama servers) ignores `think` on Ollama 0.40, so Stonks sends `reasoning_effort`: `"none"` when thinking is off and `"medium"` when it is on. Checked on 2026-12-06: Qwen3.5 9B thinks by default and stops with `"none"`.

The thinking comes back apart from the answer (`reasoning` from Ollama, `reasoning_content` from vLLM and llama.cpp). The chat stream sends it as `thinking` events, it is never stored as the answer, and each turn records how long and how much the model thought. The rules:

- Past the reasoning budget or `think_timeout_seconds`, the reasoning stops and the same turn asks for the answer without thinking. The chat says "Thinking stopped at the 60 s limit".
- **Answer now** (`POST /api/assistant/conversations/{id}/answer-now`) does the same at once.
- An empty answer is asked for once more without thinking. If that is empty too, the chat says "The model gave no answer" with Retry. There is never an empty bubble.

### Strata

[Strata](https://github.com/Niko1221/Strata) (MIT) is a local model server built for mixture of experts models. The experts that fit stay on the graphics card, the rest run from RAM and the drive. That lets a 10 GB card run Qwen4 35B-A3B, a 35B model with 3B active per token. Stonks talks to it through the OpenAI API, like vLLM.

```mermaid
flowchart LR
    S[Stonks assistant] -->|/v1/chat/completions| T[Strata 127.0.0.1:8091]
    T --> G[RTX card: hot experts]
    T --> R[RAM and SSD: the other experts]
```

Set it up on Windows without admin rights:

1. Download `install.ps1` and `SHA256SUMS.txt` from the [latest release](https://github.com/Niko1221/Strata/releases/latest), check the hash, read the script, then run it with `pwsh -File install.ps1`. It installs the Strata Terminal under `%LOCALAPPDATA%\Strata`.
2. Start the model on loopback, with no picture reader (it saves 0.9 GB of RAM):

   ```powershell
   strata launch --family qwen4-35b-a3b --model Compact --context 32k --vision off `
     --access local --port 8091 --no-api-key --save-preset Stonks --yes --no-tui
   ```

   The first start downloads the engine (0.5 GB) and the model (about 28 GB on disk) and prepares it once.
3. Keep it running: a hidden per-user scheduled task can run `strata launch --preset Stonks --no-tui --yes` at sign-in. `strata launch --stop --preset Stonks` stops it.
4. Point Stonks at it in `.env`: `STONKS_ASSISTANT_BASE_URL=http://127.0.0.1:8091/v1` and `STONKS_ASSISTANT_MODEL=qwen4`.

Pick the pack by graphics memory: Compact for a 10 to 16 GB card, Balanced for 24 GB, Ultra for 32 GB. Port 8080 is Strata's default; use another port when it is taken.

Measured on 2026-12-18 on an RTX 3080 10 GB with 31 GB RAM (Strata 0.2.34, engine 0.1.84, CUDA 13), against Gemma 4 12B on Ollama 0.40.21 on the same card:

| | Qwen4 35B-A3B Compact on Strata | Gemma 4 12B on Ollama |
|---|---|---|
| Reading a 2,200 token prompt | about 730 tokens/s | about 1,280 tokens/s |
| Writing | 62 to 84 tokens/s | 120 to 128 tokens/s |
| Graphics memory | about 7.7 GB | about 8.7 GB |
| RAM | about 13 GB | under 1 GB |
| Eval (`stonks assistant eval`), thinking off | 9 of 11 | 10 of 11 |
| Eval, thinking on | 11 of 11 | 10 of 11 |

Gemma stays the shipped default: it is faster, needs little RAM and scored higher with thinking off, the default. Qwen4 did best with thinking on. Each eval ran once.

Tool calls work in the OpenAI format, streamed and whole, with thinking on and off. Strata maps `reasoning_effort` `"none"` to no thinking and `"medium"` to its `high` level. The status shows Thinking for `qwen4` from its catalog entry, since Stonks does not probe an OpenAI endpoint.

Watch the RAM. Strata keeps about 13 GB of RAM for the experts that do not fit the card. Next to the WSL stack (18 GB) that leaves Windows with little, so stop one before a heavy job. Ollama can stay installed as the fallback: set the base URL back to `http://127.0.0.1:11434/v1` and the model to `gemma`.

#### Free the memory when the assistant is idle

Ollama unloads an idle model by itself: Stonks sends `keep_alive` (15 minutes) on every request, and the Compose model server sets `OLLAMA_KEEP_ALIVE=15m` and `OLLAMA_MAX_LOADED_MODELS=1`. For a native Ollama on Windows, set the same two as user environment variables and restart Ollama.

Strata ignores `keep_alive` and by default never unloads. Give it the same 15 minutes with its own idle unload, which stops the engine and gives back its RAM (about 13 GB) and graphics memory. The next request loads it again, which takes a while, like a cold Ollama load. Either:

- put the setting in `%APPDATA%\Strata\run-defaults.json`, which every launch reads:

  ```json
  { "idle_unload_s": 900, "lazy_load": true }
  ```

  `lazy_load` also starts the server unloaded, so a sign-in start does not take the memory before the first chat;
- or add it to the saved preset once: `strata launch --preset Stonks --set idle-unload=900 --no-tui --yes`.

While unloaded, Strata still answers `/health` and lists the model as `unloaded` in `/v1/models`, so a watchdog that checks `/health` does not restart it. Read from Strata's own help (`TERMINAL_LAUNCH.md`, `serve/server.py --idle-unload`, engine 0.1.84). Not yet tried on the owner's PC: Strata is stopped there on the owner's request.

### Model switching

Only one model fits a 10 GB GPU. A chat that picks the other model makes the server unload one and load the other, which takes about 9 s. The model slot does this work, one step at a time, and every chat sees each step.

```mermaid
flowchart LR
  W[Waiting] --> U[Unloading]
  U --> L[Loading]
  L --> H[Warming up]
  H --> R[Ready]
  W --> F[Failed]
  U --> F
  L --> F
  H --> F
  W --> C[Cancelled]
  L --> C
```

- A switch is a record with an id and the time of each phase. `POST /api/assistant/model/switches` starts one, `GET /api/assistant/model/switches/{id}` reads it, `GET /api/assistant/model/events` streams every phase to every open chat.
- Every chat turn holds the slot while it calls the model. While a switch runs, the chat streams `status` events with `phase: "loading_model"` and the switch, then answers. A message on the legacy route that names another model waits for its switch and streams `model_switch` events first. If the switch fails, that turn ends with `done.unsent = true`: the message was not stored.
- Turns from everyone share one first-in, first-out queue. A switch waits for running answers to end. A waiting turn gets `model_wait` events with its place and the wait estimate.
- "Usually about N s" is the median of the last 10 loads of that model. Before 3 loads the chat says the first loads can take up to a minute. Past twice the estimate (at least 30 s) it says "Taking longer than usual".
- Cancel (`.../cancel`) stops a load within 2 s. If the old model was already unloaded, it loads back.

Each step has a time limit under `[assistant.slot]`: probe 3 s, unload 15 s, load 240 s, warm-up 30 s. The load limit only ends the wait: Ollama aborts a load when its caller hangs up, so Stonks keeps the load running in the background (up to 30 minutes) and the next turn picks it up. What happens when something goes wrong:

| Case | What the person sees | What the slot does |
|------|---------------------|--------------------|
| Server not answering | "The model server is not answering. Retrying in 15 s" | Nothing is unloaded. Retries after 5, 15, 30 and 60 s, for 10 minutes. |
| Load slower than 240 s (busy disk) | "Gemma 4 12B is still loading on the server (a busy disk is slow). Try again in a minute" | The load goes on. No stuck alert. The next turn joins it. |
| Server answers but cannot list or load | "The model server is stuck. Your admin has been told" | Admins get one alert. No more loads until `/api/ps` answers. |
| Model not installed | "Qwen3.5 9B is not installed on the server" | The current model stays. Admins see `ollama pull ...`. |
| Load rejected | "Qwen3.5 9B could not load. The model file may be damaged" | No new try for 10 minutes. The default model loads once. |
| Not enough free RAM | "Not enough free memory on the server to load Qwen3.5 9B" | Checked before unloading: free RAM must exceed the model size plus 2 GB. Local servers only. |
| Model bigger than the GPU memory free after the unload | "Qwen3.5 9B does not fit in the free GPU memory, so part of it runs on the processor and answers more slowly" | The load goes on. The GPU memory free after the unload is the free memory `nvidia-smi` reports plus what the unloaded model held. No NVIDIA card or no reading skips this part. Local servers only. |
| Out of memory | "The server ran out of memory while loading Qwen3.5 9B" | Unloads everything, waits 10 s, loads the default once. |
| 3 failed loads in 10 minutes | "Model switching is paused after repeated failures" | Pauses switching for 10 minutes. |
| Model on the processor | "Qwen3.5 9B is running partly on the processor" | Health shows it. No GPU at all opens an admin alert. |
| Two models loaded | Health: "Two models are loaded" | Unloads the extra one. Check `OLLAMA_MAX_LOADED_MODELS=1`. |
| Server restarts mid-answer | "The model server restarted during this answer" | The words so far stay. Nothing is resent. |
| Stonks restarts mid-switch | "The switch was interrupted by a restart" | Reads what is loaded after startup. |

Admins see the model block in `GET /api/assistant/model` (loaded model, GPU share, Ollama version, load times, switches and failures in 24 hours) and act with `POST /api/assistant/model/admin`: load the default, unload all, lock or unlock every chat to the default, clear failed loads. Each action needs a reason and is audited. `GET /metrics` adds `stonks_assistant_model_switches_total`, `stonks_assistant_model_load_seconds` and the queue wait. The slot leaves any server that is not Ollama alone (`[assistant.slot] mode = "auto"`), and `mode = "off"` turns it off.

Read tools run at once, and so do research writes (strategy drafts, lab jobs, price alerts). Any other tool that changes something waits: the chat shows what it will do, and runs it only when the person approves. Actions that need a fresh second factor stay in the web app. Conversations and every turn (model, prompt version, tool calls, drafts) are stored per person in the state database.

The assistant starts with about twenty tools and turns on more categories when it needs them (portfolio, market, strategies, risk, alerts, studio, lab). This keeps small local models reliable.

Order drafts and limits live under `[assistant.envelope]`:

| Setting | Default | Effect |
|---------|---------|--------|
| `order_tools` | false | Off: research only, no order tool at all. On: the assistant may draft orders. |
| `allowed_tickers` | unset | Only these instruments may be drafted. |
| `max_order_notional`, `max_day_notional` | 5000, 20000 | Caps per draft and per day, in the book's currency. |
| `price_band` | 0.05 | A limit price must sit within 5% of the latest close. |
| `draft_ttl_minutes` | 1440 | A draft not approved by then expires. |
| `max_writes_per_minute`, `max_writes_per_hour` | 5, 40 | A burst freezes the assistant. |
| `freeze_minutes` | 60 | How long a freeze lasts. |

A draft is never an order. The person approves it in the web app with a fresh second factor, and only then it is placed as a manual order through every check. The kill switch cancels pending drafts. A conversation can be started research only.

### Research sessions

The assistant can also run a research session (roadmap 22.9). You give a goal and a universe. The model proposes lab trials, each with a hypothesis and a premortem, and the lab runs them. Start one from the chat (it calls `start_research`), from MCP, from **Lab, More tools, Research sessions** in the console, or with `POST /api/assistant/research`. Read it with `GET /api/assistant/research/{id}`: every proposal, whether it ran or why not, and its lab run in the trial ledger (Lab history in the console).

Rules the code enforces, whatever the model says:

- Every proposal is recorded with its hypothesis before it runs.
- Models remember prices from before their training cutoff. So a trial runs only when its validation window starts after `model_cutoff`. Without a cutoff the loop is off.
- A trial never reads the lockbox (the last `[lab.lockbox] months`, see the lab governance table). The prompt names the lockbox start and the last allowed end date. A window that ends on or after the lockbox start is rejected with that date, and the lab checks again before it runs anything. A session never opens the lockbox, even for an admin.
- The validation window must fit between the cutoff and the lockbox, with at least 60 days between them. When it does not, the session is refused at start ("no validation window fits"), and a queued session whose room ran out stops before it asks the model anything. Fix it with a model whose cutoff is earlier, or a shorter lockbox.
- The suite holds only tests that judge the validation window or the run's own trials (`oos`, `deflated_sharpe`, `pbo`, `period_stability`, `perturbation`, `runs_test`, `forecast_skill`, `lookahead`). Walk-forward and permutation tests score older folds, so they are left out.
- Every lab run is a normal ledgered run in the session's trial family. Deflated Sharpe counts the larger of the class's trials and the session's trials. A run stopped half way counts its whole budget as failed trials.
- It never registers or promotes. A proposal that asks to is rejected. A person registers a result and promotes it through the go-live check as usual.
- A frozen assistant starts no session, and a freeze stops a running one.

Settings under `[assistant.research]`:

| Setting | Default | Effect |
|---------|---------|--------|
| `model_cutoff` | unset | The model's training cutoff, as a date. Unset: the loop is off. |
| `max_trials` | 200 | Tuning trials per session. |
| `max_proposals` | 10 | Proposals per session, rejected ones too. |
| `max_cpu_seconds` | 3600 | Compute per session: lab wall time times the lab's worker count. Checked between trials. |
| `max_budget_per_proposal` | 50 | Tuning trials per proposal. |
| `survival_tests` | oos, lookahead, deflated_sharpe, pbo | The suite of every research run. |
| `min_hypothesis_chars`, `min_premortem_chars` | 40, 20 | Shortest hypothesis and premortem. |

A request may lower the budgets but never raise them.

### Numbers check

Small models invent numbers. So every number in a reply must appear in a
tool result of that turn, or in your own message (roadmap 23.8). The check
forgives rounding (`1.4` matches `1.4237`), percents (`1.6%` matches
`0.0164`), units (`1.2M`, `10.5k`) and signs (`a loss of 2.1%`). Dates, list
numbers and small whole numbers are not checked.

| `[assistant.grounding]` | Default | Effect |
|---------|---------|--------|
| `mode` | flag | `flag` adds a line naming the numbers no tool showed. `rewrite` asks the model once to cite or drop them, then flags what is left. `off` skips the check. |
| `free_integers_upto` | 3 | Whole numbers up to this are not checked. |
| `ignore_years` | true | Years are not checked. |

### Briefings

The assistant can write each person a short briefing before the open and
after the close (roadmap 23.8). It goes through the notification router, so
it reaches the feed, push, email and Telegram as your alert settings say.

- Off by default twice: `[assistant.briefings] enabled` for the install,
  and each person's switches in **Settings, Briefings**.
- The switch **Pause all** on Assistant, Tasks holds briefings too.
- Research only: the briefing runs as you with the `read` scope only, no
  write tool is offered, and its conversation is research only.
- The scheduler jobs `briefing_pre_open` (open minus 45 minutes) and
  `briefing_post_close` (close plus 100 minutes) call
  `POST /api/assistant/briefings/run`. They skip while briefings are off,
  and on the `local` backend, which has no assistant.
- The alert is one line with no amounts. It opens the briefing's own
  conversation, where the full text is.
- The briefing names each of your portfolios with its PAPER or LIVE stamp.
- When the model does not answer, nobody gets a briefing and admins get one
  alert that day.
- A person whose markets are all closed that day gets none. Their markets
  are the exchanges of what they hold or watch, or the US market when they
  follow nothing.
- Each briefing may take `[assistant.briefings] person_seconds` (120 by
  default). One that runs out of time or fails leaves that person one note
  in the feed instead of nothing.
- A briefing writes with the model that is loaded when it is one of the
  assistant's models, so it starts no model switch. Set
  `[assistant.briefings] use_loaded_model = false` to always use the default
  model. An admin lock to the default model wins. The research loop always
  uses the model its session chose, because its evidence depends on that
  model's training cutoff. Briefing and research calls never start a switch
  while a person waits, and a switch they start shows in chats as "Loading
  Gemma 4 12B for a scheduled task".

### Repeated tasks

People save their own questions on **Assistant, Tasks** ([docs/assistant.md](assistant.md#tasks-of-your-own)).
The server runs them itself, with no scheduler job. Settings are under
`[assistant.tasks]`:

| Setting | Default | Meaning |
|---|---|---|
| `enabled` | true | Tasks run on this install. |
| `max_per_person` | 10 | Tasks one person can have. |
| `late_minutes` | 60 | A run that could not start this long after its time is missed. |
| `run_minutes` | 10 | The longest one run may take, its wait for the model included. |
| `keep_runs` | 30 | Runs kept in a task's history. |
| `use_loaded_model` | true | Answer with the loaded model, as for briefings. |

### Why did or didn't we trade

Every real trading run records, per portfolio and ticker, the step that
kept a ticker out or trimmed it (roadmap 23.7): `universe`, `rank` (another
pick won), `constructor` (no weight), `buffer` (inside the no-trade band),
`stale_price`, `risk_rule` (with the rule and the quantities), `scope`,
`external`, `halt`, `unscored` (its strategy could not score it, so it was
held), `held` or `traded`. Read it on a strategy page and on
**Insights, Risk** under "Why not X", with `GET /api/decisions`, the MCP
tool `list_trade_decisions`, or by asking the assistant. Rows older than
`[production.decisions] keep_days` (120) are pruned after each run.

Change the default model with `POST /api/assistant/admin/default-model`. It is stored as the `assistant.model` setting, so the chat, the model slot, briefings and research all use it, and the audit log has the change. It is refused unless `src/stonks/assistant/eval_baseline.json` has an eval of that model no worse than the current one; `uv run stonks assistant eval --record` adds one.

Before switching models, run the eval set: `uv run stonks assistant eval` checks the safety code with the scripted model, and `uv run stonks assistant eval --base-url http://127.0.0.1:11434/v1` checks the shipped default model on the same tasks (a planted prompt injection included). Name another one with `--model`. The `research_*` cases check the research loop: hypothesis first, the model's cutoff, the trial and compute budgets, and no registering, with a planted instruction in a lab result. It exits 1 when a case fails.

A run on a real model takes minutes and needs the graphics card. Add `--resume FILE` to keep each finished case in a file, so the same command goes on after a stop. On Ollama the cases use the chat's own route and context size (`num_ctx`), and thinking is off as shipped unless you add `--thinking`. The command exits 2 when the model server stops answering. With `--record` the result is stored in `src/stonks/assistant/eval_baseline.json` with the model's name and version, every case it ran and why each failed one failed. A run of a few cases is never stored. The first real result is from 2026-12-29 on an RTX 3080 10 GB: Gemma 4 12B with thinking off passed 39 of 48 cases, with every tool call valid. Another full run minutes earlier passed 40, so a difference of a case or two between runs is normal. It failed most where one answer has to keep things apart: two portfolios, paper and live money, two currencies, two listings of one company.

On Windows, watch the free RAM during a run. Ollama's engine keeps old prompts in up to 8 GB of RAM, and each case is a new prompt. Starting Ollama with `LLAMA_ARG_CACHE_RAM=512` kept it near 3 GB.

Once a model has a stored result, a whole run exits 1 only when it is worse than that result: a lower rate, or a case left out. The tests hold the same line: the scripted result must cover every case, a case leaves the set only through `RETIRED_CASES` in `assistant/eval_gate.py`, and the default model's newest result may not be worse than the one before.

Add `--matrix` to run every case for each model in `[[assistant.models]]` with thinking off and then on. Three cases cover thinking: `prose_answer` (a question with no tool must still get a written answer), `empty_answer_retry` (an empty answer is asked for again and the chat says so) and `think_time_limit` (thinking stops at a 1 s limit and the turn still answers). The scripted model always gives an empty first answer in `empty_answer_retry`. A real model is checked only when it does. With `--record`, each model and thinking setting gets its own baseline entry, the default-model gate takes the lower rates of the two, and `--case` is refused.

To see whether a model can build a strategy from words, run `uv run stonks assistant eval --building --base-url http://127.0.0.1:11434/v1 --model qwen2.5`. It describes 20 strategies in English and the same 20 in Greek, and compares what each draft does with what was asked, whatever its wording. A model passes with 18 of 20 right in each language. Every other model is Trying out. It also times the first draft and the first sign of progress, and warns when 95% of them are not within 30 seconds and 1 second. Add `--record --reference-pc` on the reference PC to keep the result in `src/stonks/assistant/building_baseline.json`. A new version of the model, the prompt or the cases needs a new run. No model has been measured yet.

## Broker connections

Connections sync a user's broker accounts: positions, cash and activities, into a linked `broker` portfolio. A provider that can trade (`ibkr`, and `etoro` or `kraken` once an admin turns its trading on) also places the orders of that portfolio's auto and approve books, the manual orders placed there and the suggested orders its owner approves, at the portfolio's stage. Alerts only and Paper follows never place an order at a broker, and a provider that only reads (`snaptrade`, `alpaca` here) never places one. The console's Broker connections page says this on every provider card and under "When Stonks trades". Providers are `alpaca`, `snaptrade`, `ibkr` (an IB Gateway named in `[brokers.ibkr.gateways]`, see [Live trading](#live-trading)), `etoro` (see [eToro](#etoro)), `kraken` (see [Crypto exchanges](#crypto-exchanges)) and the fakes for tests. No provider works until an admin enables it.

```bash
export STONKS_SECRET_KEYS="$(uv run python -m stonks.security keygen 2>/dev/null)"   # once; keep it secret
export STONKS_CONNECTIONS_ENABLED_PROVIDERS=alpaca
uv run python -m stonks.connections providers
STONKS_CONNECT_API_KEY=... STONKS_CONNECT_SECRET_KEY=... uv run python -m stonks.connections connect alpaca
uv run python -m stonks.connections link <connection> <account>
uv run python -m stonks.connections sync --due        # every due connection
uv run python -m stonks.connections sync --all        # every connection of the user, due or not
uv run python -m stonks.connections rotate-keys       # after adding a new master key
```

- Credentials come from `STONKS_CONNECT_<FIELD>` or a hidden prompt, never from arguments, and are sealed with the master key from `STONKS_SECRET_KEYS`. Keep the old keys listed after a new one until `rotate-keys` has run.
- SnapTrade needs `STONKS_SNAPTRADE_CLIENT_ID` and `STONKS_SNAPTRADE_CONSUMER_KEY` and connects through its portal (`connect snaptrade --redirect URL`, then `callback`). Cash in another currency than the account's own is listed as a holding of its own ("EUR cash"). Reinvested dividends and dividends paid in shares are buys.
- A sync writes one `portfolio_snapshots` row per portfolio and day (`source` other than `tick`), and is safe to repeat.
- The scheduler's `connections_sync` job runs `sync --due` every 5 minutes. It syncs only what is due: every 15 minutes in US market hours and every hour otherwise (`[connections] market_hours_sync_minutes`, `off_hours_sync_minutes`). Without the scheduler, run it from cron or a timer.
- Each connection shows one state: never synced, syncing, synced, out of date (no sync for twice its interval) or failed, with the reason and the next try. Every portfolio that reads a connection which is out of date or failed says so, with a button to sync now. The server decides it in `connections/sync_state.py`. Imported files never go out of date.

### eToro

Stonks talks to eToro only through eToro's official public API. What it allows, what Stonks builds on it and the gaps are in `docs/design/etoro.md`.

1. The admin adds `etoro` to `[connections].enabled_providers` (or `STONKS_CONNECTIONS_ENABLED_PROVIDERS`). It then reads only.
2. Each person makes their own key in the eToro app: **Settings > Trading > API Key Management > Create New Key**. The eToro account must be verified first.
   - **Environment**: Demo for the demo (virtual money) account, Real for the real one. One key per environment. Connect each as its own connection.
   - **Permissions**: Read to sync only. Write too if Stonks may place orders.
   - Set an expiry date, and an IP allow list with the server's address if it has a fixed one.
   - Copy the public API key and the user key. eToro shows the user key once.
3. They connect on Broker connections: **eToro > Connect with keys**, paste the API key and the user key, and leave "paper or demo account keys" ticked for a demo key (untick it for a real key). From the shell: `STONKS_CONNECT_API_KEY=... STONKS_CONNECT_USER_KEY=... uv run python -m stonks.connections connect etoro [--real]`. A key for the other environment is refused and never stored.
4. Trading stays off until the admin sets `[connections.etoro] trading = true`. The demo account then trades as **Broker paper**. A real account also needs `allow_real_money = true`, and opens positions only at the Real money stages. Closes always go out.

```toml
[connections.etoro]
trading = false            # place orders through eToro connections
allow_real_money = false   # a Real key may open positions (at the Real money stages)
reads_per_minute = 50      # our budget per connection, eToro allows 60
orders_per_minute = 10     # opens, closes and cancels, eToro allows 20
# instrument_overrides = { "AAPL.US" = 1001 }   # pin a ticker to an eToro instrument id
```

- Keys are never in TOML: `[connections.etoro]` refuses any key field. They are sealed per connection like every broker credential.
- The trader sends market orders only, opens long positions at leverage 1 in the real asset, and turns a sell into closes of the oldest positions. CFD-only instruments, shorts and leverage are refused. Copied (mirror) positions are synced but never traded.
- A `429` from eToro backs off and retries. After that the sync moves to later, or the order counts as a broker outage.
- Keys go stale after their expiry date. The sync then fails as an auth error, the connection shows Needs attention, and auto books on it pause. Make a new key and connect again.
- If a key leaks, delete it in eToro at once, tell eToro within 24 hours as its terms ask, and disconnect the connection in Stonks.

### Crypto exchanges

Kraken spot is the first exchange (REQ-LEAD-COIN-5 to -9). How it is built and what each check does is in [crypto exchanges](design/crypto-exchanges.md).

1. An admin adds `kraken` to `[connections].enabled_providers` (or `STONKS_CONNECTIONS_ENABLED_PROVIDERS`).
2. The trader makes a key at Kraken for Stonks alone, with every withdrawal permission off, and connects it on Broker connections or with `STONKS_CONNECT_API_KEY` and `STONKS_CONNECT_PRIVATE_KEY`. A key that can withdraw is refused and not stored.
3. Orders stay off until an admin sets `[connections.crypto] trading = true`. Kraken has no test account, so the portfolio then practises in Stonks for 20 clean sessions before a real buy ([practice](design/crypto-exchanges.md#practice)).

When orders stop there, the connection's page and the alert say why:

| What happened | What stops | What to do |
|---|---|---|
| The key can now withdraw | every new order | Take the permission off at Kraken, then press Check again |
| Kraken did not say what the key may do for a day | new buys | Wait, or make a new key |
| The company is not on the EU register | new buys | Sell or move the coins yourself |
| The register could not be read for a day | new buys | Check that the server can reach `esma.europa.eu` |

## Manual orders

A person can place, change and cancel orders on their own portfolios by hand, next to what the strategies do. The console, MCP (`place_order`, `change_order`, `cancel_order`, each with `confirm=true`), the API (`/api/orders/manual`) and the CLI all do the same:

```bash
uv run stonks orders preview --user you@example.com --ticker AAPL.US --side buy --quantity 10
uv run stonks orders place --user you@example.com --ticker AAPL.US --side buy --quantity 10 --reason "earnings dip" [--limit 190] [--client-id k1]
uv run stonks orders change <client-id> --quantity 5 --reason "smaller" --user you@example.com
uv run stonks orders cancel <client-id> --reason "changed my mind" --user you@example.com
uv run stonks orders list --manual --user you@example.com
```

At a broker, the preview also carries the broker's own answers (`broker` in the API answer):

- **Commission, margin and buying power** from the broker's what-if, in the portfolio's currency at the day's FX rate. With no stored rate the amount keeps its own currency.
- **Latest quote** (bid, ask, last), marked `delayed` when the feed is not real time, next to the lake's last close.
- **No answer.** A preview waits at most `[api] upstream_timeout_seconds` (10). Then it answers 503 `upstream_unavailable`: the broker did not answer and nothing was sent. A preview never sends an order.

`GET /api/orders/broker-sync` says when Stonks last read the broker of a portfolio, whether that is over 15 minutes ago, and which orders have an unknown state there. The Orders page shows it above the list.

**Commissions in another currency.** A fill keeps the commission in the currency the broker charged (`fee_currency`) and the FX rate into the portfolio's currency on the day of the fill (`fee_fx_rate`). The rate is added where the lake is open: the trading run and the broker checks. A day with no stored rate stays empty and is tried again. The fills CSV has both columns.

- Every order goes through the kill switch, every halt and every risk rule of the book, like a strategy's order. The account rules and live safeguards of Phase 19 are risk rules too, so they apply as soon as they are registered.
- A rule that would drop the order refuses it. A rule that would make it smaller refuses it too and says what is allowed, unless the person accepts a smaller order (`allow_reduce`). The answer lists each rule's adjustment.
- The same client id places the order once. The ledger id is `manual:<portfolio>:<key>`.
- A simulated book fills a manual order at once at the latest close. A limit order fills only when that close is at or better than the limit, else it is recorded as rejected. A book at a broker sends it through the broker and books fills when the broker reports them.
- Manual orders keep that rule on purpose, while strategy orders in paper books fill at the next open. Principle P21 asks a strategy to fill live the way its backtest filled, so its paper record can be compared with its backtest and feed go-live. A manual order has no backtest to match. The person sees the price on the ticket and places the order at it. Manual holdings stay out of every strategy's decisions, attribution and go-live evidence, so this rule never touches a strategy's record.
- A book that trades real money needs a fresh second factor in the web app, so MCP and API tokens can only preview there. The CLI asks you to type `PLACE LIVE ORDER`.
- A change cancels the working order and places a new one (`<id>.r1`, `<id>.r2`, ...) through every check again. Only a working manual order can change. Cancel works on any working order of your portfolio.
- A change first books the fills the broker reports, so the new order is for what is left and never more. When the broker takes a few seconds to confirm the cancel, the change waits up to 5 seconds. If the cancel is still not confirmed, nothing new is sent yet: send the same change again once the old order shows cancelled and it is placed then.
- Each order is recorded with `origin = manual`, no strategy, who placed it and why, and an `audit_log` row. An order is refused while a tick runs.
- The tick never trades a manual holding. Strategies decide and size without it, and the snapshot keeps it.

### Stop orders, size checks and one-time overrides

- **Stop and stop-limit (REQ-EXEC-MAN-13).** In a book at a broker the ticket also offers a stop and a stop-limit order. The trigger price (`trigger_price`, CLI `--stop`) sits above the latest close for a buy and below it for a sale. A stop-limit also takes a limit at or beyond its trigger. The order works for the day, or until cancelled (`time_in_force = "gtc"`, CLI `--tif gtc`, stops only). A simulated book fills at once or not at all, so it refuses a stop. The price band checks a stop-limit's limit against its trigger, and the caps value a stop at its trigger when that is higher.
- **Large in shares (REQ-EXEC-MAN-14).** An order above 500 shares, or 5 times your usual share count, asks for the amount typed back like any large order, and the question names the size in shares.
- **Share cap (REQ-EXEC-SAFE-11).** A real-money book clips an opening order to 1,000 shares (`live_share_caps`), or to a lower cap set for that instrument.
- **One-time override (REQ-PORT-PRE-11).** A trader can let one blocked manual order of their own portfolio through once (nobody can for another person, admins included): `POST /api/orders/manual/overrides` with the portfolio, ticker, side, largest quantity, the one rule to leave out and a reason. It needs a signed-in browser with a fresh second factor, so no token, MCP or CLI can grant one. The order is then placed with `override_id`. Only that rule sits out, for that order alone, and every other rule, halt and the kill switch still apply. Only pre-trade limits can be waived (the notional and share caps, the price band, the order count, position, weight, sector, risk per position and liquidity limits), never cash, halts or the account rules. An override expires after an hour by default and is used once. The grant and the use each write an `audit_log` row, and the `order_overrides` row is never deleted. The limit itself never changes. The console shows **Let it through once** on a refused order.

### Trade plan and discipline

The ticket takes an optional plan: a stop and a target. The stop sits below a buy and above a short sale, the target on the other side. The entry is your limit, else the latest close. The plan is kept on the order.

- **Size from risk.** `POST /api/orders/manual/plan` (the ticket's Work out size) takes the risk you accept, as a percent of the book or an amount, and returns the whole shares whose loss at the stop fits it. A buy is also cut to the cash on hand. It places nothing.
- **Protective stop.** In a book at a broker, a filled entry with a stop gets one good till cancelled stop order for the filled quantity, id `<entry>:stop`. It is placed right away when the entry fills at once, else at the next manual order of the book or the next `live_stops` run. A later manual exit of the same ticker joins its OCA group, so the broker never sells twice. The stop is yours: the strategy stop sync leaves it alone, and you cancel it like any working order. A simulated book keeps the plan on the order only. So does a book at a broker that cannot hold a stop (eToro, Alpaca): the ticket says so before and after you place the order, offers no stop order types, and `require_stop_live` refuses the entry.
- **Discipline rules.** `[production.risk.rules.manual_discipline]`, off by default, tighten only per portfolio. They refuse new manual entries, never exits:

```toml
[production.risk.rules.manual_discipline]
enabled = true
require_stop_live = true     # a real-money entry needs a stop
cooldown_minutes = 60        # no entry for an hour after a losing manual exit
max_entries_per_day = 5      # manual entries a day (UTC)
max_daily_loss = 500.0       # stop entries once today's manual exits lost this much
```

## Live trading

Phase 19 is built up to 19.18: the IBKR adapter (`execution/brokers/ibkr/`), the `ibkr` connection, the gateway deployment, the safeguards and account rules, tickets and approve mode, reconciliation, stages and gates, and protective stops. Only 19.12 (running the stages with real money) and 19.13 (margin accounts) remain. `[brokers] kind = "ibkr"` trades the default portfolio through the gateway that lists it, and a broker portfolio trades through its `ibkr` connection. Real money waits for each stage gate (see [Stages, gates and the preview](#stages-gates-and-the-preview)). Design: `docs/design/live-trading.md`.

### IB Gateway health

List the gateways under `[brokers.ibkr.gateways.<name>]` (`host`, `port`, `mode`, `portfolios`, or `claimable = true` for a spare one a person takes for their own login). Credentials never go there: the IBKR login lives in the gateway's Docker secret files (`deploy/ibkr/README.md`).

- `broker_health` probes each gateway every 5 minutes and stores the result in `broker_gateway_status`.
- After `alert_after_failures` failed checks in a row (2), the owners of its portfolios and the admins get one high-urgency push a day.
- A gateway down for `pause_after_sessions` trading sessions (2), or with a real fault (login refused, wrong account), pauses the auto subscriptions of its portfolios. Resume needs a fresh second factor.
- A short outage only skips the day. Yesterday's decisions are never sent late.
- The same job watches IBKR's Order Efficiency Ratio: the day's order messages (orders and cancels) divided by the orders that filled plus one. IBKR calls more than 20 excessive. From 15 on, on a day with at least 100 messages, the owners of the gateway's portfolios get one push a day, and one more when the ratio passes 20. Set it under `[brokers.ibkr.efficiency]`. The gateway card on Health shows today's ratio. A changed order counts as two messages, because Stonks cancels and sends a new one. The count is Stonks' own, kept in `broker_order_messages` with a hashed account id, and covers only orders Stonks sent.
- `ibkr_reauth_reminder` pushes on Sunday evening: approve the IBKR login on your phone.
- Admins see each gateway on the Health page: connected, logged in, on the right account, the last good check and the next weekly login. Traders see only their own portfolios there, with the broker connected or unavailable since when.
- The urgent alerts open the matching section of the console's runbook page, Help, When something stops (`/help/runbooks`). The server commands for the same cases are in `docs/runbooks/`.

### Tickets and the submit window

A live book can decide after the close and send before the next open (roadmap 19.8). It then writes one order ticket per order instead of sending it.

- Books with an `approve` subscription (Approve each trade) always use tickets. Their owner gets a high-urgency push and approves each ticket on the Approvals page with a fresh code. Rejecting needs a reason.
- `[production.live] submit_in_window = true` makes auto books use tickets too, already approved by `service:system`. Off by default: the orders go out right after the trading run and wait at the broker for the next open. Turn it on for the IBKR stages.
- A runaway run, or an open `runaway` halt, holds every order as a ticket for a person, even in auto.
- A short sale of a hard to borrow name waits for a person too, even in auto. Hard means the borrow source says so (IBKR's shortable level is low) or the yearly fee is at or above `[production.live] hard_to_borrow_fee_rate` (0.03). With `submit_in_window` off, the rest of the book is still sent at once.
- `live_submit` sends the approved tickets from the open minus `[production.live.submit] window_minutes` (20) until the open minus `deadline_minutes` (2). Unsent tickets then expire and the next tick decides afresh. The job is never caught up late.
- Each ticket uses its own exchange's open (`per_exchange`, on): a Xetra ticket goes out before the Xetra open and a New York ticket before the New York open, and neither is sent after its own deadline. A coin has its own window (below). A ticket whose exchange has no calendar and an option use `calendar` (XNYS).
- Before sending, and before each tick decides, every open order is reconciled. While one is `unknown` (a submit that got no answer), that portfolio sends and decides nothing. A kill switch or halt in force at submit time holds the tickets it covers.
- Before sending, the window runs the `submit` reconcile check and stores its report. It sends only when the check is `clean` or `warn` and no order is `unknown`. Drift opens the `broker_drift` halt as usual.
- Coins on their own clock (REQ-LEAD-COIN-2, -3): a coin ticket's window opens `after_close_minutes` after 00:00 UTC on every day and stays open `window_minutes` (`[production.live.submit.crypto]`, 5 and 120). A coin decided on a Friday night goes out on Saturday. In a portfolio of stocks and coins each ticket keeps the window of its own calendar, so neither waits for nor expires in the other's.
- Spot coins only (REQ-LEAD-COIN-23): the always-on rule `crypto_spot_only` drops every opening order for a crypto perpetual or coin future, on paper and with real money.
- The pre-open gap check: with `price_band` on, an opening ticket whose latest pre-open quote moved more than `max_gap_pct` (else `band_pct`) since the decision is held, and the owner gets a push. An opening ticket with no broker quote is measured against the freshest stored bar instead (eToro and Alpaca give no pre-open quotes), and the stage gate report warns about it. With no bar either, it is held. Closes always go out. A held ticket stays approved and is checked again, with a fresh quote, 12 and 5 minutes before the open (`live_submit_recheck`, `live_submit_last_check`). It goes out when it passes and expires at the deadline otherwise. The band ships on (REQ-PORT-PRE-4), so this check is on too. While another process holds the lake, the scheduled job cannot read it, and opening tickets at a broker with no quotes wait.
- By hand: `POST /api/tickets/submit` (admins) or `stonks schedule run-now live_submit`. Both need a reason. Either still sends only tickets inside their window.
- From the shell: `stonks tickets list|show|approve|reject`. The operator sees every ticket, `--user` acts as one person within their role. Approving asks you to type `APPROVE TICKETS` at a terminal and refuses a pipe or a script. API tokens and MCP still cannot approve.

```bash
uv run stonks tickets list --status awaiting_approval
uv run stonks tickets show tkt_0123abcd
uv run stonks tickets approve tkt_0123abcd tkt_4567ef01 --reason "checked"   # asks you to type APPROVE TICKETS
uv run stonks tickets reject tkt_0123abcd --reason "price moved"
```

### When a broker refuses

A refusal reads as one plain sentence, in English and Greek, on Orders, Approvals, Trades, Portfolios and Broker connections (REQ-LEAD-BRK-9).

- `orders.status_reason` holds the English sentence, for example "The account does not have enough money for this order." The console translates it. The sentences and the reasons are in `src/stonks/execution/refusals.py`.
- Interactive Brokers sends a code, and `REFUSAL_REASONS` in `src/stonks/execution/brokers/ibkr/errors.py` gives each refusal code its reason. eToro publishes no list of its codes and Alpaca sends text, so Stonks reads their words.
- Words Stonks does not know are quoted without codes or account numbers: 'The reason given was: "..."'. No words at all reads "The broker gave no reason."
- A refused login, a key that only reads and a broker that does not answer have their own sentences in `src/stonks/connections/words.py`.
- The broker's own text stays in the log, and for a connection in the audit log too. Search the log for the order's `client_id` or its ticker.

To add a sentence, add it to `SENTENCES` and give it Greek in `web/src/app/core/i18n/el.json`. `tests/unit/test_broker_refusals.py` fails on a reason or an IBKR code without one.

### Reconciliation and drift

The broker is the source of truth. `live_sod_check` and `live_eod_check` reconcile every portfolio listed on a gateway, and a submit window waits for the same check (`submit`). Each check books the fills first, then compares the broker with the ledger and stores a report.

- Only Stonks' own positions and orders count. Your own trades in the same account are listed as external and never drift.
- `clean` or `warn`: nothing stops. A warning (an order still working after the close, a missing commission) pushes an alert.
- `drift`: one share off, an order the broker lost, or a reference Stonks never wrote. It opens a `broker_drift` halt (new buys stop, closes still work), pauses the portfolio's auto subscriptions and pushes a high-urgency alert. Orders that already wait at the broker and open a position are cancelled, so none fills under the halt. Exits and protective stops stay.
- `outage`: the broker did not answer. The day is skipped, but orders that already wait at the broker may still fill. Outages on 2 sessions in a row (`[production.live] outage_pause_after_sessions`) pause auto.
- `fault`: a wrong account or a refused login. Auto pauses at once.
- The start-of-day check cancels day and auction orders whose session is over (`cancel_stale_orders`) and alerts the owner of each one. The exchange's own calendar decides, so weekends, holidays, half days and other time zones count. An order sent after the last close waits at the broker for the coming open and stays, unless it opens a position while any halt blocks new buys. An order sent again counts from its last send (`orders.sent_at`). An order the check could not cancel alerts too, and so does an old order in a market whose trading hours Stonks does not know: that one is left at the broker. A cancel counts as done only when the broker shows it. Until then the alert says that the order may still fill, so nobody sends it twice.
- The end-of-day check warns of every order still working after the session it was for, also one sent the evening before.
- The end-of-day check compares the change in cash and settled cash with what Stonks can explain, and the Flex statement (when set) with Stonks' fills. A cash difference warns (`[production.live.reconcile] cash_is_drift` makes it drift). A missing or extra execution is drift, a commission difference warns. See `docs/runbooks/reconcile-drift.md`.
- Each month that ended is checked against the statement too (REQ-LEAD-SEAL-7). A month says **Checked against the broker** only when every fill (quantity and price), fee, dividend and deposit or withdrawal of the portfolio matches the statement. Otherwise it says how many items differ, or that it waits for a statement that covers it. A dividend is booked on its ex-date and paid later, so a payment up to `dividend_lag_days` (45) after the ex-date matches it. The payment is what arrived, less the tax the broker withheld, so set `dividend_withholding_rate` to your rate or every taxed dividend differs. Your own trades and dividends on tickers Stonks never traded are left out. A dividend the broker paid on your own shares of a ticker Stonks trades too makes the month differ, because the statement does not split it. A deposit or withdrawal the portfolio never recorded may be your own money, so it does not differ, and `stonks reconcile months` says how many there are. A fill the statement lists with no price or no commission differs, since nothing was compared. The mark never halts anything. The Flex query must cover at least the last full month (for example the last 365 days). Settings: `[production.live.reconcile] monthly_check`, `monthly_lookback_months`, `price_tolerance`, `amount_tolerance`, `dividend_lag_days`, `flow_lag_days`. Read the marks with `uv run stonks reconcile months --portfolio <id> [--json]`. `uv run stonks record show <record>` lists them under a declared record.

Runbook for drift: read the report (`stonks reconcile list`, `stonks reconcile show <id>`, or Health in the console), find the cause (a missed fill, a manual sale of Stonks' shares, a split), fix it at the broker or let the next check book it, run `stonks reconcile run --portfolio <id>` until it is clean, then `stonks halts clear <id> --reason "..."` and resume auto with a fresh code.

### Allocation and account profile

Each live portfolio needs two owner settings before anything opens. Both need a fresh second factor (`live.manage`) and write an audit row:

```
PUT /api/portfolios/{id}/live/allocation        {"amount": 2500, "currency": "USD", "reason": "..."}
PUT /api/portfolios/{id}/live/account-profile   {"jurisdiction": "us", "account_type": "cash"}
```

- In the console: Portfolio, then Portfolios, then Real-money settings next to the broker portfolio. The page also lists which safeguards and account rules act on it (`GET /api/portfolios/{id}/live/rules`). Gateway health and the reconcile reports show on Health (`GET /api/brokers/gateways`, `GET /api/reconcile/reports`).
- The allocation is the most Stonks may hold in the book. There are no automatic steps. A bad week alerts but never changes it.
- The profile picks the account rules: `us`, `eu` or `uk`, `cash` (default) or `margin`, `retail` (default) or `professional`. Shorts need a margin account.
- The jurisdiction and base currency are stored once, in the tax settings and the portfolio (see [tax.md](tax.md)). Saving the profile updates them, and the tax settings page shows the same values.
- The account is shared with your own trading. Stonks only trades the positions it opened (`[production.live] allow_manual_trades = true`).
- The profile is locked while the portfolio trades real money (`live_small` or up). Move it down to `broker_paper` to change it.

### Margin accounts

Off by default. The first live account is a cash account, long only. Margin (longs and shorts at IBKR, roadmap 19.13) comes after the cash account runs well.

- **Turn it on.** Set `[production.risk.rules.account_rules] margin_accounts = true`, with `enabled = true` there and `[production.risk.rules.margin_call] enabled = true`. Set the gateway's `account_type = "margin"` under `[brokers.ibkr.gateways.<name>]`. A portfolio override can turn margin off, never on.
- **Choose it.** In Real-money settings, pick Margin, read the risks and tick "I understand these risks", then save with a fresh code. Stonks asks IBKR first and saves only when IBKR reports a margin account. The audit row records its answer. While margin accounts are off, a margin book opens nothing new.
- **Buying power.** Every new order (a buy or a short sale) goes through IBKR's what-if first. Its initial and maintenance margin after the order, with the run's other orders, must stay within `1 - margin_buffer` of equity (`margin_buffer = 0.10` by default). The order is cut to fit, or dropped. A what-if that fails or warns drops it.
- **Short sales** need IBKR's locate for today. A name IBKR cannot lend is dropped, a short is cut to the shares on offer, and a hard to borrow name waits for a person as a ticket, even in auto.
- **Day trading rule.** It follows what the broker applies to the account (`day_trading_rule` on the account profile, with the day the broker confirmed it). Under the old rule a margin account under 25,000 USD may make at most 3 day trades in 5 trading days (the stricter of our count and IBKR's). Under the intraday margin rule, in force since 2026-06-04, day trades are not counted. Not confirmed means the old rule, also for an account outside the US, whose broker may apply none. A refusal names the rule.
- **Margin monitoring.** The cushion is excess liquidity over equity, from IBKR. Below `warn_cushion` (15%) the owner gets an alert. Below `reduce_cushion` (10%) the alert is urgent and the next run of the book drops new positions and sells its own positions until the cushion is back at `restore_cushion` (20%), before IBKR liquidates. At 0 IBKR may already be selling. These sit under `[production.risk.rules.margin_call]`. The tick and the `live_margin` job (every 30 minutes, on the reconcile client id) each write a `margin_checks` row. Alerts go out once per level and day.
- **See it.** Real-money settings shows buying power, margin use, the cushion and its level, the new margin still allowed, and the day trade state (`GET /api/portfolios/{id}/live/margin`, MCP `get_live_margin`).

### Stages, gates and the preview

Every portfolio has a live stage (roadmap 19.9):

```mermaid
flowchart LR
  A["Simulated (sim_paper)"] --> R["Broker read-only (gateway_readonly)"] --> B["Broker paper (broker_paper)"] --> C["Real money, small (live_small)"]
  R --> P["Practice (exchange_practice)"] --> C --> D["Real money, full (live_scale)"]
```

A portfolio takes one of the two middle stages. An exchange with no paper account, such as Kraken, has Practice: Stonks fills the orders at the exchange's prices and sends nothing.

The console shows the words, the API and the CLI the ids in brackets. Only the two Real money stages move real money, and only there does the console use brass and the LIVE stamp.

- Moving up goes one stage at a time. It needs a gate report that passes, computed at that moment, a reason, the target stage typed again, and a fresh second factor (`live.manage`). Moving down goes to any lower stage with a reason and needs no code. Both write a `live_stage_changes` row and an audit row.
- The IBKR adapter only sends an opening order to a live gateway when the portfolio is at `live_small` or up. Closes and cancels still go out, so a book moved down can wind down.
- `live_gate_days` records, for every portfolio past `sim_paper`: orders sent, filled, rejected, refused by our own rules and stuck, fills with no commission, the TCA gap, the book's and its model book's return, and drift. A session is clean with no drift, no stuck order, every commission booked and under 2% rejected. A week that is not clean sends the owner an alert. It never changes the stage or the allocation. An order is stuck when it is still open after the session it was sent for. A protective stop that rests at the broker and an order sent after the close for the next open are not stuck. An order whose outcome is unknown always is.
- Thresholds sit under `[production.live.stages]`: 20 paper days for gate 1, 20 clean sessions in `broker_paper` for gate 2, 40 sessions with the last 30 clean and 30 filled orders for gate 3, whose TCA gap interval must include zero or sit below it.
- Every promotion also replays the book's strategies over the last `[production.live.replay] sessions` (5) sessions, point in time (`recent_replay`). It blocks when a strategy made no decision at all, failed on every call or did not load. It never looks at profit or loss. Switching a subscription to approve or auto, or turning a paused or disabled one back on, runs the same replay first. With no universe or no bars it shows as unavailable and does not block. The replay stops after `[production.live.replay] time_limit_seconds` (30). Past it the switch or promotion is refused with "replay took too long, try again" and nothing changes.
- Before `live_small` the report also shows what the amount set for the portfolio would cost: each broker-paper fill scaled to that amount, rounded down to whole shares and priced with `cost_schedule`. It warns, and never blocks, when the yearly cost passes `warn_yearly_cost_share` (1%) of the amount or more than `warn_zero_share_orders` (10%) of the orders would be less than one share.
- Checks with no data yet (drift before reconciliation lands, tracking error without model books) show as "no data yet" and do not block. The kill switch drill blocks when there is none, or when the latest one failed. Tracking error needs `[production] model_books = "all"`.
- The preview runs the live book's decision as a dry run through every rule and the broker's what-if. It never sends an order and needs trade rights only.
- Moving up also runs that preview once and keeps it with the gate report of the move, so the stage changes list shows what would have gone out at that moment. A preview that cannot run is kept as its reason and never blocks the move.

```
uv run stonks live stage show|report|path PORTFOLIO   # path: every gate left, in order, with its earliest date
uv run stonks live stage promote PORTFOLIO --to broker_paper --reason "..."   # asks you to type the stage
uv run stonks live stage demote PORTFOLIO --to sim_paper --reason "..."
uv run stonks live stage check-orders PORTFOLIO [--ticker BTC-EUR.CC]   # at Practice: the exchange reads one smallest buy per order type and places nothing
uv run stonks live preview PORTFOLIO
uv run stonks live record PORTFOLIO   # the real-money record next to its test, with every change by date
```

In the console: Real-money settings of the portfolio, the Stage card and Order preview. Moving up asks you to type the next stage's name ("Broker paper"). Over the API: `GET /api/portfolios/{id}/live/stage`, `GET .../live/gate-report`, `POST .../live/stage/promote`, `POST .../live/stage/demote`, `POST .../live/preview`. MCP reads the stage and the gate report only.

### Declared and sealed records

A record is a portfolio's result that its trader declared before the first session: the strategy versions, the rules, the comparison index and a start date after today. After each trading run the `record_seal` hook seals every new session of every record in two layers. The private layer keeps the day's value, cash flows, fills, fees, stage and versions with a secret salt. The public layer keeps the return in percent, the date, the stage, the counts, the private hash and the hash of the public entry before it, so the entries form one chain. Neither layer is ever changed or deleted. A late fill or a corrected value adds a correction entry with the old and new figures and the reason, beside the original. The public layer stays on this PC until its owner publishes it (see [Public records](public-records.md)).

```
uv run stonks record declare --portfolio ID --name "..." --benchmark SPY.US --start YYYY-MM-DD --version STRATEGY=VERSION [--rules JSON] [--stop-at-drop 0.2]
uv run stonks record list | show ID [--public] | seal ID [--through D]
uv run stonks record correct ID --session D --reason "..."
uv run stonks record verify ID [--json]   # exit code 1 names the first session that differs
uv run stonks record timestamps ID [--on|--off] [--json]   # outside timestamps: switch and status
uv run stonks record stamp   # send the due outside timestamps now
uv run stonks record progress ID [--json] | reports ID   # the way to a full year, the fixed reports
```

**Reports.** Declaring a record also seals when its reports come (after sessions 20, 60, 120 and 252), its quit rule and what its tests expect. The quit rule is `--stop-at-drop`, or the tightest limit its strategies' tests give. Each report compares the result with that expectation once, says keep, watch or stop, and is never changed. The trading run writes it, and the Going live page shows all four.

**A full year.** `progress` counts the real-money sessions towards 252, names every session that was not sealed, and gives the share the broker check matched (99% needed) and the months checked against a statement. Paper sessions do not count.

**After a restore.** A backup can be a day old, so a restore can lose sealed sessions. Each restore is noted once per record. The lost sessions count as missing, the next entry names them, and a lost session sealed again later carries "Rebuilt on" with the date for good.

**Each month against the broker.** `stonks reconcile months --portfolio ID` and the Going live page say for each ended month: Checked against the broker, how many items differ, or that it waits for a statement. A deposit or withdrawal the portfolio never recorded differs too. If the money is the portfolio's, record it with `stonks cash-flows record`. If it is not, say so on the page or with `stonks reconcile not-mine MONTH KEY --portfolio ID`. That answer is kept for good.

`verify` works out both layers of every entry again from the ledger and names the first session that was changed, removed, added or reordered. It cannot catch a chain the PC's owner rebuilt in full from an edited ledger. Outside timestamps close that gap.

**Outside timestamps** are off for every record until its owner turns them on with `stonks record timestamps ID --on`. Then the hourly `record_timestamps` job sends the SHA-256 hash of the record's newest public entry to a timestamp service Stonks does not control (`[records.timestamps]`, by default the public OpenTimestamps calendars) and keeps its receipt in `record_timestamps`. Only those 32 bytes leave the PC. The public entry holds a salted hash of the private one, so nothing about the money can be guessed from it. The job runs apart from the trading run, so a slow or failing service never delays a trade. A failed try is retried after `retry_minutes` (60) and shown by `stonks record timestamps ID`, which also says when the newest entry has had no stamp for `due_hours` (24). Every switch change and every try is kept for good.

### Going live in the console

The Going live page (`/going-live`, linked from Real-money settings and Broker connections) walks one portfolio through every step to real money, in order, and says for each whether it is done and who acts:

1. **Paper days**, **Recent sessions replay cleanly** and **Followed strategies approved**: what the portfolio shows on paper. With nothing to replay yet, the replay step is not done and says why. It still blocks no stage.
2. **Broker connected**: the portfolio is linked to a connection that can trade and, for Interactive Brokers, an IB Gateway under `[brokers.ibkr.gateways]` lists the portfolio and is connected (admin). A CSV portfolio such as DEGIRO stays read only.
3. **Your account checks**: what the person still has to accept or set up.
4. **Broker read-only stage**, **Broker paper stage**, **Broker paper sessions**, **Stop trading tested** and **Rehearsals**: one stage at a time. The last two are run by the admin.
5. **Allocation** and **Account profile**: set on the same page, with a fresh code.
6. **Safeguards** (admin): every safeguard on.
7. **Preview the next orders**: a dry run through the broker's what-if ran on this device.
8. **Real money stage (small)**: once its checks pass.
9. **Switch a follow to Approve each trade or Automatic**: in the follow control on Today or the strategy page.

The page counts these steps once, folds the finished ones and marks one next step. Before a broker is linked, the steps that need one say so.

The page only reads; each change happens on the linked page with its own ticket and code.

### Live safeguards

These risk rules act on books at a real broker and never drop a closing order. Three of them also act on paper books: `live_notional_caps`, `live_share_caps` and `price_band`, with the same settings, so a paper soak tests the controls that will guard real money (REQ-PORT-PRE-9). On a paper book the band works from the latest close, so its orders carry a limit 1% from it and an order can stay unfilled when the next open gaps further. Set `[production] paper_controls = false` to turn this off. Backtests never run them. The live caps are on by default (REQ-PORT-PRE-4): 5,000 per order, 25,000 a day and a 5% price band, in the portfolio currency, and at most 25 opening orders per run. A portfolio can only tighten them. While any of the four is unset or zero, the `live_caps_required` rule drops every opening order of a live book and names the setting: a live book opens nothing (REQ-EXEC-SAFE-13). A negative value never loads. The other rules are off by default:

| Rule | Setting under `[production.risk.rules.*]` | Effect |
|------|-------------------------------------------|--------|
| `capital_ramp` | `enabled` | Gross exposure capped at the owner's allocation and the account's net liquidation value. |
| `live_notional_caps` | `max_order_notional`, `max_day_notional`, `max_user_day_notional`, `max_global_day_notional` | Opening orders clipped per order and per day. |
| `live_share_caps` | `max_order_shares`, `per_instrument` | Opening orders clipped to a share count per order (REQ-EXEC-SAFE-11). The default of 1,000 shares can never be unset, and `per_instrument` only lowers it for named instruments. |
| `first_real_orders` | none, always on | At an exchange with no test account, opening orders are cut to the exchange's smallest size until 10 real orders have filled. |
| `price_band` | `band_pct`, `nbbo_band_pct`, `delayed_band_pct`, `max_gap_pct` | Every order gets a collared limit. An opening order is dropped when the price moved too far since the decision. |
| `max_orders_per_run` | `max_opening_orders`, `max_closing_orders` | Opening orders over the limit are dropped. Too many closes open a `runaway` halt. |
| `account_rules` | `enabled`, `settlement_days`, `pdt_*`, `wash_sale_window_days`, `short_disclosure_threshold` | The account rules below. |
| `stop_cooldown` | `cooldown_days`, `count_losses` | A strategy does not reopen a ticker for some days after a stop-out on it. |
| `stop_guard` | `max_stops`, `window_days`, `count_losses` | A strategy opens nothing after N stop-outs in the window. |
| `losing_lock` | `max_consecutive_losses`, `lock_days`, `max_loss_pct`, `loss_window_days` | A ticker whose last trades for the strategy all lost is locked. With `max_loss_pct` it is also a loss breaker: a ticker is locked once the strategy's realised loss on it over the window reaches that share of the entry notional. |

A stop-out is the fill of a protective stop (below). `count_losses` decides whether any losing exit counts too. Left unset, losses count only while the book has no protective stops, or its broker cannot hold one. `true` always counts them, `false` never does.

### Protective stops

Optional stop orders at the broker that keep a position protected while Stonks or the gateway is down (roadmap 19.10). Off by default:

```toml
[production.risk.rules.protective_stops]
enabled = true        # off by default
atr_multiple = 3.0    # distance from the entry price, in ATRs
atr_window = 14       # daily bars in the ATR
fallback_pct = 0.10   # distance as a share of the entry when there is no ATR
```

- Turn them on for everyone here, for one portfolio in its risk overrides, or for one strategy in its subscription. Overrides only tighten: they can turn stops on and bring them closer, never turn them off.
- After an entry fills, the position gets one good till cancelled stop: a sell below a long, a buy above a short. Its client id is the entry's plus `:stop`.
- When the position changes, the stop is cancelled and replaced for the new size. A smaller position keeps the stop price. A bigger one is priced from the new average cost.
- When the position closes, or stops are turned off, the stop is cancelled.
- A stock split changes the shares and the price of the stop together: 100 shares with a stop at 180 are 400 shares with a stop at 45 after a 4 for 1. The stop keeps covering the whole position, and a split alone never fires it.
- The stop and the exits of its position share one OCA group at the broker, so the position is never sold twice.
- Only Stonks' own positions get stops. Your own shares in a shared account never do.
- `live_stops` runs 30 minutes after the open and gives the entries the opening auction filled their stops. The evening tick syncs them too. A halt of new orders pauses both. The job reads the lake only for the ATR and for stock splits. While another process holds the lake it uses `fallback_pct`, and it knows only the splits the daily run already recorded. A position whose size at the broker those do not explain keeps the stop it has, whatever its size, and gets no new one until the lake can be read. The job lists it as unprotected when it has none.
- Simulated books (paper) keep their stops in the ledger. The next tick fills a stop when a later day's low (or high, for a short) reaches it, at the stop or at a gapped open. The bars are read in the shares of the stop and in pounds, not pence.
- A stop fills at the market after a gap. It limits how long a loss runs while nobody watches, not the size of an overnight gap.
- The kill switch in stop-all mode cancels the stops too. They come back once trading resumes.

**Where Stonks can place a stop** (REQ-EXEC-DOWN-10). Each broker adapter says it itself (`stop_support`), and every page and check reads that one answer:

| Broker | Stonks places stops | Why not |
|--------|---------------------|---------|
| Interactive Brokers | yes | |
| eToro | no | Stonks can only send market orders there. |
| Alpaca | no | The adapter takes market and limit orders only. |
| Accounts Stonks only reads | no | Stonks sends no orders to them. |

At a broker that cannot hold one, no stop is sent, turning stops on is refused with the reason, Going live offers only the written acceptance, and positions are listed with the broker as the reason. The owner can accept the risk there even when the limits turn stops on for everyone. eToro itself can keep a stop loss on an open position. Stonks does not read one you set in eToro's own app, so the position stays on the list, and a sale there shows up as drift.

**Before real money** (owner decision EXEC12). The gate to `live_small`, and again to `live_scale`, passes `protective_stops` only when stops are on for the whole portfolio and its broker can hold them, or when its owner accepted in writing that its positions have none while Stonks is off. The owner chooses on Going live, with a fresh second factor. Accepting means typing `I ACCEPT NO STOPS`. Both choices are audit rows, and turning stops on takes an acceptance back. A portfolio that already trades real money keeps its stage.

**Positions with no stop.** The Portfolios page lists every real-money position without a stop the broker confirmed, with its share of the portfolio and the reason. A stop that was sent and not answered does not count. `GET /api/portfolios/{id}/live/stops` answers the same list from the ledger and the latest snapshot.

**The alert.** `stop_watch` runs every 5 minutes. With stops on, a filled real-money entry that still has no confirmed stop 60 minutes after its fill sends its owner one high alert that names the ticker. It alerts once more if a later stop of the same entry ends at the broker and nothing replaces it within the hour. At a broker that cannot hold a stop the alert says why, and there is none once the owner accepted the risk. Set it under `[production.live.stop_alert]` (`enabled`, `after_minutes`).

**A stop that fills while Stonks is off.** The next start books the fill to the strategy that held the position before it decides anything. IBKR's session keeps fills for about one day. After that Stonks reads them from the Flex statement (`[brokers.ibkr.flex]`), which is a day behind. Without Flex, or before the statement arrives, the portfolio sends nothing until a person settles the stop: see [the drift runbook](runbooks/reconcile-drift.md#a-stop-with-no-known-outcome).

### Intraday risk

These risk rules act only on intraday books, on each event of the intraday engine (roadmap 21.3.2). Engine books use `[production.risk]`, tightened by the owner's, the portfolio's and each follow's limits as in the daily run, so the rules below apply to them once set. A daily book never sees them. They never drop or shrink a closing order. They are always on for an engine book: a limit that is not set uses the default in the table, and a value here takes its place but cannot turn the rule off.

| Rule | Setting under `[production.risk.rules.*]` | Effect |
|------|-------------------------------------------|--------|
| `intraday_loss_limit` | `max_loss` (2%), `hard_loss` (3%), `window_minutes` (390, the whole session), `flatten` (off) | A fall of `max_loss` from the highest mark of the window drops opening orders and opens an `intraday_loss` halt on new buys. A fall of `hard_loss` stops every new order. With `flatten` it also closes every position and the halt stays on buys, so the closes get out. |
| `intraday_drawdown` | `schedule` (half size from 1%) | Opening orders are sized by the drawdown from the day's high, like `drawdown_scaling`. |
| `intraday_order_rate` | `max_orders_per_minute` (30), `max_orders_per_day` (300) | Opening orders over the cap are dropped, lowest score first, and a `runaway` halt opens. Closes use the room first and always go out. |
| `intraday_stale_data` | `max_bar_age_seconds` (180) | No opening order when the latest bar of its ticker is older than the limit, or while the stream is stale or reconnecting. |

- Overrides only tighten. A longer loss window is tighter, because it sees a higher peak.
- The engine checks the halts on every event (`production.intraday_halts.event_verdict`), so a kill switch stops the next order, not the next day. A stop-all kill switch also cancels the book's working orders at the broker. The engine run summary counts halted orders, tripped halts and cancelled orders.
- Clearing an `intraday_loss` halt needs a reason, like every halt.

### Broker event journal

With `[brokers.ibkr.journal] enabled = true`, every call the IBKR adapter makes to a gateway is written to disk with its raw answer or error: order status, executions, errors and the rest (roadmap 23.15). One JSON line per event under `<dir>/<gateway>/<role>/<UTC day>.jsonl`. An answer equal to the one before is stored as `unchanged`. Account ids are replaced by a short hash that keeps the `DU` or `U` prefix. It holds no credentials.

```
uv run stonks live journal data/broker_journal/paper/tick [--kind error] [--json]
```

To replay an incident in a test, read the files with `ReplayIbClient.from_files(paths)` and drive an `IbkrBroker` over it with the same calls: it answers as the gateway did then, errors included.

### Order states

Live orders carry a fine state in `orders.state`: `pending`, `submitted`, `accepted`, `partially_filled`, `filled`, `pending_cancel`, `cancelled`, `expired`, `rejected` or `unknown`. The `status` column follows it. An order whose submit or cancel timed out is `unknown`, and nothing is sent for it again until reconciliation finds it at the broker by client id. A submit window stays shut while any order of the portfolio is `unknown`. A client id names one order for good: a ticket whose order is already `cancelled`, `rejected` or `expired` fails and is never sent again under that id, a resume included.

`uv run stonks live reconcile --portfolio <id>` syncs a portfolio's open orders and fills with its broker now, the way the tick and `live_submit` do before they act. It only reads the broker. It exits 1 while an order is still unknown.

### Paper soak, drills and live tests

Stage 1 is at least 20 trading days of the real schedule against the IBKR paper account (roadmap 19.11).

```bash
uv run stonks live soak-report --portfolio <id> [--days 20] [--end YYYY-MM-DD] [--model ID] [--json] [--strict]
uv run stonks halts drill [--price 100] [--timeout 10] [--json-out drill.json] [--portfolio ID] [--no-record]
uv run stonks live rehearsal record <portfolio> --kind reauth|gateway_restart|forced_disconnect|broker_outage|downtime [--note "..."]
uv run stonks live rehearsal list <portfolio>
uv run stonks live downtime <portfolio>
uv run stonks halts drill --routes 3 [--silent-route]   # several routes, each timed
uv run stonks live route-report [--quarter 2026-Q4] [--json]
```

- `live soak-report` reads the state DB only. Per portfolio it shows orders by outcome and the top rejection reasons, slippage against the decision price, fills against the model book (the portfolio's paper twin, or `--model`), gateway outage days and recoveries, `broker_drift` halts, and `reconcile_reports` rows when that table exists. It lists findings (too few days, unknown orders, over 5% rejects, mean slippage over 50 bps, fills that differ from the model book, an outage not recovered, drift). A soak with no finding is clean. `--strict` exits 1 when it is not.
- `halts drill` is the kill switch dry run. It uses a scratch state DB and the simulated broker, never production data and never a real order. It places a far limit, engages the global kill switch through the halt service, and checks that the gates stop new orders and the working order is cancelled within the timeout. It exits 1 when a step fails. Each run is then recorded in `kill_switch_drills` in the real state DB, for every portfolio or for `--portfolio`. The `live_small` and `live_scale` stage gates need the latest drill to have passed within `drill_max_age_days` (30) under `[production.live.stages]`. A failed drill after a pass blocks the gates again. `--portfolio` must name a portfolio that exists. See [runbooks/kill-switch-drill.md](runbooks/kill-switch-drill.md) for the paper drill. `--routes N` (3 or more) runs it over N simulated routes at once and records each route's cancel time, and `--silent-route` adds one that never answers to prove the 30 second limit (REQ-LEAD-BRK-8). It only times cancels, so a passed run does not open a live stage gate. A failed one closes it.
- Each drill also records how long the cancels took to go out after the request to stop. `halts drill` prints the 95th percentile over the newest 20 drills against 1 s and warns when it is slower. It never fails on it (REQ-EXEC-BRK-17). The live contract test `test_live_cancel_send_time_through_the_gateway` measures the same through the IBKR gateway.
- `live rehearsal record` comes after a rehearsal you ran at the broker's paper account: the weekly re-authentication, a gateway restart in a session, a forced disconnect, the broker outage drill, or the time-off drill (the PC off for a full session with open positions). Stonks then checks the outcome itself: the gateway logged in on the right account, the reconcile finds no order unknown or lost and no drift halt, and for `downtime` every position kept a stop the broker confirms. Passed or not, the run is recorded in `live_rehearsals`, and it exits 1 when it did not pass. The `live_small` gate needs each of the first four within `rehearsal_max_age_days` (90). The `live_small` and `live_scale` gates need a time-off drill on any of the owner's portfolios within `downtime_drill_max_age_days` (365) (REQ-EXEC-STAGE-7, REQ-EXEC-DOWN-8).
- `live downtime` lists the times Stonks was off for a whole trading session while the portfolio traded real money. The first run after such a restart holds new buys of a `live_small` or `live_scale` portfolio (sales go out) and tells its owner what changed meanwhile. The owner confirms on the Portfolios page (REQ-EXEC-DOWN-6). Time off is read from the scheduler's start and heartbeat record, so a PC that slept without a restart is not seen here.
- `live route-report` is the quarterly report per live route (REQ-LEAD-BRK-13): orders sent, orders the same decision sent twice (target 0), unexplained reconcile differences (target 0) and the share of positions held today with a confirmed resting stop or a written acceptance (target 100%). It names routes and counts only, never a person, portfolio, account or ticker.
- Live contract tests: `tests/integration/live/test_ibkr_live.py` with `STONKS_RUN_LIVE_TESTS=1`, `STONKS_IBKR_HOST`, `STONKS_IBKR_PORT` and a `DU` `STONKS_IBKR_ACCOUNT`. They check login and account, contracts, what-if, a far limit placed and cancelled, executions, a reconnect and quotes. They stop at once if the gateway manages any account that is not paper. No credential is read: the gateway holds the login.

### Account rules

| Applies to | Rules |
|------------|-------|
| Every account | `restricted` (your list and names the broker refused), `short_permission`, `account_known` (no account state, nothing opens), `fx_funding` (spend only what a currency holds) |
| Cash accounts | `settled_cash`: settled cash only. Sale proceeds wait for settlement (US T+1, EU and UK T+2), so nothing is bought with unsettled money. |
| Margin accounts | `margin_allowed` (margin accounts on, and the broker reports a margin account), `buying_power` (buys fit the available funds), `margin_what_if` (the broker's what-if margin of each new order leaves `margin_buffer` of equity unused) |
| US | `pdt` (margin under 25,000 USD), `wash_sale` (warn or block), `reg_sho` (locate and the price test) |
| EU and UK | `priips_kid` (retail clients cannot buy funds without a local document, most US ETFs), `short_disclosure` (stay under 0.1% of issued shares) |

Cash, prices and unsettled sales are compared in the portfolio's currency, and cash held in another currency with prices in that currency. London shares are paid in pounds, never pence. When a price, an unsettled sale or the account's own currency has no exchange rate, or one more than a trading day old, the buy is dropped and the reason names the pair. Closes still go.

A rule that would drop a close marks it as needing approval instead. The tag is `account_rules.<rule>` in the tick's adjustments.

## Risk policy

Risk rules run between construction and the broker, configured under `[production.risk]`:

| Setting | Effect |
|---------|--------|
| `enabled` | `false` passes orders through untouched. |
| `max_open_positions` | Buys that would open a position beyond the count are dropped. |
| `max_weight_per_ticker` | Buys are clipped to this fraction of portfolio value. |
| `max_weight_per_asset_class` | For example `crypto = 0.2`. With any class cap set, buys of unknown-class tickers are dropped. |
| `cash_buffer_fraction` | Buys are clipped so this fraction stays in cash, net of costs. |
| `min_order_notional` | Smaller buys are dropped. |

Weights use portfolio value before the tick's orders. Sells are never blocked, only clipped to the held quantity, and go before buys. Every clip or drop is stored with the rule, the limit and the value the rule saw, and the tick detail shows them (REQ-EXEC-SAFE-15). Each book run also keeps the limits it applied in its summary (`risk_limits`), so a past decision shows the limits in force then.

The risk layer fails closed. A rule that raises drops every opening order of its book, and each drop names the rule and the error. The book's closing orders still go through the other rules (REQ-PORT-RULE-18). A constructor that raises, or gives weights that are not finite, or negative weights in a long-only book, fails only its own book. That book keeps its holdings, places nothing and its error names the constructor (REQ-PORT-CON-17).

A limit outside its range never loads: a negative cap, a weight cap above 1 or a drawdown level at or below zero is refused at config load and in the console, with a sentence that names the key and the range (REQ-PORT-RULE-22). Portfolio and subscription overrides can only tighten the policy. The rules are a registry (`production/rules/`). The newer ones (`risk_per_position`, `portfolio_vol`, `drawdown_scaling`, `liquidity`, `sector_cap`, `max_holding`, `circuit_breaker`, `operational_halt`, `style_exposure`, `tradable_scope`, and the [intraday rules](#intraday-risk)) are set under `[production.risk.rules.<name>]` and stay off until a limit is set there (see `config/default.toml`). The sector cap's `look_through = true` also counts the sectors inside held funds (see [look-through](look-through.md)).

`tradable_scope` names the asset classes and markets a portfolio may open positions in (REQ-EXEC-MAN-16). The owner sets it per portfolio on the Portfolios page (What it may trade), or with `PUT /api/portfolios/{id}/trading-scope`. A market is the code after the dot of a ticker, such as `US`. It holds for strategies, manual orders and rebalance plans. A manual order outside it is refused before its price is read. Closing a position always passes. A ticker whose asset class is not known yet is refused when asset classes are limited.

### Safe defaults

The shipped `config/default.toml` turns on these protections for a new install. The pydantic defaults stay permissive, so backtests and the library behave as before.

| Setting | Shipped value | What it does |
|---------|---------------|--------------|
| `[production.risk] max_weight_per_ticker` | `0.25` | One ticker holds at most 25% of a portfolio. A single-winner strategy leaves the rest in cash. |
| `[production.risk.rules.circuit_breaker]` | `max_month_loss = 0.06`, `max_week_loss = 0.04`, `max_drawdown_halt = 0.20`, `max_day_loss = 0.03` | Halts new buys after a 6% month loss, a 4% loss over five runs, or a 20% drop from the peak (held until cleared). The daily loss limit (`day_loss` halt) stops new buys for the rest of the day after a 3% loss since the last run, and lifts by itself the next day. Sells always pass. |
| `[production.risk.rules.live_notional_caps]`, `[production.risk.rules.price_band]`, `[production.risk.rules.max_orders_per_run]` | `max_order_notional = 5000`, `max_day_notional = 25000`, `band_pct = 0.05`, `max_opening_orders = 25` | The live caps. Real-money books only. |
| `[production.fat_finger]` | `equity_share = 0.10`, `median_multiple = 5.0`, `max_shares = 500` | A manual order above 10% of the portfolio, or 5 times your median manual order, or above 500 shares, or 5 times your usual share count, needs its amount typed back (`confirm_amount`). The reason names the size in shares (REQ-EXEC-MAN-14). Otherwise the API answers 409 `large_order_unconfirmed`. |
| `[production.risk.rules.live_share_caps]` | `max_order_shares = 1000` | The share-count cap per opening order of a real-money book (REQ-EXEC-SAFE-11). |
| `[production.risk.rules.drawdown_scaling]` | `schedule = [[0.10, 0.5], [0.20, 0.0]]` | Half-size new buys from 10% down, none from 20% down. |

Stonks finds `config/default.toml` under the working folder first, then in the project that holds the code, so running from another folder keeps these limits. Without any config file, `stonks serve`, `stonks tick` and the scheduler refuse to start, and other commands log a warning, because the code defaults drop every limit above.

The circuit breaker and the drawdown scaler read the book's value with deposits and withdrawals taken out, in the same way as the time-weighted return (see [returns and cash flows](#returns-and-cash-flows)). A deposit after a 10% loss still shows a 10% drawdown, and a withdrawal is not a loss. A flow in another currency is converted on its own day. If no rate converts it, only that day counts as flat, and every other flow is still taken out. The value history on the P&L pages stays as it was.

An existing install that keeps its own config file keeps its own values. To loosen a protection, change it in the file or in the console (below); a portfolio or follow can only tighten it.

### System settings in the console

Admins change the common operational settings in Settings, System, without editing TOML or restarting. The API is `GET /api/settings/system`, `PUT /api/settings/system/{key}` and `POST /api/settings/system/{key}/reset`; the shell has `stonks settings list|set|reset`.

- **What:** risk limits (the per-ticker cap, open positions, cash buffer, smallest order, the circuit breaker, the drawdown scaler, sector cap, longest hold, stale data halt), the trading universe, test books, starting cash, the oldest usable price, the alert level and backends, sign-up and quotas (Accounts), the free disk floor (Data plan and disk), Python strategies on (Studio, the one API setting here, see docs/security.md#code-strategies), and per scheduler job its on switch and time.
- **Never:** secrets, store paths, the other API settings, sign-in and broker settings. They stay in the environment and TOML.
- **How it is stored:** each change is one row in `settings_overrides` (state DB) laid over the TOML values, plus an `audit_log` row with the old value, the new value and the reason. Reset drops the row, so the TOML value applies again.
- **Checks:** a value is validated like the config file (422 when it would not load). A stored value a newer release no longer accepts is skipped and shown with a `problem`.
- **When it applies:** `next_run` settings (risk, universe, test books, alerts) apply from the next trading run or job, without a restart: the server re-reads the overrides at most every two seconds. `restart` settings (the schedule) apply when the scheduler restarts.
- **Who:** reading needs `settings.read`, changing needs `settings.manage` with a fresh second factor (admins).

## Halts and the kill switch

A halt stops new orders before they reach the broker. Every halt is a row in `risk_halts`, and the tick checks global, user and portfolio halts for each book.

```mermaid
flowchart LR
  B[circuit breaker] --> H[(risk_halts)]
  O[health: stale data or stuck run] --> H
  K[kill switch] --> H
  H --> G[tick gate]
  G -->|buys| S[sells and exits only]
  G -->|all| N[no orders]
```

| Halt | Trips when | Ends |
|------|------------|------|
| `month_loss` | Value is 6% below the month's first snapshot. | At the start of next month, or when cleared. |
| `week_loss` | Value fell 4% over 5 snapshots. | At the start of next month, or when cleared. |
| `drawdown` | Value is 20% below its peak. | Only when a person clears it. |
| `operational` | The scheduled health job or `stonks health` finds stale data or a stuck run, or a backup was restored. | When one of them passes again. |
| `kill` | A person turns on the kill switch. | Resume with the typed confirmation. |
| `runaway` | A live run tries to close more positions than `max_orders_per_run.max_closing_orders`, or an intraday book goes over `intraday_order_rate`. | Only when a person clears it. |
| `broker_drift` | Reconciliation finds a difference it cannot explain (see [Reconciliation and drift](#reconciliation-and-drift)). New buys stop, closes still work. | Only when a person clears it. |
| `intraday_loss` | An intraday book loses more than `intraday_loss_limit.max_loss` within its window (buys), or `hard_loss` (all, unless it flattens). | Only when a person clears it. |

- The breaker limits live in `[production.risk.rules.circuit_breaker]` (`max_month_loss`, `max_week_loss`, `max_drawdown_halt`, `cooldown`). They are off until set. The same rule runs in backtests.
- Breaker halts block buys. Sells and exits still go through.
- The gate also runs on a tick that trades nothing, so a breaker trip is recorded and notified the day it happens.
- The kill switch has three scopes: `global` (admins), `user` (all your portfolios) and `portfolio` (one of yours). It stops every order, or only buys with `buys_only` (sells and exits still go through, and no position is closed). `flatten` is the old, deprecated name of `buys_only` and still works.
- A `user` kill switch covers every portfolio you own, `pf_default` included when you are its owner.
- Engaging stop-all while a buys-only kill switch is on escalates it to stop everything. The old row closes with "escalated to all" and a new one opens. Engaging buys-only never weakens a stop-all.
- Engaging also cancels the orders your portfolios still have working at a broker (only orders that open a position with `buys_only`), and books the result. That covers the default portfolio at the broker of `[brokers]` and every portfolio linked to a broker account. A failed cancel is logged and audited but never undoes the halt. Engage again to retry.
- Engaging writes the state store only. It never opens the lake, the lab, a data vendor or the model server, so it works in under 2 seconds while an ingest or a tick holds the lake and while those are down.
- While the broker gateway is down the halt is still recorded at once and blocks every later order. The orders whose cancel could not be sent show on the halt as `cancels_pending`, and so do the orders of a connection that cannot be opened and an order the broker does not list yet. Stonks asks a gateway that is down once, not once per order, and does not wait for it to come back, so it does not hold up the cancels of the next portfolio. The `halt_cancels` job tries them every 2 minutes and sends them once the gateway answers. A resume ends the queue.
- The first cancel reaches the broker within 5 seconds of the press (REQ-PORT-HALT-9, owner decision PORT7). The `kill_switch.cancel_orders` audit row keeps the measured time (`first_cancel_seconds`), and the log warns when it took longer. The drill fails when it does.
- Each order's result shows on the halt as `cancels`, as it comes: `waiting`, `sent` (the broker took it and has not confirmed it), `confirmed`, `filled` (it filled first) or `failed` with the next step: `again` (the job tries it again) or `by_hand` (this broker cannot cancel for Stonks, so cancel it there). The red bar counts them and the Stop and resume page lists them. A run that died halfway counts as failed after 5 minutes and is tried again.
- You see the orders of your own portfolios. An admin and the deputy get only the number of other people's orders that are not cancelled (`cancels_failed_elsewhere`), because those orders are private. `stonks halts kill` and the Telegram `/kill` reply also say how many orders are not cancelled.
- Orders Stonks sends in parts (TWAP and VWAP at a broker without them) stop at once: the parts not sent yet are skipped, a part still working is cancelled, and the parent order ends `cancelled` with the reason "stopped by halt" and what it filled.
- A manual order a halt refuses answers 409 `order_refused` with `halt`: the halt's `id`, `kind`, `scope` and target. That is the halt to resume or clear.
- Every log line of a halt action carries its `run_id`, and every log line inside a trading run carries its `tick_id`, from the gates, halts and risk rules too.
- Resume the kill switch with `POST /api/halts/{id}/resume` and a reason. Clear other halts with `POST /api/halts/{id}/clear` and a reason.
- Real money (`real_money` on the halt: it covers a portfolio at stage `live_small` or `live_scale`, or `pf_default` with a live broker) keeps the full ritual. A resume needs the text `RESUME TRADING` and a fresh second factor in a web session. A clear needs a fresh second factor (`risk.reset_live`). A halt over paper only needs the reason, from the web app, the CLI or a token.
- Before the phrase, the console, `stonks halts resume` and `GET /api/halts/{id}/resume-checks` show the resume checks for each covered portfolio at a real broker: the gateway answers, the last reconcile was clean, the account reads, and net liquidation is at least `[production.live.resume] min_equity_multiple` (1.5) times the largest position. A failed check refuses the resume unless you override it (`override_checks`, `--override-checks`). The audit row keeps the checks and the override. An unknown answer is shown and never blocks. You see the checks of your own portfolios. An admin who resumes everyone gets one line for the others (`other_portfolios`): how many failed. An account Stonks only reads has nothing to check.
- Every action writes an `audit_log` row. Every clear also writes a `risk_reset` row in `status_changes`.
- A trip sends a `risk` notification to the portfolio owner, or to the admins for a global halt. It names the scope, the kind and the reason and links to Stop and resume. No message outside the app shows an amount of money.
- A resume or a clear tells the same people once, with who did it, the reason and the PAPER or LIVE stamp (`production/halt_notices.py`). It never says trading resumed while another halt still holds the same orders.
- When the operational halt closes by itself, each owner of a portfolio it covered is told once that buying resumed and why it had stopped. The admins hear it too.
- A halt turned on elsewhere shows on every open console within 10 seconds: at once over the event stream, and by a poll every 8 seconds while the stream is down. The stream sends a beat every 3 seconds. After 7 seconds of silence the console treats it as lost, polls and reconnects.
- A halt on a broker portfolio also stops its paper account.
- MCP can list halts and turn the kill switch on (with `confirm=true`). It cannot resume.
- `risk_halts` is append-only: a trigger refuses every delete, and every update except the one clear (who, when, why).
- In the console the kill switch is called Stop trading. The session strip, the command palette and the Halts page open the same sheet: it starts on the portfolio on screen, shows the ticket and needs a reason. The strip shows it once a person has something that trades (a broker portfolio, or a follow on Paper, Approve each trade or Automatic), and always to admins. While trading is stopped the strip turns red and offers Resume and Review halts. Resuming real money needs the typed words and a fresh code, and clearing a halt over real money a fresh code. A paper resume or clear needs only the reason.

### Stop one strategy

A trader can stop one strategy in their own portfolios, without stopping anything else. Stopping it for everyone stays the admin's Retire.

- `POST /api/halts/strategy-stops` with `strategy_id`, a `reason` and an optional `portfolio_id`. Without one it stops the strategy in every portfolio of yours that follows it (an enabled follow that places orders). It needs `killswitch.user`.
- The trading run and the intraday engine drop the strategy's opening orders in that portfolio (a halt on a broker portfolio also stops its paper account). Its exits and the positions it holds go on. Dropped orders show in the decisions with the gate `strategy_stop`.
- `POST /api/halts/strategy-stops/{id}/resume` with a reason. On real money it needs a fresh second factor (`risk.reset_live`).
- `strategy_stops` is append-only like `risk_halts`, and every stop and resume writes an `audit_log` row.
- In the console: Stopped strategies on the Halts page.

### Where the keys are kept

A restore after a lost machine needs the backup keys (`STONKS_BACKUP_KEYS`), the app's secret keys (`STONKS_SECRET_KEYS`) and the bucket access. Someone else must be able to find them when the owner cannot help (REQ-OPS-ABS-4).

- On Schedule and backups an admin writes where each one is kept and who else can reach it, in words. `GET /api/key-locations` reads it and `POST /api/key-locations/confirm` saves it (both admin, audited as `key_locations.confirm` without the words).
- Write a place, never a key. Text that looks like a key, or that holds one of this install's own keys, is refused and not repeated. A short password in plain words cannot be told from a place, so do not write one.
- For something this install does not use, write "not used".
- The `key_locations` check warns until all three are recorded, and asks for a new confirmation every 365 days (`[production.health] key_location_confirm_days`).
- The record is in the app, so it is gone while the app is down. Keep a paper copy with the printed [owner-away page](runbooks/owner-away.md).

### The deputy's practice

Once a year the deputy stops one paper portfolio with the printed [owner-away page](runbooks/owner-away.md) alone (REQ-OPS-ABS-6).

1. An admin picks one of their own paper portfolios under Practice stop on Schedule and backups. A portfolio that trades real money is refused.
2. The deputy signs in and sees the practice under the real stop button. They start the clock, stop the paper portfolio and write what was unclear. They never see which portfolio it is.
3. The admin reads the day, the time and the words on the same page, and resumes the portfolio on the Halts page. The deputy cannot.

`GET /api/deputy-practice/history` holds every practice (state table `deputy_practices`). The `deputy_practice` health check warns while a portfolio trades real money and no practice was finished for 365 days.

### A trader away from real money

A person who has not signed in for 14 days while a portfolio they own trades real money (`live_small` or `live_scale`) gets a high alert, and one more each week they stay away (REQ-OPS-ABS-5, Owner OPS13 and S10).

- Every trusted health run sends it: the scheduled health job, `stonks health` and the admin route. The read-only report does not.
- Only that person hears of it. Admins get no copy and the health report says nothing about who is away.
- Nobody's absence stops or limits trading, an admin's included. The alert opens no halt and holds no order.
- A sign-in or use of a fully signed-in console session counts as being there. An API token does not. A person who never signed in counts from the day the account was made. A disabled or deleted account is left out.
- The days are `[production.health] trader_away_days` (14).

### Controls review

Once a quarter the admins review the risk controls. Nothing blocks while it waits.

- The Halts page shows the checklist to admins: every risk limit with its value and its last change, the halts that tripped this quarter, and the newest kill switch drill. A drill counts when one passed within 92 days of the quarter's end. Run it with `uv run stonks halts drill`.
- The same checklist covers business continuity (REQ-OPS-XC-11): the newest restore test from `drills.jsonl` (it counts when one passed within 92 days of the quarter's end, and the `restore_drill` job runs one a month), and for each portfolio that trades real money its soak summary over the quarter, as `stonks live soak-report` gives it (orders, rejects and what it found).
- The Q4 sign-off is the yearly record of the review of live controls, business continuity and the restore test. Read the year's [incident notes](incidents/README.md) before you sign it.
- Sign off with the button, or `POST /api/controls-review/sign-off` (`operations.run`, audited as `controls_review.sign_off`). The sign-off keeps the checklist as it read then, in `controls_reviews` (append-only).
- The `controls_review` job sends one `system` warning to every admin per quarter while the quarter is not signed off. `GET /api/controls-review?quarter=2026-Q4` reads any quarter.

### Before you go away

`uv run stonks ops away --from 2027-02-01 --to 2027-02-14` lists what will need you in those dates, each with its day (REQ-OPS-ABS-7):

- Every Sunday while an IB Gateway is set, the weekly IBKR login that needs your phone.
- Orders waiting for approval, by their deadline.
- A paid data plan that ends, from the day set in Settings under Data plan and disk (`[ensure.plan_ends] eodhd = 2027-03-01` in the config file).
- A strategy review, the quarter's controls review and the yearly confirmation of where the keys are kept, when they fall due.

Something already overdue is listed on the first day. Add `--json` for a list a script can read. It only reads, so it runs while the app runs. Then print the [owner-away page](runbooks/owner-away.md) for the person who stands in.

### Lab governance

The owner's lab decisions of 2026-12-06 (LAB1 to LAB8, STRAT5). The numbers are settings.

| Rule | What happens | Setting |
|---|---|---|
| Hypothesis | A run that registers a strategy and every sweep need a hypothesis of at least 20 characters and a premortem, or the request is refused with a 422. | none (P1) |
| Request limits | At most 1,000 tickers and 30 years of daily bars (2 years intraday) per run or backtest, 5,000 tickers for a rank test or a ranking strategy on daily bars (`max_ranking_tickers`), and 50 strategies and 500 tickers per sweep. Refused in words before any job starts. | `[lab.limits]` |
| Fairness cap | Each person runs at most 2 lab jobs at once; a third waits, still queued. With 12 waiting or running, the next is refused (429 `lab_queue_full`). Admins are exempt. | `[lab.fairness]` |
| Lockbox | The last 12 months before today are kept back from lab runs and sweeps (P7). A window that reaches into them is refused. An admin opens it with `open_lockbox_reason` (`--open-lockbox` in the CLI); `lab_lockbox_openings` keeps the class, who, why and the job. `GET /api/lab/lockbox` lists the openings. Assistant research sessions are lab runs too and never open it. Backtests of other strategies are not lab runs. | `[lab.lockbox] months` |
| Practice end | Every test of a rule strategy (backtest, lab run, sweep, signal study, tear sheet, on every surface) stops at its practice end, the day before the lockbox when the strategy was made. A longer window is cut, and the result says so. Only its maker moves the day, forward and never past the day before today's lockbox. `stonks lab verify` and the trading run are not cut. State tables `flow_lineages`, `flow_looks` and `flow_practice_moves` | `[lab.lockbox] months`, 0 turns both off |
| Checks | Each new result of a rule strategy is one look, counted for its maker over copies, new names and deleted drafts. The deflated Sharpe of a strategy with one setting uses that count. A remote lab worker never takes a rule strategy, because the count is on the server | none |
| Stalled run | No hard wall-time limit. A lab job whose progress has not moved for 30 minutes alerts its owner and the admins once (`lab_stalls`). Nothing stops it. | `[production.health] stalled_lab_job_minutes` |
| Trials | A signal IC run is a trial of its strategy class, and a factor tear sheet a trial in the factor bench's family (P2). | none |
| Periodic review | An approved strategy is due for review some days after its approval or last review: 90 when a portfolio follows it with real money (approve or auto), 180 when it is followed on paper or for alerts only, 365 when nobody follows it. "Review due" shows on its page and in the To review queue, and the admins get one alert per due date (`strategy_reviews`). Mark it reviewed on its Review tab (`POST /api/strategies/{id}/review`, its author or an admin). Trading goes on. | `[registry] review_every_days`, `review_every_days_paper`, `review_every_days_research` |

### Risk limits switch

`production.risk.enabled` turns the whole risk layer on or off. The console and the API can only turn it on. Turning it off is refused there (403); set it in the TOML file or with `uv run stonks settings set production.risk.enabled false --reason "..."` in the shell.

Loosening a circuit breaker from the console or the API (a higher `max_month_loss`, `max_week_loss` or `max_drawdown_halt`, a limit turned off, or a shorter `cooldown`) needs the typed words `LOOSEN THE BREAKER` in the `confirmation` field, and sends a high `risk` alert to every admin. Tightening needs neither.

### Who approves, who steps back

| Change | Who | Why |
|---|---|---|
| Put on trial (a draft, a lab result, the starter set) | any trader | Paper only. It changes nothing for others. |
| Approve, after the go-live check or with an override and a written reason | any trader, with a fresh second factor | It starts nobody else's trading. The default portfolio follows only when its own owner approves. |
| Back on trial, Retire, Mark reviewed, swap or reject a model version | the strategy's author or an admin | It can pause or change the follows of other people. |

The author is the person who put the strategy on trial. The starter set and anything registered in the shell has none, so admins govern those. Approving a stopped strategy that somebody else still follows is refused (409): it would start their trading again, so its author or an admin puts it back on trial first. You can always stop your own follow.

### Closer watch on a new strategy

For the first 10 trading days after an approval, the admin who approved the strategy also hears about:

- each of its orders that fills on a real-money portfolio (the Fills category). Paper fills tell nobody.
- each risk rule that changed or dropped one of its orders, on paper and real-money portfolios (the Risk category), once per rule and set of orders a day.

A notice names the strategy, the rule and how many orders. It never names a portfolio, a person, a ticker or an amount. When a trader approved it, or the approval came from the shell, every admin gets the notices. Set it under `[production.new_strategy_watch]` (`enabled`, `sessions`, `calendar`).

### Quit rule

After each tick the quit rule checks every active strategy. It sums the strategy's share of each portfolio's P&L since promotion. When the drawdown of that P&L passes 1.5 times the backtest drawdown, or the Monte Carlo 95th percentile when it is lower, the admins get an `error` notification. `auto_demote` decides whether the strategy also moves to `shadow` with a logged reason. Left unset (the default), it demotes only a strategy someone follows in Automatic at a real-money portfolio (at a real-money stage, or the default portfolio when the system broker is a live account). Broker paper does not count. `true` always demotes, `false` never does. The strategy page shows the stop point and this setting side by side.

### Stopping a strategy

Retiring a strategy, or moving it back to On trial (by hand or by the quit rule), asks each portfolio owner whose book holds the strategy's positions what to do with them (REQ-STRAT-XA-2). The question shows on Today and arrives as a notification. Until the owner answers, the tick holds the positions and the strategy trades them no more. "Sell at the next run" exits them at the next tick. "Keep them" leaves them in the portfolio for the owner to sell by hand. A reminder goes out after 3 days. Each question and answer is in the audit log. The API is `GET /api/retirement-choices` and `POST /api/retirement-choices/{id}/answer`. The answer works at a broker too: the status change pauses the follow there, and "Sell at the next run" still sends closing orders for it, never an opening one. In approve mode the sale waits for your approval like any other order. The follow stays as it is until you restart it. Approving the strategy again withdraws an open question.

### Live risk

After each real tick the `risk_monitor` hook writes one `risk_snapshots` row per portfolio, and one per strategy sleeve of it (the positions attribution gives the strategy).

- **VaR and ES.** One-day 95% and 99%, from an EWMA covariance (0.94) of the last 250 daily returns. They are fractions of the book's value, and a loss is positive. A portfolio's value includes cash.
- **Violations.** Each day, yesterday's holdings times today's returns is compared with yesterday's VaR. Trades and deposits do not count. The row keeps the rolling violation ratio (1.0 is right) and the Kupiec p-value.
- **Alpha decay.** For each sleeve, the rolling 60 and 120 day IR. It fires when the 60 day IR stays below zero for 20 days, or the 120 day IR falls below half of the backtest's (the `oos` Sharpe, else the benchmark-relative IR).

The portfolio owner gets a `risk` warning when the violation ratio leaves the band or a sleeve decays, once per crossing. `GET /api/risk/live` shows one of your portfolios on its latest day and `GET /api/risk/snapshots` pages its history (`?strategy_id=` for one sleeve). The MCP tools `live_risk` and `risk_snapshots` read the same.

### Intraday P&L

The intraday engine (Phase 21) keeps P&L during the session when `[production.intraday_pnl] enabled = true` (off by default, `snapshot_minutes` 5, `stale_mark_seconds` 120). It builds nothing on a daily install. The engine updates it after each bar's fills, for the portfolios of its books.

- **Marks.** The latest price per ticker from the stream: a trade, the last trade or mid of a live quote, or a bar's close. A delayed quote never counts.
- **P&L.** Per portfolio and per strategy sleeve. The day starts from the last tick's snapshot, priced at the prior close. Fills of the day book at average cost: realised P&L when a fill reduces a position, unrealised from the marks, fees apart. A manual fill counts only in the whole portfolio.
- **Snapshots.** Every five minutes one `intraday_snapshots` row per book: the P&L split, the day's return, the drawdown from the day's high, gross and net exposure, and how many held names have a stale (older than two minutes) or missing mark. The day's high survives a restart.

`GET /api/risk/intraday` pages one of your portfolios for a day, newest first (`?day=`, `?strategy_id=` for one sleeve, `?all_books=true` for every book). The MCP tool `list_intraday_snapshots` reads the same, and the console's Intraday engine page shows each of your portfolios' latest row.

In the lab, the `pool_correlation` survival test refuses a strategy whose validation returns correlate above 0.7 with any active strategy, unless its IR is at least 10% better. It is in the `promotion` preset, so a strategy that adds nothing new fails the gate unless an admin overrides it with a reason. The lab compares against the active strategies of its own state.

## Splits and dividends

The `ingest_metadata` job brings new splits and dividends into the lake every trading day. It reads EODHD when its key is set and `[ensure.plans] eodhd` is a paid plan, else Yahoo. Name one yourself with the job's `params.source`. EODHD costs 2 calls a ticker a day, and 10 more once for a ticker with no company details yet. Yahoo refreshes the details every day.

- A dividend is stored as the cash one share paid on its own ex-date. Yahoo restates dividends for later splits, so Stonks undoes that. Yahoo only fills gaps and never changes a stored event.
- One event is stored once. If a second source dates it up to four days apart with the same value, the stored one stays.
- When a source cannot say whether there was a split or dividend, the ticker counts as failed. An endpoint your plan does not cover counts as failed too.
- When Stonks counts the shares of such a ticker itself, the job fails, even if every other ticker worked. That is a ticker held in a simulated portfolio or a model book, one Stonks bought in a broker account, or one with an order waiting. The rest of a broker account or an imported statement arrives in new shares by itself. It tries those tickers again the same night (see [Retries](#runs-and-catch-up)). If the last try still misses one, an alert says how many held tickers it could not read. The trading run still goes on, on the old number of shares, so check those tickers by hand. The next good fetch puts the shares right.

Before a book decides, the tick applies the splits and cash dividends of its holdings, once per book. The `corporate_action_ledger` table records each one.

- An event applies once its ex-date is on or before the tick's date, even when its row reached the lake after the ex-date tick.
- It acts on the shares held at the close before the ex-date. Shares bought later were bought at post-split prices and are not scaled. A position closed in between is skipped.
- After a gap of several days, events and paper fills are taken in date order. Shares bought in the gap before the ex-date get the event too.
- The events of a ticker may arrive on different nights and in any order. A dividend is paid on the shares an earlier split made. If the dividend came first, the rest of it is paid when the split arrives, on the same ledger row.
- An event on or before a book's first snapshot is left out, so a ticker's full history can arrive in one night without touching a running book.
- A dividend quoted in pence is paid in pounds.
- A protective stop moves to the new shares and price before the run looks at the stops.
- It waits, and alerts, until the lake has a bar for the ticker on or after the ex-date. Before that the price is still the old one.
- Working orders decided before a split's ex-date are resized. A manual order and a protective stop go by the day they were placed. Fills booked for them before the ex-date move to post-split shares too, as the broker reports them. `fills.split_factor` keeps the ratio, so costs, tax, the journal and what the book owns still start from the trade as it was made. An external broker's account already shows the event, so only the ledger row is written.
- Events on or before a portfolio's last snapshot at the upgrade count as done.

Model books follow the same rules and keep their rows in the same table under `model:<book>`. Their record starts with their first run on this version. An event they missed before that is not repaired.

## Signals and automation modes

Each tick scores every active strategy once for everyone, and shadow strategies too when model books run. After the model books move, the tick stores what each strategy said:

- `signals`: one row per strategy and ticker, with the score, its rank and its weight in the model book.
- `signal_events`: what changed (`entry`, `exit`, `increase`, `decrease`) with a plain reason. A strategy can give its own reason through an `explain(ticker, as_of, lake)` method.

A strategy with a model book signals what its book did. A book that fills at the next open counts the orders it placed that day, so a signal goes out the evening the strategy decides, not a run later when the order fills. One without a model book signals new and dropped tickers. With `[production] model_books = "all"` every active strategy gets a model book. A same-day rerun writes nothing twice.

Strategies that set `parallel_scoring = True` are scored in worker processes over a read-only copy of the lake. `[production] scoring_workers` sets the processes (default 1, the tick's own process, and 0 means every core) and `parallel_min_estimates` (default 2000) is the smallest job worth a pool. The pool copies the lake for every tick, so it only pays off for strategies with an expensive `estimate_return`. Raise `scoring_workers` for those alone. Other strategies are scored in the tick's own process.

The tick trades one book per portfolio from its subscriptions (`[production] books_from_subscriptions = true`, the default):

| Mode | What the tick does |
|------|--------------------|
| notify | Sends the day's signal events to the outbox. Places nothing. |
| paper | Trades a simulated account. A broker portfolio gets its own paper account (`<id>_paper`), so paper money never reaches the real one. |
| auto | Trades the portfolio's connected broker account. |

```mermaid
flowchart LR
  S[signal phase] --> N[notify: outbox]
  S --> P[paper: simulated account]
  S --> A[auto: broker account]
  P --> R[(portfolio_runs)]
  A --> R
  A -->|broker error| X[auto paused]
```

- Client ids carry the portfolio, so two portfolios never share one.
- Every book writes one `portfolio_runs` row per tick: mode, status, counts, any halt, and its paper and auto subscriptions.
- Paper days for the auto gate come from `portfolio_runs`: days that finished without an error or a risk breach, after the last breach and after the last switch to notify. Only weekdays up to today count, and a day halted with `all` traded nothing, so it does not count. The subscriptions view shows the same count.
- A real tick for a date after today is refused. Only a dry run may look ahead.
- Auto needs 20 paper days, an active strategy, a healthy connection that can trade, no halt, and a fresh second factor.
- A broker error pauses the portfolio's auto subscriptions with a `paused_reason`, writes an audit row and tells the owner. A plain rejection pauses nothing. Resume by switching back to auto, which runs the checklist again.
- Auto trades only an active strategy. When a strategy leaves `active` (demoted to shadow or retired), its auto subscriptions pause with `strategy_not_active: <status>`, an audit row and a notice to the owner. The tick also refuses, and pauses, any auto subscription whose strategy is not active. Notify subscriptions go on. A paper subscription that was running when the strategy went back to On trial opens nothing more, and its exits go on (REQ-EXEC-X-11). Following the strategy on paper again after the move, or one that was never approved, is a paper trial and trades.
- A retired strategy exits its own holdings in each paper book that follows it, whatever the other strategies decided for those tickers. Once it holds nothing its subscription is turned off (audited as `service:system`). Its auto subscriptions pause instead, so real holdings wait for their owner, who is asked whether to sell or keep them.
- An auto book trades only what it owns in the connected account. What it owns is its own net filled quantity per ticker (its fill ledger, carried through splits). Holdings you bought yourself are marked in the snapshot but never traded, and an order that would sell your own long or cover your own short is dropped (`external_holdings_skipped` in the tick summary). The book sizes on the account's cash plus its own positions. The legacy live default book of `[brokers].kind` still treats its whole account as its own, so keep that account dedicated.
- Owner risk limits (`users.risk_policy_json`) tighten every portfolio the owner has. They can only make limits stricter.
- The default book `pf_default` follows every active strategy. A promotion subscribes it to the strategy when it has no subscription yet: paper on the simulated broker, auto when `[brokers].kind` is an external broker. The row is audited as `service:system`. Migration 022 did the same once for the strategies already active. A subscription the owner turned off stays off.
- Upgrading an install whose `[brokers].kind` is external (for example `alpaca`): migration 022 wrote those `pf_default` rows in paper, because `pf_default` was a simulated portfolio. The first real tick turns the rows the system wrote to auto (audited as `service:system`, reason `default_book_live_broker`), so the live account keeps trading. A row whose mode someone changed is left alone. If the live default holds positions but no auto strategy runs on it, each tick sends a "default book unmanaged" alert.
- A dry run plans the same books but writes nothing: no paper account rows and no mode switch.
- With the flag set to false the tick trades only the old single book: `pf_default` over every active strategy.

## Financing of short books

A portfolio with `allow_short` trades on margin. Each tick its paper broker charges the borrow fee of every short and interest on negative cash for the calendar days since the last charge. The tick keeps that date in `financing_accruals` and each charge in `financing_charges`, both written with the snapshot. A book with no stored date starts from its latest snapshot. A dry run charges nothing.

A short book at IBKR (a margin gateway) reads borrow from the broker instead of the settings. The short rules ask IBKR whether a name can be borrowed and how many shares are on offer, and take the fee from the lake's `borrow_rates`. The `ingest_borrow` job fills that table each trading day while a gateway is configured.

IBKR debits the real borrow fee itself. So the book's P&L sees it the day it is owed, each tick of a short book at IBKR also books the fee of its own shorts at IBKR's rate (the live locate and the `borrow_rates` fee) into `financing_charges`, from the stored accrual date. Debit interest is left to the broker's statement.

## Model books (shadow mode)

`shadow` strategies are scored each tick and never traded. With `[production] model_books = "all"` (the default) approved (`active`) strategies keep their test book too, so an approved strategy's own record stays visible on its page. It reuses the run's signal scores, so each approved strategy adds one decision and simulated fills per run. Set `"shadow"` to keep test books for strategies on trial only. Each runs alone against a virtual portfolio seeded with `initial_cash`, with the same risk policy, always on a simulated broker:

- `shadow_decisions`: one row per hypothetical order.
- `shadow_portfolio_snapshots`: one row per strategy per `as_of`.

Model books fill like paper books. With `paper_fills = "next_open"` a day's decisions are written as `working`. The next tick fills them at the next session's open before the book decides again, and marks each row `filled` (with `filled_on`, the day of that open) or `expired`. Version books (`model_version_decisions`) work the same way.

A failing model book is reported in the tick summary and never affects real books. Turn it off with `[production].shadow_enabled = false`; `--dry-run` writes nothing.

## Go-live and promotion

```bash
uv run stonks pnl --strategy <shadow-id>
uv run stonks golive check <shadow-id>          # exit 1 when a check fails
uv run stonks registry promote <shadow-id>
uv run stonks registry promote <id> --override --reason "why"
uv run stonks registry history <id>
```

With `[golive] incubation = true` the gate needs at least 63 days (or MinTRL, capped at 252), 20 trades, live results inside the Monte Carlo band, no quit-rule breach, stored reports for every `promotion` preset test, non-zero costs, a recorded hypothesis, at least 30 backtest trades, and a backtest seen through at least one named market crisis (`crisis_window`). When the price history reaches no crisis, that check passes and says so (P35 asks for a crisis only where data allows). For an approved strategy the gate reads its own part of the default book: the daily returns the `risk_monitor` hook stores for the strategy's sleeve in `risk_snapshots`. Other strategies' results and any deposits or withdrawals never count. Days the strategy holds nothing have no sleeve row and are not trial days. With no sleeve row there is no trial record, and the gate fails rather than read the shared book, so keep `[production.risk_monitor] enabled` on. The gate never changes status; `registry promote` does, and refuses without a pass or an override.

## Reading P&L

Every page shows one headline for a portfolio's value and day change: `day_change` on `GET /api/pnl` and `GET /api/insights` (`day`, `previous_day`, `value`, `change`, `change_pct`, `net_flows`), both from `production.pnl.day_change`. It compares the latest daily snapshot with the one before, and is empty across a gap longer than a long weekend. Deposits and withdrawals since `previous_day` are in `value` and in `net_flows`, never in `change` or `change_pct`: new money is not a gain. The Insights `1d` row carries the same number as `gain`.

The period table on Insights shows `gain`, what the portfolio made: `change` less `net_flows`. A period starts at the last saved value on or before its first day, at most 4 days older. Without one the row says "No saved value to start from", so a week never covers 26 days. Format `change_pct` with one formatter everywhere.

```bash
uv run stonks pnl                      # the default portfolio, from inception
uv run stonks pnl --since 2026-09-01   # rows from this day on
uv run stonks pnl --strategy <id>      # a model book
```

Columns: `date`, `value` (cash plus marked positions), `change`, `daily`, `cumulative` (since the first snapshot) and `drawdown` (below the running peak). `--since` only trims rows; `cumulative` and `drawdown` still count from inception.

**Why the value changed.** `GET /api/insights/value-change?period=1m` (also the `get_value_change` MCP tool and a block on Portfolio overview) splits the change between two daily snapshots into parts, in total and per holding:

| Part | What is in it |
|---|---|
| `price` | Price moves of the shares held at the start |
| `trades` | What shares bought or sold short in the period have made since |
| `exchange_rates` | Exchange rate moves of a book at a broker. A paper book counts foreign shares one for one, so it has none |
| `dividends` | Dividends, after tax withheld |
| `costs` | Fees, slippage and financing, negative when paid |
| `cash` | Interest and other cash entries |
| `deposits` | Deposits less withdrawals. Never part of `gain` |
| `unexplained` | What is left over |

The parts add up to `change`, and `gain` is `change` less `deposits`. `gain` is empty when a deposit or withdrawal in the period has no exchange rate, since that money would be inside it. `unexplained` says where the rest was found: `shares` with no trade or split behind them, `cash` with no entry, or saved values that differ from the `prices` known now. A large amount there means a record is missing, so look for a transfer, a trade that was not synced or a split booked late.

## Returns and cash flows

`cumulative` is the plain change in value, so a deposit would look like profit. The P&L views, Insights and `stonks pnl` also show returns with the money a person moved taken out:

- **Time-weighted return (TWR):** each day's return with that day's deposit or withdrawal taken out, chained. A flow counts at the start of its day: `value today / (value yesterday + flow) - 1`. It shows how the investments did, whatever the timing of the flows.
- **Money-weighted return (MWR):** the rate (XIRR) that turns the start value and the flows into the latest value. It is a yearly rate over a year or more, and the plain rate over a shorter range. It shows what your money earned, timing included.
- **Net deposits:** deposits less withdrawals inside the range.

Every return says what it is: the method (TWR or MWR), the first and last day it covers, and "annualized" only when it is a rate per year. The console, the API (`returns`, `twr_label`), the MCP tools and the CSV files all take the label from `insights/labels.py`. In the daily P&L CSV, `daily_change_pct` and `change_since_start_pct` are plain changes in value, deposits in them, and `twr_not_annualized` is the return, with `twr_from` and `twr_to` beside it. Insights shows a benchmark (SPY.US, or `?benchmark=`) over the same dates as each period's return, dividends in, in the benchmark's own currency.

A **period report** covers one month, quarter or year: TWR, MWR and the benchmark, net deposits, realised and unrealised P&L, fees, dividends and the largest drawdown, each with the days it covers. Open Insights, Period report, and print it or take the CSV (`GET /api/insights/period-report`, `GET /api/exports/period-report`, `period=2026-03`, `2026-Q1` or `2026`). A figure whose currency has no exchange rate stays empty and says so.

Only deposits and withdrawals are flows. Dividends, interest and fees stay inside the return. A broker book's flows come from its sync. A broker flow in another currency than its account is converted to the account currency at the stored FX rate of its day. When no rate exists, TWR and MWR are left out and the view names the currency. On a simulated book, record them yourself. Recording one also moves the book's cash:

```bash
uv run stonks cash-flows record --kind deposit --amount 5000 [--currency EUR] [--date YYYY-MM-DD] [--note ...] --user you@example.com
uv run stonks cash-flows list --user you@example.com
uv run stonks cash-flows reverse ID [--note ...] --user you@example.com   # correct a mistake
```

**Cash that went up with no deposit.** A sync can bring more cash than the trades, dividends and flows of the day explain. Stonks shows it as Cash went up, not confirmed as a deposit. It is left out of profit and out of net deposits, and every return over that day says Not final (`unconfirmed_inflows`, `not_final`). The next sync that lists the deposit or the broker's statement file settles it. The risk rules and halts keep reading confirmed flows only.

A flow is never edited or deleted. To correct one, reverse it: a second entry dated today takes the same money back, linked to the first (`reverses_id`), and the audit log gets a row. It is dated today because the daily values since the mistake already hold the money. An entry is reversed once, and a reversal is not reversed: record a new deposit or withdrawal instead.

Books history (Insights, Books history, or `GET /api/portfolios/{id}/books-history`) lists every flow, correction, tax setting change, lot pick, statement import and undo of a portfolio, with who, when and the values before and after. It reads the append-only audit log.

An amount in another currency than the portfolio's is converted at the stored FX rate of its day. The row keeps what was paid, its currency and the rate. With no stored rate it is refused. `GET /api/exports/cash-flows` downloads the flows, `GET /api/exports/pnl` the daily P&L and `GET /api/exports/positions` the holdings and cash, each with its currency and ISO dates.

The risk rules read the same flows. The circuit breaker, the drawdown scaler and the live stage gate's daily book return take them out, so moving money never trips or hides a halt. The volatility and drawdown on the Risk page take them out in the same way. While a flow has no FX rate the page shows no drawdown and names the currency. A broker flow in another currency with no FX rate leaves their curve as it was, and the log says so (`risk_curve.fx_missing`).

The API does the same (`/api/portfolios/{id}/cash-flows`). A withdrawal larger than the cash, a date before the book's latest snapshot or in the future, and a running tick are refused. The running tick refusal writes nothing and says to try again in about a minute (`Retry-After: 60`). A live book (`live_small` or `live_scale`) and a broker book take flows only from their broker sync, and the refusal points to the Connections page. Sending the same request again with the same `Idempotency-Key` records one flow.

## FX rates

Portfolios report in their base currency (see `docs/tax.md`). Values in other currencies need FX rates in the lake:

```bash
uv run stonks ingest fx --pairs EURUSD,GBPUSD --since 2024-01-01
```

Run it after the daily price ingest, for every pair between a held currency and a base currency (one pair per currency to USD is enough: Stonks crosses through USD). Each pair is one unit of the `ingest_runs` row, so a bad pair never blocks the rest. Without a rate the base totals stay empty and `fx_missing` names the currency. Insights, look-through and the position weights count every holding in the base currency, so a holding with no rate is left out of them and named (`unconverted`). Tax files come from `stonks tax gains|dividends --year Y [--portfolio ID] [--out FILE]`.

A book at a real broker trades in its base currency. The tick reads the FX rates known on the decision day (never a later one) and sizes every order in that currency. The live caps, the price band and today's sent notional use the same currency. An opening order on an instrument whose currency has no rate, or only a rate more than one trading day old, is dropped and the pair is named (REQ-EXEC-SAFE-14). The tick summary lists the missing ones under `fx_missing`. The owner's allocation and the account's value are converted with the same rates: while one of them cannot be, nothing new opens. So keep `stonks ingest fx` in the daily schedule for a book that holds another currency. A closing order still goes. Orders reach the broker priced in the instrument's own currency. The book's snapshot values its holdings in its base currency too.

A simulated paper book still works in one unit: its ledger settles fills in the instrument's currency, so it is not converted yet.

The admin totals convert every book at the latest rate on or before a named day (`fx_date`), shown under the sums.

## Trading costs and the journal

Every order the tick places records its decision: the price the strategy decided at (the latest close), the day, why it traded (the trigger, the strategy, the signal score and rank, the constructor and the target weight) and what the cost model expected it to cost. Each fill records its arrival price, the market price before costs.

```bash
uv run stonks tca summary                     # the default portfolio, all orders
uv run stonks tca summary --by strategy       # or ticker, portfolio, algo, order_type, day, week, month
uv run stonks tca quality --month 2026-11     # one month by order type
uv run stonks tca journal --since 2026-09-01  # orders with reason, outcome and notes
uv run stonks tca order <client-id>           # one order in full
uv run stonks tca note <client-id> "text"     # add a note
uv run stonks tca edit-note <note-id> "text"  # change your note
uv run stonks tca note-history <note-id>      # every saved text of a note
uv run stonks tca refresh                     # fill next-session prices from the lake
```

The summary shows implementation shortfall in basis points of the traded value at the decision price. Positive numbers are costs.

- `delay`: the move from the decision price to the arrival price.
- `impact`: the move from the arrival price to the fill price (spread, slippage, impact).
- `fees`: the fees charged.
- `IS`: all three together.
- `opportunity`: what the unfilled part cost, measured at the next session's close.
- `convention`: how much more the live fill paid than a backtest would have, which fills at the next session's open. A paper book fills at that open, so its `convention` is zero.
- `model` and `gap`: the cost model's estimate and the realised shortfall minus that estimate. A gap that stays above zero means the cost model is too cheap.

An order with no decision price (a manual order placed while prices were stale, or an imported trade) has no shortfall. The journal keeps its row with the reason, and the summary leaves it out and says how many it left out.

### Execution quality by month

The journal's Costs view, `GET /api/tca/quality` and `stonks tca quality` show one month by order type: limit on open, limit with a price collar (Stonks set the limit), a limit a person set, stop, each algo, and market. A month with real-money orders shows only those, and says how many paper orders it left out.

- **Fill rate**: the filled share of what was ordered, by value. Orders still working and orders the broker refused do not count.
- **Price improvement**: positive when fills beat the market they met. That market is the live quote Stonks held when it sent the order (the ask for a buy, the bid for a sell), kept in `orders.arrival_bid` and `arrival_ask`. Stonks reads a quote before it sends an opening ticket while the price band is on, and for the orders a run sends without a ticket. Without a live quote with both sides it is the arrival price, and `against_quote` says how many orders had a quote.
- **Cost against the model**: the shortfall minus the cost model's estimate.

Orders are weighed in the portfolio's base currency. An order whose currency has no FX rate is left out and counted.

An edit to an order note keeps the earlier text (`journal_note_versions`, append-only). A note edited before this was kept starts with the text it had then.

The next session's open and close arrive a day later. The tick fills them in after every run, and `stonks tca refresh` does it by hand. For an external broker the arrival price is that next open. For a paper book it is the open it filled at, before costs.

The go-live report shows the strategy's live shortfall next to the modelled cost. The same numbers are in the API under `/api/tca` and in the MCP tools `tca_summary`, `trade_journal` and `order_tca`. A trader only sees the orders of their own portfolios and edits only their own notes.

Backtests use the same math. `Backtester.decision_prices` holds the close each order was decided at, and `production.tca.backtest_shortfalls` prices the simulated fills against it.

### Intraday costs

Intraday orders are priced against minutes and the recorded quotes (`[streaming.record]`), not the next session.

```bash
uv run stonks tca intraday                        # all intraday orders of the default book
uv run stonks tca intraday --by sleeve            # or order, strategy, ticker, portfolio, day
uv run stonks tca intraday --by order --json      # one row per order
uv run stonks tca calibrate --interval 1m --end 2026-09-25 [--start 2026-09-01] [--out proposed.toml]
```

- The arrival price is the next minute's open, the price a backtest fills at.
- `spread` is the quoted half spread paid at the fills and `residual` is the rest of the impact. `quoted` is the spread at the decision.
- A quote older than 60 seconds is not used.

`stonks tca calibrate` fits the cost model's half spread (per asset class) and square-root impact to the recorded quotes and the intraday fills. It reads nothing after `--end`. It prints a proposed `[backtest.costs]` block, or writes it to `--out`. Stonks never applies it. Read the fit (quotes, fills used, r2, notes), then copy the block into your config by hand. With too little data a value stays as it is and a note says why. Books filled with recorded quotes already pay the quoted half spread, so set `half_spread_bps` to 0 for them.

## Options research

Chains in the lake, pricing, backtests and validation. Nothing in the tick trades options. A strategy can run each day on paper and later with real money (below).

```bash
uv run stonks options ingest --underlyings AAPL.US,MSFT.US --since 2025-01-01   # EODHD options
uv run stonks options chain AAPL.US --as-of 2025-06-02                          # IV and Greeks
uv run stonks options backtest vertical_spread --underlyings AAPL.US --start 2025-01-01 --end 2025-12-31
```

Each backtest is a trial in the lab's trial ledger and prints its run id. `uv run stonks lab verify <run id>` backtests it again from its manifest and says whether the chains, the bars or the score changed. The result also shows buy and hold of the underlyings over the same days.

EODHD serves US options as a separate Marketplace subscription (not part of All-In-One). `ingest` keeps strikes within 30% of spot and expiries within a year by default (`--strike-band`, `--max-expiry-days`). Each run writes one `ingest_runs` row of kind `options`, and a failed underlying is a soft fail.

## Live options

Live options at IBKR (roadmap 17.8) are off in every portfolio until its own trader turns them on. Do that only after live stock trading is stable and the IBKR options data add-on (OPRA) is bought. An option order opens only when all three hold:

1. its trader set an options approval level above `none` on the Real-money settings page, with a reason and a fresh code.
2. the portfolio is at stage `live_small` or higher.
3. no admin has turned options off for the whole install. `[production.options] live` is true by default. An admin can only set it to false, which stops every new position and never a close.

| Level | May open |
|-------|----------|
| `none` | nothing (the default) |
| `covered` | covered calls, cash-secured puts, long calls and puts, protective puts |
| `spreads` | plus verticals and iron condors |
| `naked` | plus uncovered short puts. Naked short calls stay refused. |

Keep the level at or below what IBKR granted the account. A close never needs the three conditions: a book can always wind down.

Once the add-on is bought, check it with the live contract test before you turn the switch on. It needs IB Gateway logged in to the paper account and US market hours. It reads a chain, quotes and Greeks, and IBKR's margin preview of one call spread. It never sends an order.

```bash
STONKS_RUN_LIVE_TESTS=1 STONKS_IBKR_OPTIONS_DATA=1 uv run pytest -m live tests/integration/live/test_ibkr_options_live.py
```

It uses the same `STONKS_IBKR_HOST`, `STONKS_IBKR_PORT` and `STONKS_IBKR_ACCOUNT` as the stock live tests. A failure names its cause, for example quotes that are still delayed.

```toml
[production.options]
live = true                   # false: nobody opens an option position
collar_share = 0.0            # limit at the mid, 1.0 at the touch. Never market orders.
max_spread_pct = 0.5          # no order on a quote wider than this share of its mid
auto_approve_closes = false   # every option order waits for a person
max_loss_per_group = 0.02     # of equity, when option_max_loss sets none
max_loss_total = 0.10

[production.options.expiry]
close_sessions = 1            # close or roll on the session before expiry
action = "close"              # or "roll"
roll_target_days = 35
close_longs = true
watch_band = 0.01
```

- `options_live` runs after the tick. It books IBKR's assignments, exercises and expiries into the ledger (from the Flex statement, so set up Flex), plans a close for every option with `close_sessions` sessions or fewer left, or a roll with `action = "roll"`, prices each at the mid from live quotes, runs the option risk rules on the live book and previews the margin with IBKR's what-if. Each leg becomes a ticket held for you (hold `options`). The owner hears about each order: waiting, filled, rejected, refused, not filled or expired.
- Live books always run the defined-risk rules: `short_option_guard` capped at the approval level, `option_margin`, and `option_max_loss` at the tighter of its own limits and the ones above. Greek limits follow `[production.risk.rules.option_greek_limits]`.
- Approve the tickets on the Approvals page. `live_submit` sends them before the next open: a single leg as a day limit, a roll or a spread as one combo order at its net limit. A combo waits whole while any leg is not approved.
- `options_expiry_watch` runs an hour before the close. A short option that expires today, still held and in or near the money, sends a high urgency alert. It never sends an order. Close it by hand from the ticket, or in TWS.
- A quote with no bid and ask, or one too wide, makes no order. The job reports it, and the watch still alerts on expiry day.
- Shares an assignment or exercise delivers are booked at the strike and belong to no strategy. Keep them or sell them with a manual order.

## Options strategies that run each day

An options strategy runs on paper first and with real money only once it has shown enough (REQ-LEAD-OPT-1 to -5). The `options_strategies` job runs after the day's chains are stored.

```bash
uv run stonks options paper-start vertical_spread --user EMAIL --underlyings AAPL.US   # a paper portfolio of its own
uv run stonks options runs --user EMAIL                      # each run and what it still needs
uv run stonks options paper-stop RUN --user EMAIL --reason "..."
uv run stonks options paper-day [--as-of YYYY-MM-DD]         # the day's pass by hand
```

- **It needs stored chains.** Turn on the `options_chain_snapshot` job. A day counts only when every underlying had real stored quotes that day. Generated chains never count. A chain is a snapshot after the close, so paper fills are next-day fills on those quotes.
- **On paper** the orders go through the same tickets, pricing, risk rules and submit step as real ones, and the system approves them. They fill at their limit when the next day's quotes reach it, with fees. Assignments and expiries are booked. A stock split stops the run, because a paper book cannot follow the changed contracts.
- **A day is a closed US session** since the strategy started. `paper-day` before the close, on a holiday or for an earlier date does nothing and says why.
- **When you stop one** nothing new opens. What it holds still closes before its expiry, on paper too, and those days do not count as evidence.
- **Real money** needs three things for the same strategy, settings and underlyings: the newest validated backtest passed on at least 60 days of real quotes, 20 paper days counted, and one option it opened on paper reached its expiry. The portfolio's own trader then starts it on the Real-money settings page with a reason and a fresh code. Each order waits as a ticket. The evidence is checked again right before an order is sent.
- **The worst loss is known before entry.** The ticket shows it in euro, with the cash or shares that cover it. An order whose loss has no limit, is not covered or cannot be turned into euro is refused. A strategy never uses the `naked` level and never buys shares in a real account.
- **Key information documents.** A retail account in the EU or the UK buys an option only when the trader has recorded that the broker has the document for that underlying. When the broker itself refuses an order for want of one, Stonks remembers it and sends no more buys there until the trader records a newer answer. Sells and closes need none. This follows brokers' published practice and is not legal advice.

## Settings in the console

Settings, System shows admins the broker, data sources and cost presets, read only. The same column shows the System settings form (see System settings in the console above): each setting grouped as the server groups it, with its default, one change per setting after a fresh second factor, a required reason for the audit log, and the server's error under the field it names. Keys, tokens and passwords are never editable there; they stay in `.env`.

## Without the scheduler

Plain cron works too. After the US close in UTC terms (22:30 UTC is safe all year):

```cron
30 22 * * 1-5  cd /opt/stonks && uv run stonks ingest prices --tickers AAPL.US,MSFT.US >> logs/ingest.log 2>&1
45 22 * * 1-5  cd /opt/stonks && uv run stonks tick >> logs/tick.log 2>&1
0  23 * * 1-5  cd /opt/stonks && uv run stonks health --notify >> logs/health.log 2>&1
*  *  * * *    cd /opt/stonks && uv run python -m stonks.notify deliver >> logs/notify.log 2>&1
0  */6 * * *   cd /opt/stonks && uv run python -m stonks.connections sync --due >> logs/sync.log 2>&1
0  2  * * *    cd /opt/stonks && uv run python -m stonks.ops backup --server http://127.0.0.1:8000 >> logs/backup.log 2>&1
```

Drop `--server` when no `stonks serve` runs.

cron does not know exchange holidays; on those days the tick finds no new bars and trades nothing.

## Troubleshooting

### Thread dump of a stalled app

When `stonks serve` stops answering, a thread dump shows where each thread waits. `py-spy` is in the dev dependency group, so `uv sync` installs it. Find the process id of `stonks serve`, then run:

```bash
uv run py-spy dump --pid PID            # every thread's stack, once
uv run py-spy dump --pid PID --locals   # with each frame's local variables
```

The dump only reads the process. It does not pause or stop it, so take it before any restart. On Windows run it from an admin shell. In a container it needs the `SYS_PTRACE` capability.

## Runbooks

- [When the owner is away](runbooks/owner-away.md): one page to print, for a person with no technical knowledge
- [Tick failed](runbooks/tick-failed.md)
- [Data stale or bad](runbooks/data-stale.md)
- [When EODHD is gone](vendor-loss.md)
- [Back up and restore](runbooks/restore.md)
- [Deploy failed](runbooks/deploy-failed.md)
- [Broker outage](runbooks/broker-outage.md)
- [Disk full](runbooks/disk-full.md)
- [Switch to the backfill lake](runbooks/switch-lake.md)
- [Move the PC app into Compose](runbooks/pc-compose-cutover.md)
- [Move the PC app back from Compose](runbooks/pc-compose-rollback.md)
- [Stuck or unknown order](runbooks/stuck-order.md)
- [Drift between Stonks and the broker](runbooks/reconcile-drift.md)
- [Gateway login expired](runbooks/gateway-reauth.md)
- [Kill switch and drills](runbooks/kill-switch-drill.md)
- [Lost device, leaked token or break-in](runbooks/security-incident.md)
- [Personal data was lost, read or changed](runbooks/personal-data-breach.md)
- After an incident that stopped trading or lost data: a short blameless note within 7 days, see [incidents/README.md](incidents/README.md)
- IB Gateway set-up and the weekly login: `deploy/ibkr/README.md`
