# Runbook: switch the app to the backfilled lake

Use this to move the app onto the data folder the full EODHD backfill (`stonks ingest backfill`, see [../backfill.md](../backfill.md)) fills, and let the app run the rest of the backfill itself. The backfill does not need to be finished first: the app carries on where the standalone task stopped, and the console, lab tests and data fetches work while it goes on.

On the owner PC:

| What | Where |
|------|-------|
| Backfilled data folder (new) | `C:\Git\Stonks\data\eodhd` (`lake.duckdb`, `bars\` Parquet store, `state.sqlite`) |
| Old April lake (retire) | `C:\Git\Stonks\data\lake.duckdb` and `C:\Git\Stonks\data\state.sqlite` |
| Copy of the old lake (keep) | `C:\Git\Stonks\data\backup-2026-10-12\` |
| Backfill task | Windows task `Stonks EODHD backfill`, runs `data\run-backfill-hidden.vbs`, which runs `data\run-backfill.ps1` |
| Backfill log | `C:\Git\Stonks\data\eodhd\backfill.log` |

## Why one switch, and why inside the app

DuckDB allows one writing process per lake file. While the backfill task runs, `stonks serve` cannot open that lake, and while `stonks serve` runs, the backfill cannot. So the switch is one step: stop the standalone backfill for good, then let the app own the lake and run the backfill itself (`[ingest.backfill] run_in_app`).

Inside the app the backfill runs on its own thread. Each write batch queues on the API's single lake writer (the `lake_write` lane) with every other lake job, holds it for that one batch and queues again, so ingests, universe refreshes and ticks run between its batches. Reads and lab runs never wait for it. Pause, resume and status go through the API or the CLI.

Once the backfill is done, the `backfill_topup` scheduler job keeps the lake current. It runs the backfill's `daily_topup` phase inside the app, on the same lake writer, never as a second process:

```mermaid
flowchart LR
    S[scheduler<br/>backfill_topup 03:30 UTC] -->|POST /api/ingest/backfill/topup| A[stonks serve]
    A -->|lake_write lane| L[(data/eodhd lake)]
    A -->|one bulk call per exchange and day| V[EODHD]
```

Each run asks for one bulk file per exchange and weekday since the last stored day (at most `[ingest.backfill] topup_days`, 10 by default, max 60), and stores it for every ticker whose history the backfill already holds. That is about 100 calls per exchange and day. The job stops at `max_calls` (20,000 by default) or the day's budget, and the next run carries on.

The job ships **off**. It needs the All-in-one plan (`STONKS_EODHD_PLAN=all_in_one`); on another plan it refuses before it queues anything.

## Before you start

1. See how far the backfill got:

   ```powershell
   cd C:\Git\Stonks
   $env:STONKS_DATA_DIR = 'C:/Git/Stonks/data/eodhd'
   uv run --no-sync stonks ingest backfill status
   ```

   Phases with `left` above 0 carry on inside the app after the switch (step 4). Failed units are listed too; `stonks ingest backfill retry --reason "..."` gives them another round.

2. Check `.env` in `C:\Git\Stonks`. It must hold:

   - `STONKS_DATA_DIR=C:/Git/Stonks/data/eodhd` (already set on 2026-12-05, which is why `stonks serve` must not run while the backfill does);
   - `STONKS_EODHD_PLAN=all_in_one` (not set on 2026-12-05; add it, or set `[ensure.plans] eodhd = "all_in_one"` in your own config);
   - an admin's personal API token in `STONKS_CLI_TOKEN`, for `stonks ingest backfill start|pause|resume|status` against the app.

   Never paste the EODHD key into chat or a log.

## 1. Stop the backfill for good

Disable the task first, or its hourly trigger starts the backfill again.

```powershell
Disable-ScheduledTask -TaskName 'Stonks EODHD backfill'
Stop-ScheduledTask -TaskName 'Stonks EODHD backfill'
```

Stopping the task leaves its Python child running. Find it and end it:

```powershell
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -like '*ingest backfill run*' } |
  Select-Object ProcessId, CommandLine
taskkill /PID <pid> /F
```

The backfill is resumable: a unit cut off mid-write is fetched again later, and DuckDB replays its WAL (`lake.duckdb.wal`) the next time the lake opens. Run the `Get-CimInstance` line again: nothing should be left.

## 2. Migrate the new data folder

```powershell
cd C:\Git\Stonks
$env:STONKS_DATA_DIR = 'C:/Git/Stonks/data/eodhd'
uv run stonks db init
uv run stonks db info
```

`db init` applies any migration a recent merge added to the lake and the state DB. `db info` lists the tables and row counts: `instruments` and `bars` should be large (hundreds of thousands of instruments).

The new folder's `state.sqlite` is the app's state from now on. On 2026-12-05 the old `data\state.sqlite` held only its first migration and no strategies, users or orders, so there is nothing to carry over. If you have registered strategies or users in the old state since then, stop here and copy them before you go on.

If you want a backup before the app opens the lake:

```powershell
uv run stonks backup backup
```

## 3. Point the app at the new folder and turn on the in-app backfill

`STONKS_DATA_DIR` moves all three stores at once: the lake, the state DB and the artifacts folder. Set it wherever a Stonks process starts.

| Process | Where to set it |
|---------|-----------------|
| `stonks serve` and every CLI command of the checkout `C:\Git\Stonks` | `.env` in `C:\Git\Stonks` (the CLI loads it, from any working folder) |
| The standalone scheduler (`stonks schedule run`) | Same `.env`. It reaches the lake through the API (`STONKS_API_URL`), but keeps its run records and its lock next to the state DB, so it needs the same folder |
| The in-process scheduler | Nothing extra: `stonks serve` hosts it |
| A Windows task or shortcut that starts serve or the scheduler | Its own environment, if it does not start from `C:\Git\Stonks` |
| Docker Compose (`deploy/compose.yaml`) | Leave `STONKS_DATA_DIR: /data` as it is. Copy the folder's contents into the `data` volume instead (step below) |

For Compose, with the stack stopped (`docker compose down`), copy `lake.duckdb`, `bars\` and `state.sqlite` from `C:\Git\Stonks\data\eodhd` into the `data` volume, then `docker compose run --rm api stonks db init` and `docker compose up -d`. The volume is the deploy's own copy: the PC's folder and the server's never share a lake.

Turn on the in-app backfill in `.env` (never in the shipped `config/default.toml`):

```
STONKS_BACKFILL_IN_APP=true
STONKS_BACKFILL_AUTO_START=true
```

They set `[ingest.backfill] run_in_app` and `auto_start`. `daily_budget` (95,000 by default) stays as the standalone task had it.

Then start `stonks serve` the way you usually do, hidden, with no console window. With `auto_start` the backfill starts with it and picks up from `backfill_units` where the standalone task stopped. Units the task was writing when it was killed are written again on their own (the crash guard).

## 4. Watch, pause and resume the backfill

```powershell
uv run stonks ingest backfill status --server http://127.0.0.1:8000   # state: running, paused, finished ...
uv run stonks ingest backfill pause --reason "lake switch"    # stops after the batch in flight is stored
uv run stonks ingest backfill resume --reason "lake switched"
uv run stonks ingest backfill start --phases intraday_1m --budget 50000 --reason "intraday first"   # only some phases
```

Use the port `stonks serve` listens on. `pause`, `resume` and `start` find the app at `STONKS_API_URL` or `[mcp].api_url` when `--server` is not given. A restart of the app keeps what the backfill was doing: running carries on, paused stays paused. Before the evening tick on a busy day, pausing the backfill leaves the lake writer free.

## 5. Turn on the top-up job

```powershell
uv run stonks settings set scheduler.jobs.backfill_topup.enabled true --reason "app runs on the backfilled lake"
```

The scheduler builds its job table when it starts, so restart `stonks serve` (and the standalone scheduler, if you run one). Then check it is listed and try one run now:

```powershell
uv run stonks schedule next
uv run stonks schedule run-now backfill_topup --reason "<why>"
uv run stonks schedule runs
```

A run that stopped at the budget or the call cap counts as a success: the next one goes on. A unit that gave up after its retries fails the run, and the scheduler alerts.

To change when it runs, `stonks settings set scheduler.jobs.backfill_topup.trigger.at 04:00 --reason "..."`. To turn it off, set `enabled` back to `false`.

The universe jobs keep working as before. `universes_refresh`, `ingest_prices`, `ingest_metadata` and `calendars_refresh` keep the trading universe, its splits and dividends, and the event calendars current. With a paid plan set in `[ensure.plans]`, `ingest_metadata` reads EODHD by itself, so splits and dividends come from the same vendor.

## 6. Verify

1. `uv run stonks db info`: the counts match what the backfill stored.
2. `uv run stonks ingest backfill status --server http://127.0.0.1:8000`: `state` is `running` (or `finished`), and the done counts grow; `daily_topup` shows more units done after each top-up.
3. `uv run stonks health`: no freshness failures for the universe.
4. A lab smoke run on the new lake:

   ```powershell
   uv run stonks lab run momentum --start 2023-01-01 --end 2025-12-31 --tickers AAPL.US,MSFT.US --preset quick
   ```

   It should find bars for both tickers and finish with a verdict.
5. After the first 03:30 UTC run, the newest daily bar of a few tickers (the console's charts, or `stonks health`) is the last session's.

## Phases left after the switch

The standalone backfill process must stay stopped once the app owns the lake. The app's backfill (step 4) runs every phase that is left. To run only some of them, pause it and start it again with `--phases`.

## 7. Retire the old lake (owner steps)

Nothing below is done for you. Wait until the app has run on the new lake for at least a week and a backup of the new folder exists.

Keep, always: `C:\Git\Stonks\data\backup-2026-10-12\`.

Candidates to remove, after you check each one:

- `C:\Git\Stonks\data\lake.duckdb` (the old April lake)
- `C:\Git\Stonks\data\state.sqlite` (the old state DB, one migration, no strategies)
- the backfill task: `Unregister-ScheduledTask -TaskName 'Stonks EODHD backfill'`
- `C:\Git\Stonks\data\run-backfill.ps1` and `C:\Git\Stonks\data\run-backfill-hidden.vbs`, once you are sure you will not run the full backfill again

Moving them into a dated folder such as `C:\Git\Stonks\data\retired-2026-12\` first is safer than deleting. Before any recursive delete, list junctions and folder links (`dir /AL /S C:\Git\Stonks\data`) and remove them with `cmd /c rmdir <link>` first.

Leave `C:\Git\Stonks\data\eodhd\backfill.log` and the `backfill_units` rows in the new state DB in place: the top-up job reads which tickers the backfill finished from them.

## Roll back

1. Turn the job off: `uv run stonks settings set scheduler.jobs.backfill_topup.enabled false --reason "rollback"`, pause the app's backfill (`stonks ingest backfill pause --reason "rollback"`) and remove `STONKS_BACKFILL_IN_APP` from `.env`.
2. Stop `stonks serve` and the scheduler.
3. Remove or comment out `STONKS_DATA_DIR` in `.env`. The app then reads `data\lake.duckdb` and `data\state.sqlite` again.
4. To resume the full backfill instead: `Enable-ScheduledTask -TaskName 'Stonks EODHD backfill'` then `Start-ScheduledTask -TaskName 'Stonks EODHD backfill'`. Never run it while `stonks serve` holds the same lake.
