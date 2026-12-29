# Runbook: kill switch and drills

Use this to stop trading now, and to prove the kill switch works: monthly during paper trading, quarterly in live, and before every stage promotion.

```mermaid
flowchart LR
  A[place a tiny far limit] --> B[engage global kill]
  B --> C[gates place nothing]
  B --> D[working order cancelled at broker]
  D --> E[global cancel]
  C & E --> F[resume]
```

## Stop trading now

```bash
uv run stonks halts kill --scope global --reason "what happened"
```

- `--scope portfolio --portfolio <id>` stops one portfolio, `--scope user --user <email>` all of one person's.
- By default it stops every order and cancels the working ones at the broker. `--buys-only` stops only buys and leaves sells and exits alone.
- If Stonks does not answer, stop at the broker: [broker-outage.md](broker-outage.md#when-stonks-itself-is-down).
- Engage again to retry a cancel that failed.
- Every route is cancelled at the same time: the system broker of the default portfolio, and each portfolio's own broker connection. A route that has not answered after 30 seconds is left to the `halt_cancels` job, which tries it again every few minutes. The others never wait for it.
- At IBKR it works while a tick runs (the API has its own client id). A stop-all kill that covers every portfolio of the gateway then uses IBKR's global cancel. A buys-only kill cannot cancel the running tick's orders: engage it again when the tick is done. See [deploy/ibkr/README.md](../../deploy/ibkr/README.md#client-ids-and-the-master-client).
- Turn it off with `uv run stonks halts resume <halt-id> --reason "..."`. It asks you to type `RESUME TRADING` when the switch covers real money; a paper-only resume needs the reason alone.

## Drill 1: the dry run

```bash
uv run stonks halts drill
```

It runs on a scratch state DB in a temporary folder with the simulated broker. No real order is sent and the drill never touches production data. It:

1. places one buy of 1 share with a limit at half the reference price, so it cannot fill,
2. engages the global kill switch in stop-all mode through the same service the API uses, and fails when the cancels take more than 5 seconds to go out,
3. checks the trade gates now place nothing,
4. checks the broker reports the order cancelled within 10 seconds (`--timeout`) and the ledger shows it cancelled,
5. sends the broker's global cancel,
6. clears the scratch halt.

Every step prints `ok` or `failed`. The command exits 1 when a step fails. `--json-out drill.json` also writes the report to a file.

Each run, passed or failed, is then recorded in the real state DB, in the `kill_switch_drills` table: when it ran, who ran it, whether it passed, and the full report. Nothing else in production changes.

- By default the record counts for every portfolio, because the drill tests the global kill switch.
- `--portfolio <id>` records it for one portfolio only. The portfolio must exist, or the command stops before the drill runs.
- `--no-record` skips the record.

The `live_small` and `live_scale` stage gates need a passing drill from the last 30 days. Set the window with `drill_max_age_days` under `[production.live.stages]`. Only the latest drill counts. Without a recent passing drill, or when the latest drill failed, the gate is blocked and its message says to run `stonks halts drill`.

## Drill 1b: several routes at once

```bash
uv run stonks halts drill --routes 3 [--silent-route]
```

The same dry run over three or more simulated routes. Each route gets its own scratch portfolio and one far limit, then one global stop cancels them all. The table shows, per route, how many seconds its cancel took. `--silent-route` makes the last route take the cancel and never answer: its line passes when its order is queued for the retry job within the 30 second limit, and the others still cancel at once. The run is recorded like the dry run.

## Drill 2: against the IBKR paper account

Only against a paper account. The account id must start with `DU`.

1. Run the live contract tests. They place a far limit at the paper account, find it by order reference and cancel it, and check a reconnect:

   ```bash
   STONKS_RUN_LIVE_TESTS=1 STONKS_IBKR_HOST=<host> STONKS_IBKR_PORT=4004 \
   STONKS_IBKR_ACCOUNT=DU1234567 uv run pytest tests/integration/live/test_ibkr_live.py -m live
   ```

   They stop at once if the gateway manages any account that is not `DU`.
2. With the paper portfolio holding a working order (after a tick, before the open), engage its kill switch:

   ```bash
   uv run stonks halts kill --scope portfolio --portfolio <paper-portfolio> --reason "drill"
   ```

3. Check in TWS that IBKR shows the order `Cancelled` within 10 seconds, and in `stonks orders list --portfolio <paper-portfolio>` that the ledger agrees.
4. Resume with `stonks halts resume <halt-id> --reason "drill done"`.

## If a drill fails

Do not promote. Read the failed step:

- `place_working_order`: the limit crossed. Use a higher `--price`.
- `new_orders_blocked`: a gate is missing. Check `stonks halts list` and the tick logs.
- `working_order_cancelled`: the broker did not confirm the cancel in time. See [stuck-order.md](stuck-order.md).
