# Runbook: switch the app to the backfilled lake

Use this once the full EODHD backfill (`stonks ingest backfill`, see [../backfill.md](../backfill.md)) has filled its own data folder and you want the app to run on it, then keep it current every day by itself.

On the owner PC:

| What | Where |
|------|-------|
| Backfilled data folder (new) | `C:\Git\Stonks\data\eodhd` (`lake.duckdb`, `bars\` Parquet store, `state.sqlite`) |
| Old April lake (retire) | `C:\Git\Stonks\data\lake.duckdb` and `C:\Git\Stonks\data\state.sqlite` |
| Copy of the old lake (keep) | `C:\Git\Stonks\data\backup-2026-10-12\` |
| Backfill task | Windows task `Stonks EODHD backfill`, runs `data\run-backfill-hidden.vbs`, which runs `data\run-backfill.ps1` |
| Backfill log | `C:\Git\Stonks\data\eodhd\backfill.log` |

## Why one switch, and why a job

DuckDB allows one writing process per lake file. While the backfill task runs, `stonks serve` cannot open that lake, and while `stonks serve` runs, the backfill cannot. So the switch is one step: stop the backfill process for good, then let the app own the lake.

After the switch, the `backfill_topup` scheduler job keeps the lake current. It runs the backfill's `daily_topup` phase inside the app, as a job on the API's single lake writer (the `lake_write` lane), never as a second process:

```mermaid
flowchart LR
    S[scheduler<br/>backfill_topup 03:30 UTC] -->|POST /api/ingest/backfill/topup| A[stonks serve]
    A -->|lake_write lane| L[(data/eodhd lake)]
    A -->|one bulk call per exchange and day| V[EODHD]
```

Each run asks for one bulk file per exchange and weekday since the last stored day (at most `[ingest.backfill] topup_days`, 10 by default, max 60), and stores it for every ticker whose history the backfill already holds. That is about 100 calls per exchange and day. The job stops at `max_calls` (20,000 by default) or the day's budget, and the next run carries on.

The job ships **off**. It needs the All-in-one plan (`STONKS_EODHD_PLAN=all_in_one`); on another plan it refuses before it queues anything.

## Before you start

1. Check the backfill is done, or done enough:

   ```powershell
   cd C:\Git\Stonks
   $env:STONKS_DATA_DIR = 'C:/Git/Stonks/data/eodhd'
   uv run --no-sync stonks ingest backfill status
   ```

   Every phase you need should show `left` 0. Failed units are listed too; `stonks ingest backfill retry` gives them another round. Slow phases (1m intraday, EDGAR) can keep going after the switch through the app, see [Phases left after the switch](#phases-left-after-the-switch).

2. Check `.env` in `C:\Git\Stonks`. It must hold:

   - `STONKS_DATA_DIR=C:/Git/Stonks/data/eodhd` (already set on 2026-12-05, which is why `stonks serve` must not run while the backfill does);
   - `STONKS_EODHD_PLAN=all_in_one` (not set on 2026-12-05; add it, or set `[ensure.plans] eodhd = "all_in_one"` in your own config).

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

## 3. Point the app at the new folder

`STONKS_DATA_DIR` moves all three stores at once: the lake, the state DB and the artifacts folder. Set it wherever a Stonks process starts.

| Process | Where to set it |
|---------|-----------------|
| `stonks serve` and every CLI command, started from `C:\Git\Stonks` | `.env` in `C:\Git\Stonks` (the CLI loads it) |
| The standalone scheduler (`stonks schedule run`) | Same `.env`. It reaches the lake through the API (`STONKS_API_URL`), but keeps its run records and its lock next to the state DB, so it needs the same folder |
| The in-process scheduler | Nothing extra: `stonks serve` hosts it |
| A Windows task or shortcut that starts serve or the scheduler | Its own environment, if it does not start from `C:\Git\Stonks` |
| Docker Compose (`deploy/compose.yaml`) | Leave `STONKS_DATA_DIR: /data` as it is. Copy the folder's contents into the `data` volume instead (step below) |

For Compose, with the stack stopped (`docker compose down`), copy `lake.duckdb`, `bars\` and `state.sqlite` from `C:\Git\Stonks\data\eodhd` into the `data` volume, then `docker compose run --rm api stonks db init` and `docker compose up -d`. The volume is the deploy's own copy: the PC's folder and the server's never share a lake.

Then start `stonks serve` the way you usually do, hidden, with no console window.

## 4. Turn on the top-up job

```powershell
uv run stonks settings set scheduler.jobs.backfill_topup.enabled true --reason "app runs on the backfilled lake"
```

The scheduler builds its job table when it starts, so restart `stonks serve` (and the standalone scheduler, if you run one). Then check it is listed and try one run now:

```powershell
uv run stonks schedule next
uv run stonks schedule run-now backfill_topup
uv run stonks schedule runs
```

A run that stopped at the budget or the call cap counts as a success: the next one goes on. A unit that gave up after its retries fails the run, and the scheduler alerts.

To change when it runs, `stonks settings set scheduler.jobs.backfill_topup.trigger.at 04:00 --reason "..."`. To turn it off, set `enabled` back to `false`.

The universe jobs keep working as before. `universes_refresh`, `ingest_prices`, `ingest_metadata` and `calendars_refresh` keep the trading universe, its splits and dividends, and the event calendars current. On the All-in-one plan, set `ingest_metadata`'s source to `eodhd` in your config for splits and dividends from the same vendor.

## 5. Verify

1. `uv run stonks db info`: the counts match what the backfill stored.
2. `uv run stonks ingest backfill status`: `daily_topup` shows more units done after each run.
3. `uv run stonks health`: no freshness failures for the universe.
4. A lab smoke run on the new lake:

   ```powershell
   uv run stonks lab run momentum --start 2023-01-01 --end 2025-12-31 --tickers AAPL.US,MSFT.US --preset quick
   ```

   It should find bars for both tickers and finish with a verdict.
5. After the first 03:30 UTC run, the newest daily bar of a few tickers (the console's charts, or `stonks health`) is the last session's.

## Phases left after the switch

The backfill process must stay stopped once the app owns the lake. To keep filling a phase the backfill had not finished, start it through the API, which runs it on the same lake writer:

```powershell
# admin token in $env:STONKS_API_TOKEN
curl -X POST http://127.0.0.1:8000/api/ingest/backfill/topup `
  -H "Authorization: Bearer $env:STONKS_API_TOKEN" -H "Content-Type: application/json" `
  -d '{"phases": ["intraday_1m"], "max_calls": 50000}'
```

Poll `/api/jobs/{id}`. Each call resumes where the last stopped. Lake writers queue behind each other, so a long call delays the evening ingest and tick: keep `max_calls` small enough to finish well before the close.

## 6. Retire the old lake (owner steps)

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

1. Turn the job off: `uv run stonks settings set scheduler.jobs.backfill_topup.enabled false --reason "rollback"`.
2. Stop `stonks serve` and the scheduler.
3. Remove or comment out `STONKS_DATA_DIR` in `.env`. The app then reads `data\lake.duckdb` and `data\state.sqlite` again.
4. To resume the full backfill instead: `Enable-ScheduledTask -TaskName 'Stonks EODHD backfill'` then `Start-ScheduledTask -TaskName 'Stonks EODHD backfill'`. Never run it while `stonks serve` holds the same lake.
