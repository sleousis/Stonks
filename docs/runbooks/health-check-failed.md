# Runbook: a health check failed

Use this when a "stonks health check failed" alert names a check that has no runbook of its own: the scheduler, the server clock, notifications or the lake file. Checks with their own runbook link it in the alert.

Every health alert says three things: what broke, what Stonks already did, and the runbook to open. "Trading is stopped for everyone" means the operational halt is open. It lifts by itself when the checks pass again.

## First steps

1. Open **System > Overview** in the console. It shows each check with a plain sentence and when the report was made.
2. Run `uv run stonks health` on the server. It prints the same checks with their details.
3. Fix the check below, then press **Run checks now** (admins) or wait for the next health run.

## By check

| Check | What it means | What to do |
| --- | --- | --- |
| `scheduler_heartbeat`, `outside_watch` | No scheduler is running, so no job fires. | Start the app or the scheduler (`stonks schedule run`). See [../operations.md](../operations.md). |
| `missed_fires` | A scheduled run started late or not at all. | Open **Schedule**, run the job by hand, then look at why the machine was busy or asleep. |
| `clock` | The server clock is more than 2 seconds off a time server. | Turn on time sync on the machine (on Windows: Settings > Time > Sync now. On Linux: `timedatectl set-ntp true`). Scheduled runs depend on the clock. |
| `lake_open` | DuckDB cannot open the lake file. Trading is stopped. | Check that no other process writes the lake, and that the disk is there. See [switch-lake.md](switch-lake.md) and [restore.md](restore.md). |
| `notification_backlog`, `notification_worker` | Alerts are waiting and no worker sends them. | Restart the app. Check each channel in your notification settings. |
| `disk_encryption` | A disk that holds the data is not encrypted, or its encryption is paused. Only admins see this. | Turn on BitLocker or device encryption in the Windows settings, and keep the recovery key somewhere other than the PC. |
| `lab_queue` | Lab jobs wait with no worker. | Start a lab worker or cancel the waiting jobs on **Lab**. |
| `var_violations` | The risk model misjudged losses more often than expected. | Review the portfolio's risk settings. Nothing was stopped. |
| `key_locations` | Nobody confirmed where the keys are kept. | Record it from the backups section on **Schedule**. |
| `deputy_practice` | The deputy never practised stopping a paper portfolio, or not in the last year. | Ask for a practice stop on **Schedule**. Nothing was stopped. |

## When it is fixed

The next health run sends one "recovered" message and lifts the operational halt if it was open. No step is needed to clear the alert.
