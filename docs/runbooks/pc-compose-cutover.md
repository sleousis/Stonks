# Runbook: move the PC app into Compose

Use this once, to move the owner's PC from the native app (`stonks serve` from the `Stonks app` task, data in `C:\Git\Stonks\data\eodhd`) into Compose in the WSL distro `stonks` (data in `/srv/stonks/data`). Background: [../deploy.md](../deploy.md#home-pc-with-compose). Going back: [pc-compose-rollback.md](pc-compose-rollback.md).

Owner decisions (CTR1, 2026-12-07):

- Not before **Saturday 2026-12-19**, on a weekend with no market open and no lab run.
- The owner approves one read of `C:\Git\Stonks\data` for the rehearsal and one for the cutover. No other step reads it.
- The native folder stays frozen, untouched, for **14 days** after the cutover, with the disabled task and `run-app.ps1`.

## Before you start

Every box must be ticked. If one is not, stop: the native app keeps running.

- [ ] The signal drain is merged: `docker stop` drains the app instead of cutting it off.
- [ ] Secrets come from files (`*_FILE`), and the inspect test is green.
- [ ] The path normaliser for Windows paths in old rows is merged.
- [ ] The native launcher refuses to start while `control\retired-native` exists, and the deployer can be paused. With the deployer's launcher (`deploy/pc/run-app.ps1`) the marker lives in the deploy home, `%LOCALAPPDATA%\StonksDeploy\control\retired-native`, and `runner = "compose"` in `deploy.toml` has the same effect.
- [ ] The engine is set up: distro `stonks`, docker-ce, NVIDIA toolkit, time sync, keep-alive task, `.wslconfig` from `deploy/pc/wslconfig.example`.
- [ ] The rehearsal below passed within the last 7 days, on the same image sha the native app runs.
- [ ] A verified backup from today exists (`stonks backup verify`).
- [ ] 8 GB of RAM is free, and the heavy lock (`tools/lock.py`) is yours for the copy.

## Rehearsal (copied data, project `stonks-rehearsal`)

A dress rehearsal on a copy. It never touches the live app's port, task or data.

1. Copy the latest verified backup and then `bars/` (pass 1 below) into `/srv/stonks-rehearsal/data`. Run the copy under the heavy lock, at below-normal priority, outside 22:30 to 23:00 and outside market hours.
2. Use a rehearsal `.env` with no real secrets, a fresh `STONKS_SECRET_KEYS`, `STONKS_BACKFILL_IN_APP=false`, and port 8021: `docker compose -p stonks-rehearsal ...` with `STONKS_DATA_PATH=/srv/stonks-rehearsal/data`.
3. `docker compose -p stonks-rehearsal run --rm migrate` finishes within 60 s.
4. Check, and write the numbers down:
   - `docker stop` drains, and a fake job resumes with no new `crashes` rows.
   - Lake scans and a lab run are no slower than native.
   - The api's memory peak (`docker stats`). Set `STONKS_API_MEMORY` to the peak plus 25 %.
   - Path check: no path column with `\` or `:` that the normaliser does not resolve. Every active strategy's artifacts open.
   - Case check: no two names under `bars/` that differ only in case.
   - Bar counts: `stonks db info` on the copy matches native.
   - The api reaches native Ollama on `127.0.0.1:11434`.
   - `docker compose exec api date` shows Berlin time (CET or CEST), and `127.0.0.1:8001` answers from Windows (mirrored networking).
   - A restic restore into a scratch folder works.
   - How long passes 1 and 2 took.
5. Clean up that project only: `docker compose -p stonks-rehearsal down -v`.

## Cutover

Times are for planning: pass 1 copies for 2 to 4 hours while the app serves; the app is then down for about 30 to 45 minutes.

1. Pause the deployer through its inbox (`pause`). Create `C:\Git\Stonks\data\control\hold`.
2. Pause the backfill and ingest jobs: `uv run stonks ingest backfill pause --server http://127.0.0.1:8001`.
3. **Pass 1, warm.** Write down the start time. Pack `bars/` into one tar on `E:` with Windows `tar.exe`, leaving out `backups/` (its hard links would become full copies). Unpack it into `/srv/stonks/data/bars`. Never copy millions of files one by one over `/mnt/c`.
4. Take `stonks db info` from the native app (row and bar counts) and keep it.
5. Drain the native app and wait for `drained`.
6. Disable whatever starts the native app, the `Stonks app` task or the WinSW service (do not delete it). Create `C:\Git\Stonks\data\control\retired-native`.
7. Let the drained app exit. Wait until its process tree is gone and port 8001 is free.
8. Confirm no `running` rows in `ingest_runs`, `jobs` and the ticks table.
9. **Pass 2.** Tar the `bars/` files changed after (pass 1 start minus 1 hour) and unpack them over the ext4 copy.
10. Copy these together: `lake.duckdb` and `lake.duckdb.wal` if present, `state.sqlite` with `-wal` and `-shm` if present, and `artifacts/`. Copying the main file alone loses committed data.
11. Copy the latest verified backup into `/srv/stonks/data/backups` as the first restore point.
12. `sudo mkdir -p /srv/stonks/data/tmp && sudo chown -R 10001:10001 /srv/stonks/data`, then a write probe as uid 10001.
13. Verify:
    - a manifest compare of `bars/` (path, size, mtime) on both sides;
    - both databases open read only in the image (same DuckDB), `PRAGMA integrity_check` is `ok`;
    - row and bar counts match step 4;
    - the path column check from the rehearsal.
14. `docker compose run --rm migrate`. Same sha as native, so it applies nothing.
15. `docker compose up -d --wait api` on `127.0.0.1:8001`, same sha. Tailscale serve and Gatus need no change. The Docker subnet is already in `STONKS_API_TRUSTED_PROXIES`.
16. Check: ready probe, a tick dry run, the console, the chat, Gatus all green, and Telegram answers a message once, not twice.
17. Release the drain (`drain/release`).
18. Resume the backfill only after the first container tick passes.
19. Install the timers: `sudo deploy/pc/install-timers.sh <user>`.

## The next 24 hours

- Watch the status page and the alerts. One full day with no alert.
- Then set `runner = "compose"` in `deploy.toml`, unpause the deployer, and let one deploy run end to end.
- Keep `C:\Git\Stonks\data`, the disabled task and `run-app.ps1` untouched for 14 days.

## If something fails

- Before step 6: delete `control\hold`, resume the backfill. The native app never stopped.
- Steps 6 to 16, or within the first hour: follow "First hour" in [pc-compose-rollback.md](pc-compose-rollback.md).
