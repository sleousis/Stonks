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
| Deploy, with `refused: the data cannot be saved and put back safely` | Too little room for a snapshot, or an earlier restore stopped half way (section 5). The log line says which. For the room see [disk-full.md](disk-full.md) | Untouched, the old version runs |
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
- **The snapshot was put back**: what the failed version wrote is in `/srv/stonks/data/pre-restore-<time>`. The new version may have run for up to 3 minutes, so look there for orders and ticks before you delete it.
- **`the snapshot could not be put back`**: the data is complete, but as the failed version left it. The old version may not read a newer schema. Fix what the log names (mostly room), then put the snapshot back by hand:

  ```bash
  cd /opt/stonks/deploy
  DEPLOY_DIR=$PWD; . scripts/lib.sh
  stop_writers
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
2. Roll back with data: `./scripts/rollback.sh --with-data <last good tag>`.
3. Restore last night's off-server backup: `./backup/restore.sh`.

Check `https://<domain>/api/health` and the console, then tell the traders what was lost, if anything (ticks and orders after the snapshot or backup time).

## 5. The data folder is not whole

A restore unpacks the snapshot into `/srv/stonks/data/.restore`, moves the old files to `pre-restore-<time>`, then moves the new ones in. It deletes nothing. When the server stops in the middle, the next `deploy.sh`, `rollback.sh`, `restore.sh` or nightly backup clears that up before it starts anything, so run one of them. **Do not start the app by hand before that.** It would make new, empty stores.

If the script says it could not, a file is there twice: `.restore/old/state.sqlite` is your data and `state.sqlite` was made after the crash, for example. Move the one you do not want out of the data folder, then run the script again:

```bash
sudo ls -la /srv/stonks/data /srv/stonks/data/.restore /srv/stonks/data/.restore/*
sudo mv /srv/stonks/data/state.sqlite /srv/stonks/state.sqlite.after-crash
```

## 6. After the incident

- Note the cause and fix in the release notes of the fixing version.
- If a migration caused it, add a test that runs the migration on a copy of real data.
- Run `./backup/restore-test.sh` if you restored anything, to confirm backups still work.
