# Runbook: tick failed

Use this when an alert says "tick failed" or "tick partially failed", the scheduler reports `tick failed` or a missed deadline for `tick`, `stonks health` fails `stuck_ticks`, or the Schedule page shows no trading run for today.

```mermaid
flowchart TD
  A[tick alert] --> B{tick_runs status?}
  B -->|running, owner gone| C[restart serve or the local scheduler,<br/>then stonks health]
  B -->|error| D[read the error]
  B -->|partial| E[read the failed books]
  B -->|no row| F[pre-tick failure:<br/>scheduler run error]
  D & E & F --> G{cause}
  G -->|data| H[fix the ingest first]
  G -->|broker| I[broker-outage runbook]
  G -->|disk| J[disk-full runbook]
  G -->|bug or config| K[fix, then rerun]
  H & I & J & K --> L[reconcile live books]
  L --> M[rerun the same as_of]
  M --> N[stonks health: halt clears]
```

## What Stonks does on its own

- Each tick is one `tick_runs` row: `running`, then `ok`, `partial` or `error`. A tick that raises closes its row as `error` and sends an error alert titled "tick failed" with the tick id and `as_of`.
- With several portfolios each book fails alone. The tick then ends `partial` and the warning "tick partially failed" names each failed book and its error.
- A failure before the tick wrote its row (bad config, the lake in use, an empty universe) has no `tick_runs` row. The scheduler run fails and alerts instead.
- A failed scheduled run is not retried. Someone has to rerun it.
- Orders are idempotent. Their client ids come from the date, the portfolio, the strategy, the ticker and the side, not from the tick id. A rerun for the same `as_of` skips every order already in `orders` (unless it was rejected or cancelled). So a same-day rerun is safe.
- A tick killed mid-run (reboot, out of memory, container stop) leaves its row at `running`. After `stuck_tick_minutes` (60) the `stuck_ticks` check fails and opens the operational halt, which blocks buys. The next start of `stonks serve` or the `local` scheduler closes such rows as `error` ("interrupted") when their process is gone. A row from another host is closed once it is 12 hours old.
- A scheduled tick buys a ticker only when the lake holds its latest closed session. When the price ingest failed, the tick still marks and sells, but buys nothing.

## Confirm

1. What the scheduler saw:

   ```bash
   uv run stonks schedule runs --job tick --limit 10
   uv run stonks schedule runs --job ingest_prices --limit 5
   uv run stonks schedule next
   ```

2. The tick rows. Over HTTP: `GET /api/ticks` and `GET /api/ticks/{id}` (the MCP tools `list_ticks` and `get_tick` read the same). On the server, read the state DB directly:

   ```sql
   SELECT id, started_at, finished_at, status, summary_json
   FROM tick_runs ORDER BY started_at DESC LIMIT 5;
   ```

   `summary_json` holds `error` and `error_type` for a failed tick, and the owner (host and process) for a running one.

3. Health and halts:

   ```bash
   uv run stonks health
   uv run stonks halts list
   ```

   `GET /api/health` only says the process is up. `GET /api/health/report` gives every check, without opening or clearing a halt.

4. The logs. Stonks logs are structlog JSON. Look for `tick.error`, `tick.portfolio_failed`, `tick.close_failed`, `tick.backdated_refused`, `tick.broker_outage` and `tick.recovered_interrupted`.

   ```bash
   cd /opt/stonks/deploy
   docker compose logs --since 24h api scheduler | grep '"tick\.'
   ```

   Without Docker, read the file your service or cron writes to (`logs/tick.log` in the cron example of [operations.md](../operations.md#without-the-scheduler)).

## Fix by cause

| What you see | Cause | Do this |
|---|---|---|
| Row stays `running`, `stuck_ticks` fails | The process died mid-tick. | Restart `stonks serve` (or the `local` scheduler). It closes the row as interrupted. Then run `uv run stonks health` to clear the halt at once. |
| `refusing to trade as_of ...: the portfolio already has a snapshot for ...` | The date is older than the book's latest snapshot. A tick never trades into the past. | Nothing to fix. Use `--dry-run` to inspect a past date. |
| `production universe is empty` | `[production].universe` is unset, or the universe id resolves to no members. | Set the universe, or `uv run stonks universe refresh <id>`. |
| No buys, `freshness:<ticker>` fails, the ingest failed | The bars for the session are missing. | Follow [data-stale.md](data-stale.md). Rerun the price ingest, then the tick. |
| `lake ... is in use` or a DuckDB lock error | A second writer holds the lake (`stonks serve`, or another command). | Run the tick through the server (see Rerun). `stonks tick` hands it to the app itself when `STONKS_CLI_TOKEN` is set. |
| `database or disk is full`, `No space left on device` | The disk filled. | Follow [disk-full.md](disk-full.md) first. |
| `tick.broker_outage`, broker errors in the partial alert | The broker or IB Gateway did not answer. | Follow [broker-outage.md](broker-outage.md). The next tick decides again. |
| A Python error in a strategy or a risk rule | A bug or a bad config value. | Fix it, test with `uv run stonks tick --dry-run`, then rerun. |

## Rerun

Rerun only after the cause is fixed. Use the same `as_of` as the failed tick.

1. Live and broker paper books: reconcile first, so the rerun starts from the broker's real orders and fills.

   ```bash
   uv run stonks live reconcile --portfolio <id>
   uv run stonks reconcile run --portfolio <id> --kind adhoc
   ```

   An order left `unknown` blocks its portfolio until reconciliation finds it. See [stuck-order.md](stuck-order.md).

2. Look before you trade:

   ```bash
   uv run stonks tick --dry-run --as-of <YYYY-MM-DD>
   ```

3. Rerun the tick. Through the scheduler, so the scheduled rules (backend, due bars) apply:

   ```bash
   uv run stonks schedule run-now tick --as-of <YYYY-MM-DD> --reason "<why>"
   ```

   With no scheduler and nothing holding the lake, `uv run stonks tick --as-of <YYYY-MM-DD> --reason "..."` does the same. While `stonks serve` runs, use `run-now` (the `api` backend) or `POST /api/schedule/tick/run-now`. A CLI tick then runs as a job in the app.

4. Confirm: `uv run stonks schedule runs --job tick --limit 3` shows `succeeded`, and `uv run stonks health` passes. A passing health run clears the operational halt.

## Missed days and catch-up

- At start, the scheduler runs missed fires within `catch_up_window_hours` (72) by `[scheduler] catch_up`: `latest` (the default) runs only the newest.
- A day that a later tick already passed cannot be traded afterwards (the backdated rule). Do not try to replay old days by hand. The next tick trades from today's state.
- If the scheduler stopped while an API tick job ran, the job keeps going in the API. Check `GET /api/jobs/{id}` before you rerun.

## Resume safely

- The operational halt clears on the next passing `stonks health` (or the 4-hourly `health` job). Do not clear it by hand while the cause is still there.
- Other halts (`broker_drift`, `runaway`, breaker trips) stay until a person clears them: `uv run stonks halts clear <id> --reason "..."`. A kill switch needs `uv run stonks halts resume <id> --reason "..."` and, over real money, the typed `RESUME TRADING`.
- Auto books that paused on a broker fault stay paused until a person resumes them. Resume only after a clean reconcile.

## What not to do

- Do not edit `tick_runs`, `orders` or `fills` by hand to "unstick" a tick. Restart the process that owns ticks instead.
- Do not place the failed tick's orders by hand. A rerun for the same `as_of` skips what already went out. Manual orders on top would double up.
- Do not rerun for an older `as_of` to fill a gap. It is refused, and the next tick decides afresh.
- Do not delete the `scheduler.lock` file while a scheduler may still run. Two schedulers would fire the same jobs.
