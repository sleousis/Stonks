# Runbook: disk full

Use this when the `disk_space` health check fails (under 15% or under 20 GB free on the data disk, unless an admin [changed the floor](#change-the-floor)), `check-host.sh` alerts "disk ... % used", a backup fails with "not enough free space for a backup", or a tick, ingest or backfill fails with `database or disk is full`, `No space left on device` or a DuckDB IO error.

```mermaid
flowchart TD
  A[disk alert or write error] --> B[measure: df and du]
  B --> C[free space safely:<br/>logs, docker, backup prune]
  C --> D{enough room?<br/>under 70 %}
  D -->|no| E[move verified backups off the disk,<br/>or grow the volume]
  D -->|yes| F[check the stores]
  E --> F
  F --> G[rerun failed jobs,<br/>reconcile live books]
  G --> H[stonks health]
```

## What fills the disk

Everything lives in the data folder (`STONKS_DATA_DIR`, `/data` in the containers, `STONKS_DATA_PATH` or `/srv/stonks/data` on the host) unless the config moves it.

| Path | What it is | Grows with | Safe to clean? |
|---|---|---|---|
| `lake.duckdb` (and `lake.duckdb.wal`) | The lake. | Every ingest. The backfill adds the most. | No. Data. |
| `bars/` | Parquet bars (when `bars_backend` is `parquet`). | Intraday bars grow much faster than daily ones. | No. Data. |
| `state.sqlite` (and `-wal`, `-shm`) | Orders, fills, snapshots, users. | Slowly. | No. Data. |
| `artifacts/` | Strategy bundles. | Each registered strategy and model version. | No. |
| `backups/` (or `[backup].dir`) | Local backups, each a full copy of the lake and state. Parquet bars are hard links. | Retention keeps up to 7 daily, 4 weekly and 12 monthly backups. | Yes, with `stonks backup prune` or a tighter retention. |
| `backups/offsite/work/` (or `[backup.offsite] work_dir`) | The sealed copy of a backup on its way off the machine, and a restore drill at work. Each takes about as much room as one backup, a drill from the bucket twice that. | Empty between runs. Both ask for the room first and refuse to start without it. | Folders older than a day go by themselves at the next push or drill. `stonks-kept-...` is a drill somebody asked to keep: yes, once you no longer need it. |
| `pre-restore-<time>/`, `*.pre-restore-<time>` | The data a restore replaced, a full copy. | One for each restore, also when a failed deploy puts its snapshot back. | Yes, once the restored data is right and nothing in the old copy is missed. |
| `../snapshots/` (next to the data folder) | A server deploy's snapshots, `pre-<tag>-<time>.tar.gz`, and the safety copies `before-...` of a rollback or restore. | The last 5 `pre-` ones are kept. The `before-` ones stay. | Yes, the older ones. Keep the newest `pre-` one: a rollback with data needs it. |
| `lab_snapshots/` | Read-only lake copies for lab workers. | The newest two are kept. | Stonks prunes them. Leave them alone. |
| `lab_tmp/` | Lab worker pool files (Compose sets `TMPDIR` there). | Large lab runs. | Only while no lab worker runs. |
| `reports/`, `engine/`, `broker_journal/` | The daily report, engine control files, the IBKR event journal. | Slowly. | No. |
| Container logs | Docker JSON logs. | Capped at 10 x 50 MB per container by Compose. | Docker rotates them. |
| `~/stonks-cron.log` | Host cron output. | Trimmed to 5000 lines every Sunday. | Yes. |
| Your own log files | Output a service, cron line or scheduled task appends to, such as a long backfill's log. | A full backfill log can reach 1 GB. | Yes, rotate them (below). |

## What Stonks does by itself

The job at work fails with "The disk is full" and what to do next. Both stores stay readable. An update stops at the first write the disk refuses. A job or scheduled run whose last write was refused too is closed as soon as there is room, so nothing stays marked as running.

## Confirm

1. Which disk and how full:

   ```bash
   df -h / /srv/stonks/data
   sudo du -xh --max-depth=1 /srv/stonks/data | sort -h
   docker system df
   ```

   On Windows: `Get-PSDrive -PSProvider FileSystem`, then the folder sizes in Explorer or `du` from Git Bash.

2. What failed while the disk was full:

   ```bash
   uv run stonks schedule runs --limit 30
   uv run stonks health
   uv run stonks halts list
   uv run stonks backup list
   ```

   A failed `backup` run means the newest backup may be older than you think.

3. The logs: `docker compose logs --since 24h api scheduler | grep -i "disk\|space\|full"`.

## Free space, safest first

Free a little room first. SQLite and DuckDB need some space just to roll back or checkpoint cleanly.

1. **Rotate big log files.** Keep the tail, compress the rest, then empty the live file in place, so the writing process keeps its handle:

   ```bash
   tail -n 100000 backfill.log > backfill.log.tail
   gzip -c backfill.log > backfill.log.$(date +%F).gz
   : > backfill.log
   ```

   Check the `.gz` is there before you empty the file. Delete old `.gz` files only once you no longer need them. Container logs need nothing: Compose caps them.

2. **Docker leftovers.** `docker image prune` drops dangling images. `docker builder prune` drops the build cache. The monthly cron line already removes images unused for 90 days. Never run `docker volume prune`: the `data` volume is your data.

3. **Prune backups by the retention policy:**

   ```bash
   uv run stonks backup prune
   ```

   It deletes only the backups the retention no longer keeps. The newest backup always stays.

4. **Tighten the retention** if backups still take most of the disk. Set fewer copies in the config, then prune again:

   ```toml
   [backup.retention]
   daily = 3
   weekly = 2
   monthly = 3
   ```

   Do this only when off-server copies run (restic, [deploy.md](../deploy.md#6-backups)). A backup on the same disk is not a backup.

5. **Move backups to another disk** instead of deleting them. Point `[backup].dir` (or `--dest`) at the new place for new backups. Before you remove any old copy from this disk, check the copy you moved:

   ```bash
   uv run stonks backup verify <backup-id> --dest /mnt/other/backups
   ```

6. **Lab temp files.** With no lab worker and no lab run going, files left in `lab_tmp/` by a crashed run can go. Stop the `lab-worker` service first.

7. **Grow the volume** when the data itself is the size. Keep it under 70 % full, since backups and lab snapshots need room. A server deploy also wants twice the size of the data free (without `backups/`), and refuses to start without it. On the cloud VM, raise `volume_size_gb` (or resize in the provider console), then `sudo resize2fs /dev/disk/by-label/stonks-data`. See [deploy.md](../deploy.md).

## Change the floor

On a big disk 15% can be more room than you need. An admin can lower the floor in System, Settings, Data plan and disk, or in the shell:

```bash
uv run stonks settings set production.health.min_free_disk_pct 5 --reason "big disk, 5% is enough"
uv run stonks settings set production.health.min_free_disk_gb 20 --reason "keep 20 GB"
```

- The percent goes from 1 to 50, the gigabytes from 5 up. The disk must stay above both.
- It applies within seconds, without a restart: the health check and a running backfill read the new value.
- A backfill that already paused stays paused. Resume it: `uv run stonks ingest backfill resume --reason "lower floor"`.
- `uv run stonks settings reset production.health.min_free_disk_pct --reason "..."` goes back to the config file.

Lowering the floor frees no space. Keep enough room for a backup of the lake.

## Pause while you work

- If the next tick may run before the disk has room, stop new buys everywhere: `uv run stonks halts kill --scope global --buys-only --reason "disk full"`. The halt row needs a little space in the state DB, so free some room first.
- The backfill pauses itself below the same floor and says so in its status. It stays paused until you resume it: `uv run stonks ingest backfill resume --reason "disk freed"`. A standalone `run` stops, and the next `run` continues from there.
- Pause any other large ingest until there is room.

## Check the stores and resume

1. Check the stores open and their counts look right:

   ```bash
   uv run stonks db info
   ```

   A store that will not open, or counts that dropped, means damage. Stop here and follow [restore.md](restore.md).

2. Take a fresh backup and verify it, so a good copy exists after the incident:

   ```bash
   uv run stonks backup backup
   uv run stonks backup verify <backup-id>
   ```

   The lake must not be held by another writer. Stop `stonks serve` for it, or run the scheduler's `backup` job: `uv run stonks schedule run-now backup --reason "<why>"`.

3. Rerun what failed. A failed scheduled run is never retried by itself:
   - Ingest: `uv run stonks schedule run-now ingest_prices --reason "<why>"`, or see [data-stale.md](data-stale.md).
   - Tick: follow [tick-failed.md](tick-failed.md). Reconcile live books first with `uv run stonks live reconcile --portfolio <id>`.
   - Backfill: `uv run stonks ingest backfill failed` lists what failed. Then `uv run stonks ingest backfill retry --reason "disk freed"`, and `resume` (or `run`).

4. Run `uv run stonks health`. It clears the operational halt once data is fresh and no run is stuck. Resume a kill switch you engaged with `uv run stonks halts resume <id> --reason "disk freed"` and, over real money, the typed `RESUME TRADING`.

## What not to do

- Never delete `lake.duckdb`, `state.sqlite`, their `.wal`, `-wal` or `-shm` files, `bars/`, or `artifacts/`. The WAL files hold committed data that is not yet in the main file.
- Never delete data or source to make room without a verified backup of it somewhere else.
- Never `rm -rf` the data folder or a folder inside it. Junctions and symlinks can lead into live data.
- Never delete the newest backup, and never delete backups by hand while `stonks backup prune` can do it by the policy.
- Never run `docker volume prune` or `docker system prune --volumes`.
- Do not restart services again and again while the disk is still full. Each failed start can leave another half-written file.
