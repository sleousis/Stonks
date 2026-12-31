# Runbook: deploy failed

**Signal:** the Deploy workflow is red, or chat shows `deploy of vX failed ... rolling back` or `rollback ... is NOT healthy`.

```mermaid
flowchart TD
  A[Deploy red] --> B{Alert says<br/>'rolled back to vPREV'?}
  B -- yes --> C[Service is up on the old tag.<br/>Find the cause, fix, release again]
  B -- no --> D{Which step failed?}
  D -- before deploy.sh<br/>SSH / tailnet / login --> E[Server untouched.<br/>Fix access, re-run]
  D -- 'rollback NOT healthy' --> F[Service is down.<br/>Manual recovery below]
```

## 1. Find out where it stopped

Open the failed run in **Actions > Deploy**.

| Failing step | Meaning | Server state |
|--------------|---------|--------------|
| Check the tag | Tag is malformed | Untouched |
| Is a server configured? (gate job) | Manual run without the `DEPLOY_HOST` secret. A run after a release skips instead and stays green | Untouched |
| Join the tailnet / Set up SSH / Copy deploy files | Access problem: expired OAuth client, wrong key, changed host key | Untouched |
| Log the server in to GHCR | Image registry access | Untouched |
| Deploy, with `refused: ... did not start` (exit 4) | Approved tickets are in their submit window, a trading run is due, the intraday engine runs, or the app did not answer. Run it again later, or with an override reason | Untouched, the old version runs |
| Deploy, with `refused: the data cannot be saved and put back safely` | Too little room for a snapshot, or an earlier restore was cut short and could not be cleared up (section 5). The log line says which. For the room see [disk-full.md](disk-full.md) | Untouched, the old version runs |
| Deploy | `deploy.sh` failed; read its log lines | Rolled back, or down (see the alert) |
| Check the public health endpoint | Server runs, but reports another version or is unreachable from outside | Running |

## 2. Access problems

- `Host key verification failed`: the server was rebuilt. Refresh `DEPLOY_KNOWN_HOSTS` with `ssh-keyscan <host>` from a trusted machine.
- `Permission denied (publickey)`: `DEPLOY_SSH_KEY` does not match `~deploy/.ssh/authorized_keys`.
- Tailscale step fails: the OAuth client was revoked or lacks `tag:ci`. See `deploy/tailscale/README.md`.
- `pull access denied` / `manifest unknown`: the Release run did not push that tag. Check the Release run, or deploy a tag that exists (`docker manifest inspect ghcr.io/<owner>/<repo>:<tag>`).

Fix, then **Re-run failed jobs**.

## 3. deploy.sh rolled back (service is up)

On the server:

```bash
cd /opt/stonks/deploy
cat .deployed-tag                              # still the old tag
docker compose logs --since 30m api scheduler | tail -n 200
```

Typical causes: a migration error in `stonks db init`, a missing new setting in `.env`, the API not starting (import error, bad config). Fix it in code or `.env`, cut a new patch release. Do not retry the same tag unless the cause was on the server (for example `.env`).

- **The snapshot failed** (disk full, for example): nothing had touched the data, so the old version simply starts again. Free some room and deploy again.
- **The snapshot was put back**: what the failed version wrote is in `/srv/stonks/data/pre-restore-<time>`. The new version may have run for up to 3 minutes, so look there for orders and ticks before you delete it. Everybody signs in again, and portfolios at a broker stay halted until a reconcile passes ([operations.md](../operations.md#what-a-restore-does-to-the-restored-data)).
- **`the snapshot could not be put back`**: the data is complete, but as the failed version left it. The old version may not read a newer schema. Fix what the log names (mostly room, or a version that could not make the restored state safe to start on), then put the snapshot back by hand:

  ```bash
  cd /opt/stonks/deploy
  DEPLOY_DIR=$PWD; . scripts/lib.sh
  stop_writers
  env_set STONKS_IMAGE_TAG "$(cat .deployed-tag)"     # the version that ran before
  snapshot_restore pre-<failed tag>-<time>.tar.gz && docker compose up -d
  ```

## 4. Rollback is not healthy (service is down)

```bash
cd /opt/stonks/deploy
docker compose ps
docker compose logs --tail 100 api
df -h / /srv/stonks                            # disk full?
ls -lt /srv/stonks/snapshots | head            # snapshots available
```

Then, in order, stop at the first that works:

`rollback.sh` refuses while a running app does not answer. Add `--override "the app hangs"` then.

1. Free disk if full (`docker image prune -af --filter until=720h`, old snapshots), then `docker compose up -d`.
2. Roll back with data: `./scripts/rollback.sh --with-data <last good tag>`. It puts back the data from before the tag in `.deployed-tag` was deployed, which can be weeks old. The newer data stays in `pre-restore-<time>`. Everybody signs in again, and portfolios at a broker stay halted until a reconcile passes.
3. Restore last night's off-server backup: `./backup/restore.sh`.

Check `https://<domain>/api/health` and the console, then tell the traders what was lost, if anything (ticks and orders after the snapshot or backup time).

## 5. A restore was cut short

A restore unpacks the snapshot into `/srv/stonks/data/.restore`, makes its state DB safe to start on, moves the old files to `pre-restore-<time>`, then moves the new ones in. It deletes no data. When the server stops in the middle, the app stays down. **Do not start it by hand.** It would make new, empty stores, or run the version that failed.

The nightly backup starts nothing and copies nothing while `.restore` is there, and sends an error every night. Run `deploy.sh`, `rollback.sh` or `restore.sh` to go on. Each of them clears the restore up first, and the alert says how it ended:

- **`is complete now`**: the data is the snapshot's. What it replaced is in `pre-restore-<time>`.
- **`the snapshot was NOT put back`**: the data is what it was before the restore. After a failed deploy, that is what the failed version left. The script goes on with it. To go back to the snapshot instead, use the commands for `the snapshot could not be put back` in section 3.
- **`could not be cleared up`**: the app was started after the crash. Nothing was moved, and the log names every file `in the way`. Stop the app, move **all** of them out of the data folder, then run the script again:

  ```bash
  cd /opt/stonks/deploy
  docker compose stop
  sudo ls -la /srv/stonks/data /srv/stonks/data/.restore /srv/stonks/data/.restore/*
  sudo mkdir -p /srv/stonks/after-crash
  sudo mv /srv/stonks/data/state.sqlite /srv/stonks/data/state.sqlite-wal \
    /srv/stonks/data/state.sqlite-shm /srv/stonks/after-crash/
  ```

Always move a store together with its side files: `state.sqlite` with `-wal` and `-shm`, `lake.duckdb` with `.wal`. A side file that stays behind is replayed over the next store in its place and destroys it, so the script refuses until all are gone. Look in `after-crash/` for orders before you delete it.

When the log says `was used without .restore/...`, the store went on after the crash without its last changes. To keep the store as it is, move the side file the log names to `after-crash/`. To go back to the snapshot, move that side file and the store away, then use the commands in section 3. They clear up the rest first.

## 6. After the incident

- Note the cause and fix in the release notes of the fixing version.
- If a migration caused it, add a test that runs the migration on a copy of real data.
- Run `./backup/restore-test.sh` if you restored anything, to confirm backups still work.

## 7. On the home PC: "Updates have stopped"

The deployer writes `state.json` in its deploy home all the time. The warning means it stopped. Stonks itself keeps running, only updates do not go in.

1. Run `stonks-deploy status`: the first line says when it last reported.
2. Read the end of `logs\supervisor.log` and `logs\deployer.log`. Exit code 5 means the deployer hung and ended itself, and it was started again.
3. When no deployer runs, start the task `Stonks deployer`. It goes on from its journal. See [deploy.md](../deploy.md#automatic-deploys-on-the-home-pc).
