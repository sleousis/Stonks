# Auto deploy to the home PC

Design for continuous deploy of `main` to the owner's PC. The owner asked: "a CI/CD so that the app running on the PC automatically updates when a new PR gets merged on main, automatically and immediately."

Status: design. Requirements: [ops.md](../requirements/ops.md) section 9 (`REQ-OPS-CD-1` to `REQ-OPS-CD-62`). The graceful drain that every deploy and restart uses is section 12. Build lanes are in section 13.

Owner rule (2026-12-06), the bar for all of it: deployment is safe and **nothing running is lost**. A restart waits for work to reach a safe point, keeps what was asked for meanwhile, and resumes it after. It never kills the app unless an admin presses Force.

## 1. Where we start

- The app runs from the dev checkout `C:\Git\Stonks` (branch `feat/roadmap`, which agents also edit) through the hidden scheduled task `Stonks app` (current user, Interactive, Limited) and `data\run-app.ps1`, on `127.0.0.1:8001`.
- Data: `STONKS_DATA_DIR=C:\Git\Stonks\data\eodhd`. Secrets: `C:\Git\Stonks\.env`. `tailscale serve` maps the tailnet name to `127.0.0.1:8001`.
- A restart takes 20 s to minutes. Startup must serve within 60 s (P49).
- The repository is **public**. Required checks on `main` are `test`, `ui` and `e2e` (branch protection, `strict: false`).
- On `main`, CI takes 8 to 14 minutes after a merge (measured 2026-12-06: CI 8 to 14 min, E2E 6 min). E2E uses `cancel-in-progress: true` for `main` too, so in a burst the older commits' E2E runs are cancelled and only the newest finishes.
- The PC ran out of memory on 2026-12-06 when many test runs overlapped. Heavy jobs share the lock folder `%TEMP%\stonks-heavy.lock`.

Today every agent edit in the dev checkout can change the running app (a `uv sync`, a branch switch, a half-written file). The deploy also fixes that.

## 2. Options

| | (a) Pull deployer on the PC | (b) Self-hosted GitHub runner | (c) Webhook through Tailscale Funnel |
|---|---|---|---|
| How it learns of a merge | `git ls-remote` every 30 s, then the checks API | GitHub pushes a job to the runner | GitHub posts to a public URL |
| Inbound exposure | none | none (runner polls), but GitHub code runs on the PC | a public HTTPS endpoint on the PC |
| Who can run code on the PC | only commits on `main`, after review and green checks | any workflow GitHub routes to the runner; on a public repo a fork PR or a workflow edit in a PR can target it | anyone who can forge or replay a request, if the signature check has a bug |
| Secrets needed | none (optional read-only token) | runner registration token, repo admin to set up | webhook secret, Funnel |
| Fits our rules | yes | GitHub advises against self-hosted runners on public repos | `docs/deploy.md` says never use Funnel for Stonks |
| Works with the app down | yes | yes | yes |
| Latency after green checks | up to 30 s | seconds | seconds |
| Moving parts | one Python process and one task | runner service, labels, environment rules, workflow | Funnel, a listener, signature checks, plus a deployer anyway |

**Recommendation: (a), the pull deployer.** Security on a public repo comes first:

1. Nothing from GitHub can make the PC run code except a commit already on `main` with green required checks. A fork PR, a new workflow file or a stolen GitHub token cannot reach the PC.
2. No inbound path and no Funnel. The tailnet stays the only way in.
3. It needs no write token and no repo admin. The repo data it reads is public.
4. 30 s polling costs nothing that matters next to 8 to 14 minutes of CI. The checks are the real wait, in every option.

(b) could be made safer (an `environment` with required reviewers, `on: push` to `main` only, a runner group restricted to one workflow), but one mistake in a future workflow file opens the PC, and the runner would still need the same deployer logic for drain, rollback and the gates. (c) puts a public listener on a trading machine and still needs the deployer.

## 3. What "immediately" means

Merging does not make a commit safe to run: `strict: false` means `main` after the merge was never tested as a whole, and the latest `main` (1f875cc5) failed CI today. So the deploy waits for the required checks **on the main commit itself**.

| Moment | Target |
|---|---|
| Merge | Deploys view shows "Merged, waiting for checks" within 60 s (CD-3) |
| Checks green on main | Deploy starts within 60 s, or the deferral reason is shown (CD-3) |
| Deploy start to new app serving | Build and rehearsal while the old app serves, then downtime of the swap only: stop, start, under 90 s for a normal start (CD-19) |

Typical merge to running: 10 to 16 minutes, almost all of it CI. This is said in the owner's summary, and the DORA lead time on the Deploys view measures it (CD-38).

## 4. The picture

```mermaid
flowchart LR
  GH[(GitHub main<br/>public)] -- "git ls-remote 30 s<br/>checks API" --> D
  subgraph PC[Owner PC, user session, hidden]
    S[supervisor.ps1<br/>task 'Stonks deployer'] --> D[deployer<br/>python -m stonks.autodeploy]
    D -- build --> R1[releases\new sha]
    D -- pointer + task --> APP
    APP[task 'Stonks app'<br/>releases\current sha<br/>127.0.0.1:8001]
    D -- "readiness, drain, backup,<br/>notices (deploy token)" --> APP
    APP -- "control inbox<br/>history, state (files)" --> H[(deploy home<br/>%LOCALAPPDATA%\StonksDeploy)]
    D --- H
    APP --> DATA[(C:\Git\Stonks\data\eodhd)]
  end
  TS[tailscale serve] --> APP
  D -. "Telegram when the app is down" .-> TG[Admins]
  APP -- "Telegram and push" --> TG
```

## 5. Folders

```
%LOCALAPPDATA%\StonksDeploy\           deploy home (no junctions or symlinks, CD-37)
  deploy.toml                           repo URL, required checks, env_file, data_dir, port, limits
  mirror.git\                           bare clone the deployer fetches into
  releases\<sha>\                       one per built commit: source, .venv, web\dist, RELEASE.json
  current.json  previous.json           pointers: {sha, path, migrations: {state: [...], lake: [...]}}
  deployer.json                         which release the deployer itself runs from
  state.json                            phase, target sha, blockers, paused, updated_at
  history.jsonl                         append-only deploy records (CD-25)
  journal.jsonl                         step log of the deploy in progress (crash recovery)
  control\hold                          present while the deployer swaps; the launcher waits (section 12.4)
  control\inbox\*.json                  commands from the console or the CLI
  control\done\*.json                   processed commands with their outcome
  outbox\*.json                         notices not yet delivered
  roster.json                           admin Telegram chats, cached from the app for app-down alerts
  deploy.lock                           {pid, deploy_id, started_at}
  bin\supervisor.ps1  bin\run-app.ps1   copied by install.ps1
  logs\deployer.log
```

- `env_file` points at `C:\Git\Stonks\.env` (one copy of the secrets). `data_dir` points at `C:\Git\Stonks\data\eodhd`. Neither moves (CD-16, CD-36).
- `run-app.ps1` runs `stonks serve` in a loop (section 12.4: exit code 75 means a drained restart; it waits while `control\hold` exists), reads `current.json` on each start, sets the working folder to the release (so `config/default.toml` and `web/dist` come from the release), loads the env file without echoing it, sets `STONKS_DATA_DIR`, runs `stonks db init` and then `stonks serve` from the release `.venv`, logging to `data\eodhd\app.log` as today.
- Pointers are JSON files written by write-then-rename, never junctions: a recursive delete cannot follow them into the data folder.

## 6. One deploy, step by step

```mermaid
stateDiagram-v2
  [*] --> Idle
  Idle --> Waiting: new main head
  Waiting --> Waiting: newer head (superseded)
  Waiting --> Skipped: a required check failed or timed out
  Waiting --> Quiet: all required checks green
  Quiet --> Deferred: paused, busy, low memory, low disk
  Deferred --> Quiet: blocker gone
  Quiet --> Building
  Building --> Aborted: build or rehearsal failed
  Building --> Draining
  Draining --> Deferred: not clear in 10 min (undrain)
  Draining --> BackingUp
  BackingUp --> Aborted: backup failed (undrain)
  BackingUp --> Swapping
  Swapping --> Gate
  Gate --> Deployed: healthy for 2 min
  Gate --> RollingBack: failed, no migration applied
  Gate --> FailedDown: failed after a migration
  RollingBack --> RolledBack: previous release healthy
  RollingBack --> FailedDown: previous release unhealthy
```

1. **Detect.** `git ls-remote origin refs/heads/main` every 30 s. A new head starts the quiet timer (120 s, reset by any newer head). Older pending heads become `superseded` (CD-4).
2. **Gate on checks.** One call to the checks API for the head sha, every 30 s with an ETag, until `test`, `ui` and `e2e` each have a `success` run (CD-2). A failure, a cancel or 60 min without a result marks the head `skipped` with the check name, and the deployer looks for the newest green commit newer than the running one (CD-5). The skipped head stays queued: its checks are read again on later polls, and once a re-run passes it is installed without waiting for another merge.
3. **Runtime change?** If the diff from the running release touches only docs, Markdown outside `src/` and `tests/`, or `.github/`, record `no_runtime_change` and stop (CD-6).
4. **Guards.** Paused, deploy lock, memory, disk at least 10 GB (CD-12, CD-14, CD-31, CD-32). Memory: free memory plus the old app's working set, less `memory_margin_gb` (1 GB), must reach `min_free_memory_gb` (8 GB), because the old app's memory comes back when it exits. Before the build, which runs beside the old app, the memory free now must also cover `build_memory_gb` (3 GB: the console build peaked at 2.45 GB on the PC, plus headroom) plus `memory_floor_gb` (2 GB). Without the first rule a busy app, whose DuckDB cache holds 9 to 11 GB, kept the gate shut on 2026-12-09.
5. **Build** into `releases\<sha>` while the old app serves: `git worktree add --detach` from `mirror.git`, `uv sync --frozen --no-dev`, console build (`npm ci`, `npm run build`) under the shared heavy lock at below-normal priority, write `RELEASE.json` (CD-13, CD-15).
6. **Rehearse** (CD-17): import check, `stonks --version`, pending migrations applied to a scratch copy of the last state backup, then `stonks serve` on a scratch port (8011) with a scratch data folder must answer `/api/health` within 60 s. Then it is stopped.
7. **Readiness** (CD-8, CD-9): `GET /api/deploy/readiness`. Blockers: a trading job running or due within 15 min, an open submit window or approved tickets in one, the intraday engine, a backup or restore, a running lab run or app job. Busy means `deferred` with the blocker named, one notice per blocker, repeated at most every 6 h.
8. **Heads-up and drain** (CD-10, CD-30, section 12): create `control\hold`, banner to signed-in users ("Stonks is updating, back in about a minute"), then `POST /api/ops/drain` with the deploy id, a 10 min deadline and a 15 min expiry. New jobs are held, the scheduler holds new fires, the backfill and checkpoint jobs park, lab runs are waited for. Not `drained` by the deadline: the drain lifts itself, `hold` is removed, the deploy is `deferred` and admins are told what still runs. Nothing is stopped.
9. **Backup** (CD-18): only what the release's migrations can change (none, the state DB, or everything). For a lake migration the slow part comes before step 8: `POST /api/deploy/backup/prepare` links the bar files while the app works, and the readiness is asked again after it. Once drained, `POST /api/deploy/backup` takes and checks the backup. It is the one job a drain lets start, because it runs on the quiet stores. The deployer polls `GET /api/deploy/backup/{id}` and judges it by `progress_at`: 20 min without progress, or 1 h in all, is a failure. A failure undrains and aborts, and no update tries a backup again for 1, 2, 4 ... at most 12 h (`backup_retry.json`), so the next merge does not drain the app for the same failure. Deploy now skips that wait.
10. **Swap** (CD-19, CD-54): `POST /api/ops/drain/exit`; the app shuts down normally with exit code 75. Wait for the process tree to exit and port 8001 to free. Write `previous.json` and then `current.json`, delete `hold`; the launcher loop starts the new release. A process still alive 60 s after the exit request is never killed: the deployer undrains it if it answers, removes `hold`, defers and alerts.
11. **Health gate** (CD-20): `/api/health` 200 within 60 s of `serve` starting (the `db init` time before it is measured separately, limit 10 min), then `GET /api/deploy/readiness` reports the new sha and every migration in the release applied, then 2 minutes with no crash and health still 200.
12. **Done.** `POST /api/ops/drain/release` lets the new app resume what was parked and held (section 12.7, CD-24, CD-58, CD-62); a release that fails the gate never starts that work, so a rollback cannot cut it a second time. The `done` notice lists what was paused and what resumed, from the app's resume report. History record, prune old releases (keep 5 plus current, previous and the deployer's own).
13. **Gate failed.** No migration applied: start the previous release and gate it (CD-21). When that fails too, alert and try it again after 5, 10, 20 ... at most 60 minutes (`rollback_retry.json`). A migration applied: leave the app stopped and alert (CD-22, section 7).

Every step writes `journal.jsonl` before it starts and after it ends, so a crash or reboot resumes at the right step (CD-34).

## 7. Migrations are forward only

Old code on a migrated store can corrupt data or crash in ways the gate does not see. So:

- **No new migration in the release:** rollback is automatic and safe (CD-21).
- **The release applied a migration and then failed the gate:** the deployer never starts the old release on the migrated store and never restores a backup by itself. The app stays stopped: no ticks, no orders, which is the safe state (P49: never send a late or doubled order). Every admin gets a Telegram alert with the reason, the backup id and two choices (CD-22):
  - fix forward: merge a fix; the next green commit deploys automatically, even while failed-down;
  - restore and roll back: `stonks-deploy rollback --restore <backup-id>` on the PC, with the typed phrase `RESTORE AND ROLL BACK` (CD-23).
- The rehearsal (step 6) catches most migration failures before any downtime.
- The console Roll back button only offers the previous release when no migration was applied since; otherwise it says a restore on the PC is needed (CD-27).

## 8. Control, history and notices

**Files are the contract between the deployer and the app**, so the console works while the deployer is down and the deployer works while the app is down.

| File | Writer | Reader | Shape |
|---|---|---|---|
| `state.json` | deployer | app | `{phase, target: {sha, pr, title}, running: {sha, since}, blockers: [{kind, label, since}], paused: {by, reason, at} or null, updated_at, deployer: {sha, pid}}` |
| `history.jsonl` | deployer | app | one line per finished deploy: `{id, sha, pr, title, trigger: auto or manual, actor, started_at, ended_at, duration_s, downtime_s, result, reason, backup_id, migrations_applied}` |
| `control\inbox\<uuid>.json` | app, CLI | deployer | `{id, action: pause, resume, deploy_now, rollback, actor, reason, force_jobs: bool, at}` |
| `control\done\<uuid>.json` | deployer | app | the command plus `{outcome, detail, done_at}` |

`result` is one of `deployed`, `rolled_back`, `failed_down`, `deferred`, `skipped`, `superseded`, `no_runtime_change`, `aborted`. The models live in one module, `src/stonks/autodeploy/contract.py` (pydantic), imported by both sides.

**HTTP from the deployer to the app** uses a machine token `STONKS_DEPLOY_TOKEN` from the env file, with one permission, `deploy.agent`, that allows only these calls:

| Call | Purpose |
|---|---|
| `GET /api/deploy/readiness` | blockers, next trading fire, sha, version, applied migrations (state and lake), backfill running |
| `POST /api/ops/drain` `{origin, reason, deadline_s, expiry_s}`, `GET /api/ops/drain`, `POST /api/ops/drain/cancel`, `POST /api/ops/drain/exit` | the app's own drain (section 12), shared with the console Restart; the drain ends by itself at its expiry |
| `GET /api/ops/drain/resume-report` | after a start: what was paused and what resumed, for the `done` notice |
| `POST /api/deploy/notice` `{deploy_id, kind, sha, pr, title, reason}` | admins' Telegram and push, idempotent on `(deploy_id, kind)` |
| `POST /api/deploy/audit` | a restore and roll back run on the PC while the app was down, written once to the audit log |
| `POST /api/deploy/banner` `{eta_seconds}` | the heads-up banner |
| `GET /api/deploy/roster` | admin Telegram chat ids, cached in `roster.json` for app-down alerts |
| `POST /api/deploy/backup/prepare`, `POST /api/deploy/backup`, `GET /api/deploy/backup/{id}`, `POST /api/deploy/backup/{id}/verify` | the backup before an update that migrates the lake: its slow part, the backup, how far it is, and its check |

**Notices** (CD-29): started, done, deferred, failed, rolled back, failed-down, paused, resumed. With the app up they go through the app's notify block to every admin (OPS6). With the app down the deployer sends Telegram itself from `roster.json` with the bot token from the env file, and queues the notice in `outbox\` for push once the app is back. Each notice is delivered once.

**Console** (CD-26): Operations, Deploys, admins only. Running release (sha, PR, since), the phase and what it waits for, the last 50 deploys, the DORA figures, and the buttons Pause, Resume, Deploy now and Roll back. Each takes a reason, writes an `audit_log` row and drops a command in the inbox. Deploy now skips the quiet period but still drains and waits for lab runs (CD-11). Next to them, from section 12: Restart (drain and restart the same release), Cancel restart, and Force (typed phrase, never during a tick or submit window).

**Status page** (CD-28): an "Updates" part in the Platform group of the public status page (`docs/status-page.md`, in progress on `feat/status-page`). Working when the last deploy succeeded or none is pending, degraded when paused, deferred for over 24 h or rolled back. A swap in progress shows as an update, not an outage. No sha, host or error text.

**Health** (CD-39): `stonks health` and the Health page warn when a deploy has failed, is failed-down, or has been deferred or skipped for over 24 h.

## 9. The deployer keeps itself alive

- Task `Stonks deployer`: current user, Interactive, Limited (no admin), at sign-in and every 5 minutes, hidden with `conhost --headless`, "do not start a new instance" (CD-33).
- `supervisor.ps1` starts `python -m stonks.autodeploy run` from the release named in `deployer.json`, restarts it after a crash with backoff, and logs. It is tiny and changes only through `install.ps1`.
- The supervisor sees a deployer that exits, not one that hangs. So the deployer watches itself (`watchdog.py`): without a sleep, command, request or state write for 15 minutes (an hour inside a deploy step, plus the time limit of the command under way) it ends its children and exits with code 5, which counts as a crash.
- A single-instance lock in the deploy home stops two deployers; `deploy.lock` stops two deploys (CD-32). A lock older than 2 h with a dead pid is taken over and the takeover is logged.
- At start the deployer reads `journal.jsonl` and finishes or rolls back the deploy in progress (CD-34).

**Self-update** (CD-35): after a deploy succeeds, if `src/stonks/autodeploy/` or `deploy/pc/` changed between the old and new sha, the deployer runs `python -m stonks.autodeploy self-check` from the new release. If it passes, it writes `deployer.json` and exits with code 3; the supervisor starts the new one. If the new deployer fails its self-check, or crashes 3 times in 10 minutes, the supervisor puts the previous `deployer.json` back and alerts. A changed `deploy/pc/supervisor.ps1` or `run-app.ps1` is not applied by itself: the Deploys view says "installer update waiting" and the owner runs `install.ps1` once.

**App runner seam** (CD-41): `AppRunner` with `start`, `stop`, `status`. Today `ScheduledTaskRunner` (`Start-ScheduledTask`, `Stop-ScheduledTask` on `Stonks app`). The WinSW service of REQ-OPS-DEP-26 becomes a second runner later; it needs admin once to install.

## 10. Cutover from the dev checkout

Done once, in the Ship phase, at a quiet time. It never touches the data folder except through the app (CD-36).

1. `deploy\pc\install.ps1` (no admin): creates the deploy home and `deploy.toml` (env file and data folder point at today's paths), clones `mirror.git`, copies `supervisor.ps1` and `run-app.ps1` to `bin\`, adds `STONKS_DEPLOY_TOKEN` to the env file only if missing (it creates the machine token through the running app and never prints it), and registers `Stonks deployer` paused.
2. The dev checkout is the way back until the first release passes its gate. The journal names it (`devcheckout`, with the migrations the stores held), never `previous.json`.
3. Builds and rehearses the newest green `main` commit while the old app serves.
4. Runs the normal drain (section 12) and backup. The old app exits by itself through `POST /api/ops/drain/exit` (so this first stop is graceful too), and `data\run-app.ps1`, which has no loop, ends the task. The swap then repoints the `Stonks app` task action from `data\run-app.ps1` to `bin\run-app.ps1` and starts it. `data\run-app.ps1` itself is not edited. Port 8001 stays, so `tailscale serve` needs no change. This needs the drain (lane B) merged and running in the dev checkout first: the cutover is the second restart, and the first is a plain one done through Prepare for restart, after which the owner (or the Ship phase) stops the task only once it shows Drained.
5. Gate passes: unpause the deployer. Gate fails: the task goes back to `data\run-app.ps1` and the dev checkout serves again.

After this, agent work in `C:\Git\Stonks` never changes the running app (CD-40). The data folder still sits inside the dev checkout's ignored `data\`. Moving it is an open question (section 11).

## 11. States, edge cases, open questions

### State inventory (Deploys view and notices)

Rules on every surface: every state has text and an icon, not colour alone (REQ-OPS-XC-12); times are local with the zone; a sha is always shown with its PR number and title.

| State | Where | What the admin sees | What they can do | Recovery and timing | Severity |
|---|---|---|---|---|---|
| Failed-down | View, Telegram, status page | "Stonks is stopped. Version `abc1234` (#112) changed the database and then failed its health check: <reason>. Nothing trades until this is fixed. Backup `b-…` was taken before the update." | Merge a fix (deploys by itself), or on the PC run the restore command shown | Telegram at once, then every 2 h until resolved; console unavailable, so the message carries the command | Critical |
| Rollback also failed | Telegram | "The update failed and the previous version did not start either: <reason>. Retrying every 5 minutes." | Look at the PC; `stonks-deploy status` | Retries with backoff to 30 min; alert each hour | Critical |
| Deployer down | View | "The deployer has not reported for 12 minutes. Updates are not being installed." with last seen time | Nothing in the console; the supervisor restarts it | Shown when `state.json` is older than 3 min; health warns after 15 min | Major |
| Deferred | View, one notice per blocker | "Waiting: lab run 'Momentum S&P 500' is running (since 09:12). Will update when it ends." | Deploy now with a reason (lab runs and jobs only) | Re-checked every 60 s; repeat notice at most every 6 h; health warns at 24 h | Major |
| Deferred, hard blocker | View | "Waiting: the live submit window for 'Main' is open until 15:35. Updates never interrupt trading." | Nothing to force; Pause if needed | Retried after the window | Major |
| Skipped | View, notice | "Version `def5678` (#113) was not installed: check `e2e` failed on main." with a link to the run | Open the run; merge a fix | Next green commit deploys | Major |
| Rolled back | View, notice | "Version `abc1234` failed its health check (<reason>) and was rolled back to `9ab0cde`. It took 48 s." | Read the reason; Deploy now to retry | Immediate | Major |
| Waiting for memory | View | "Waiting for free memory: 3.0 GB free plus 4.5 GB the running app frees on restart, less a 1 GB margin, is 6.5 GB, needs 8 GB." or "Waiting for free memory to build: 4.0 GB free, the build needs about 3 GB and 2 GB must stay free." | Close other work | Re-checked every 60 s | Minor |
| Waiting for checks | View | "Merged 2 min ago. Waiting for checks on main: test running, ui passed, e2e running." | Nothing | Checks API every 30 s; skipped after 60 min | Minor |
| Paused | View banner, notice | "Automatic updates are paused by Ana: 'family dinner demo'. 3 versions are waiting." | Resume | Stays until resumed, across restarts | Minor |
| Installer update waiting | View | "This version changes the installer. Run `install.ps1` once on the PC to finish." | Run it on the PC | Until done | Minor |
| Updating (everyone) | Banner on every page | "Stonks is updating. Back in about a minute." Then "Stonks was updated." | Keep working; unsaved forms stay in the page | Banner 60 s before the swap; the console reconnects by itself | Minor |
| Drain past its deadline | Operations, notice | "The restart was put off: lab run 'Momentum S&P 500' is still running (about 25 min left). Nothing was stopped. The update tries again when it ends." | Wait; Deploy now is the same wait; Force with phrase | Re-tried when the blocker ends; repeat notice at most every 6 h | Major |
| Draining (admin) | Operations, drain panel | "Preparing to restart (3:40 left): waiting for ingest (batch 4 of 9), backfill storing unit DU:2026-11-30. Held: 2 jobs." Each item with since and expected end | Cancel restart; Force | Live list, refreshed every 2 s; ends in Drained, Cancelled or put off | Major |
| Order while updating | Order ticket, Telegram | "Stonks is updating. Your order was not sent. Confirm it again after the update." The draft is kept | Confirm again after the update, with a fresh price | Draft opens on return with "Prices changed since you wrote this" when they did | Critical |
| Did not resume | Notice, Operations | "Ingest of 812 tickers did not resume: its settings are not valid in the new version (field 'source')." | Start it again from the job page | Listed once in the update notice and on the job | Major |
| Chat turn paused | Assistant | "Paused for an update, continues by itself." Under the message, no spinner | Read the conversation; send a new message (kept) | Continues within a minute of the restart; on return the answer is in place | Major |
| Job held | Jobs list, lab page | "Starts after the update" with the time it was asked for | Cancel it | Starts within a minute of the restart, in order | Minor |
| Job parked | Jobs list, backfill page | "Paused for the update at 812 of 1,240 tickers, continues by itself" | Cancel it | Resumes after the start; the page says "Continued after the update" | Minor |
| Force confirm | Operations | "Force restart stops: lab run 'X' (will be lost unless it can park), 1 backtest. Type FORCE RESTART." | Confirm with reason, or go back | Refused during a tick or submit window with the reason | Major |
| First use | View | "Automatic updates are on. The first update installs after the next green change on main." | Pause | | Cosmetic |

### Edge case catalog

| Scenario | Design now | Change | Severity |
|---|---|---|---|
| 5 PRs merge in 3 minutes | Only the newest head is targeted after a 120 s quiet period; older E2E runs on main get cancelled anyway | One build and one restart; the others are `superseded` | Major |
| Newest head red, an older commit in the burst green | Deploy newest green commit newer than the running one | CD-5 | Major |
| A required check is renamed in CI | Checks never report, deploy skipped after 60 min | Skipped notice names the missing check; `deploy.toml` lists the checks and a unit test compares them with the workflow job names | Major |
| GitHub API rate limit or outage | Back off, keep the app running | Waiting state says "GitHub unreachable since 10:02" | Minor |
| PC sleeps or reboots mid-swap | Journal resumes the step at start; the app task starts whatever `current.json` names | CD-34 | Critical |
| Deployer crashes while the app is drained | Drain carries an expiry (15 min), so the app frees itself | CD-10 | Critical |
| Stop-ScheduledTask returns but `stonks.exe` lives on (DuckDB lock held) | Wait for the process tree and the port, kill after 60 s | CD-19 | Major |
| A tick is due in 10 minutes | Readiness reports it; deferred until after it | CD-8 | Critical |
| The deploy home or `.env` is missing or unreadable | The deployer refuses to deploy and alerts; the running app is untouched | CD-16 | Major |
| Disk fills during the build | Disk guard first; a failed build is `aborted` and its folder removed | CD-14 | Major |
| `npm ci` or `uv sync` needs the network and it is down | Build fails, `aborted`, retried with the next poll at most every 15 min | | Minor |
| Admin presses Deploy now during a deploy | Refused with the current step | CD-32 | Minor |
| Two admins act at once (Pause and Deploy now) | Inbox commands run in arrival order; each outcome in `control\done` | | Minor |
| Release folder locked by a running exe during prune | Skip it, retry next prune | | Cosmetic |
| An agent runs `git clean -xdf` in the dev checkout | It would delete `data\` today, deploy or not | Open question 1 | Critical |
| A tick comes due 12 minutes into a drain | The drain is cancelled, held jobs start, the restart is put off to after the tick | CD-50 | Critical |
| The deployer dies while the app is drained | The drain expires after 15 min; held jobs start; `hold` makes the launcher wait at most 30 min if the app had already exited | CD-10, section 12.4 | Critical |
| The app crashes while draining | Parked jobs and the drain row are in the state DB, so they resume; only jobs that were really running are marked interrupted | CD-57 | Major |
| Two drains asked at once (console Restart and a deploy) | One drain; the second joins it and shares its result | CD-42 | Minor |
| A checkpoint job never reaches a checkpoint (one ticker hangs) | Per-ticker timeouts end the batch (XC-2); otherwise the drain expires and defers | CD-56 | Major |
| A held job's kind is gone or its parameters changed in the new release | It ends `failed` with a plain sentence and is listed in the notice | CD-58 | Major |
| A drained app does not exit within 60 s of the exit request | Not killed: the deployer undrains it, defers and alerts | CD-19 | Major |
| An offloaded lab worker loses the API during the swap | It keeps computing and retries its calls for 30 min | section 12.2 | Minor |
| A commit changes the deployer and breaks it | Self-check and crash counter fall back to the previous deployer | CD-35 | Major |

### Open questions

1. Move the data folder and `.env` out of the dev checkout (for example `D:\StonksData`)? Today any `git clean -xdf` there deletes the live data. The move is a planned stop-and-copy done once by the owner, not by the deployer.
2. Should a docs-only change still restart the app so the in-app help pages update? The design says no (CD-6); the help pages served from `docs/` would lag until the next code change.
3. The WinSW service (REQ-OPS-DEP-26) needs admin once. Until the owner runs that install, the scheduled-task runner stays, which needs the owner signed in.
4. Does a hidden `conhost --headless` process get the Windows shutdown and sign-out events (CD-61)? If not, a Windows Update restart can still cut a backfill unit; the fallback is to pause the backfill from a Windows shutdown script or set Windows Update active hours. To be proven on the PC.
5. Long jobs during a deploy: the default waits for lab runs and defers (`[deploy] long_jobs = "wait"`). Should the owner prefer `checkpoint`, deploys during long lab runs go through sooner, at the cost of a resumed tuner run (CD-49).

## 12. Graceful drain: restart without losing anything

Owner rule (2026-12-06): a deploy, and any other restart, must lose nothing that runs. That day a plain restart killed the backfill while it was writing, and unit `DU:2026-11-30` got a crash record. Rows: `REQ-OPS-CD-42` to `REQ-OPS-CD-62`. The drain is part of the app, not the deployer, so every restart path uses it (CD-55).

### 12.1 Why a restart loses work today

| Step today | What goes wrong | Evidence |
|---|---|---|
| The task is stopped with `Stop-ScheduledTask` or the process is ended | The process dies without running the app's shutdown, so the backfill's `stop_hosted` never parks its unit. `in_flight_at` stays set and the next start counts a crash (`recover_crashed`). | `api/app.py` lifespan; `ingest/backfill/state.py` `recover_crashed`; the DU:2026-11-30 crash. Lane B confirms the kill behaviour with a scratch task before building on it. |
| A clean shutdown | `JobRunner.shutdown` cancels queued jobs ("server shut down before start") and asks lab runs to cancel. | `app/jobs.py` `shutdown` |
| The next start | `JobStore.recover_interrupted` fails every `queued` and `running` local job; `RunStore.recover_interrupted` fails running scheduled runs. | `app/jobs.py`, `scheduling/runs.py` |
| A chat stream or an order in flight | Cut with the connection; nothing records where it stopped. | `api/routers/assistant.py` |

So the drain has two halves: get every block to a safe point **before** the process ends, and make the next start **keep and resume** what was held or parked instead of failing it.

### 12.2 Restart policy per job kind (CD-46)

Each `runner.register(...)` call gains `restart=` with one of three policies. A unit test lists every registered kind and fails when one has none, so a new job kind cannot forget it.

| Policy | Meaning under drain | Kinds |
|---|---|---|
| `wait` | Runs to its end; the drain waits up to its deadline. With `[deploy] long_jobs = "checkpoint"` (owner's choice, default `wait`) the lab-type kinds stop after their current trial and park instead. | `tick` (also a hard blocker, 12.5), `lab_run`, `lab_sweep`, `studio_lab_run`, `lab_verify`, `model_retrain`, `backtest`, `studio_backtest`, `options_backtest`, `signal_ic`, `factor_tearsheet`, `factor_bench`, `assistant_research`, `backup` |
| `checkpoint` | Stops at its next safe point, records a cursor, ends `parked`, resumes from the cursor after the start. | `ingest`, `lab_ensure`, `backfill_topup`, universe refresh kinds, `calendar_refresh`; the hosted backfill (not a job, same rule) |
| `rerun` | Idempotent and short. Not started while draining (held); a running one gets 60 s, then is parked with no cursor and run again from the start. | `account_export`, `screen_run`, `factor_rank_test`, `ranking_model_train` (it trains only the versions still missing) |

`restore` is never drained around: a running restore is a blocker (CD-8) and a drain cannot start.

Lab-type checkpointing (only when the owner chose it): the job stops after the trial it is scoring, the trial ledger (`lab/trials.py`) already holds every finished trial, and the resumed run feeds those trials back to the tuner (Optuna `enqueue`/`add_trial`, the grid skips them) so nothing is scored twice. A tuner that cannot take finished trials declares `resumable = False`, and its runs stay `wait`.

Offloaded lab jobs (`[lab.offload] executor = "worker"`) run in the separate worker process and do not stop with the app. The drain does not wait for them. The worker keeps computing while the API is down and retries its heartbeat and result calls for up to 30 minutes.

### 12.3 New job states

| Status | Meaning | Set by | At next start |
|---|---|---|---|
| `held` | Asked for while draining, or waiting for a worker or for memory when the drain began and its turn came; never started. Shows "Starts after the update". | `submit` while draining (CD-43), and the runner when a waiting job's turn comes | Started in arrival order, one at a time per lane, after the app serves |
| `parked` | Stopped at a safe point; `resume_json` holds the cursor (tickers left, trials done). Shows "Paused for the update, continues by itself". | the job at its checkpoint (CD-48, CD-49) | Resumed from the cursor |
| `queued` | Unchanged | | Kept and started (no longer failed) |
| `running` with no drain | A real crash | | Failed as interrupted, as today |

State migration `081_drain` adds `jobs.resume_json`, `jobs.held_at`, the `held` and `parked` statuses, and the table `app_drain (id, requested_by, reason, origin, started_at, deadline_at, expires_at, state, force, manifest_json, ended_at)`. The drain state lives in the state DB so a crash while draining is visible at the next start.

### 12.4 The drain, step by step

```mermaid
stateDiagram-v2
  [*] --> Normal
  Normal --> Refused: tick running or due within 15 min, submit window open, engine, restore
  Normal --> Draining: Prepare for restart (admin, CLI, deployer token)
  Draining --> Drained: every participant quiet
  Draining --> Cancelled: admin cancels, or a hard blocker comes due
  Draining --> Expired: deadline (10 min) passed
  Cancelled --> Normal: held jobs start now
  Expired --> Normal: held jobs start now, admins alerted
  Drained --> Exiting: exit requested
  Drained --> Expired: no exit within expiry (15 min, deployer gone)
  Exiting --> [*]: normal shutdown, exit code 75, manifest saved
```

`DrainController` (`app/drain.py`) holds the state and asks **participants**, discovered from `app/drain_participants/` (a registry, one module per block). Each participant has `begin(drain)`, `status() -> Quiet | Busy(label, since, eta)`, `cancel()` and `resume(manifest)`.

| Participant | `begin` | Quiet when |
|---|---|---|
| `http` (middleware) | counts requests in progress; new non-stream requests still served | no request in progress, or only ones older than 60 s that it names (CD-45) |
| `jobs` | `submit` stores new jobs as `held`; `checkpoint` and `rerun` jobs are asked to park | no local job `running` except `wait` jobs, which keep it Busy |
| `scheduler` | the loop stops starting runs; due fires stay due for catch-up (CD-44); a run that only waits, for a held job or its next retry, gives way and starts again afterwards (CD-68) | no scheduled run at work |
| `backfill` | `stop_hosted`-style stop after the unit in flight, saved wish stays `running` (CD-47) | thread ended and no unit has `in_flight_at` |
| `notify` | worker sends what is due now, stops claiming, releases claims it has not sent (CD-52) | no claimed row held by this process |
| `orders` | new manual orders, ticket approvals and Telegram orders become held drafts; sends in progress finish (CD-51) | no order between "sending" and "broker answer recorded" |
| `assistant` | new messages are stored and wait; turns in progress get 2 minutes, then stop at the next step (CD-53) | no turn running |
| `telegram` | the poller stops reading new updates after storing the last offset | poller stopped |
| `engine`, `submit window`, `tick` | blockers only: a drain cannot start, and one coming due cancels the drain (CD-50) | never Busy during a drain, by construction |

When all are Quiet the state becomes `drained` and the app writes the **restart manifest** into `app_drain.manifest_json`: held jobs, parked jobs with cursors, `wait` jobs that finished during the drain, backfill unit and wish, paused chat turns, held order drafts (CD-54).

**Exit.** `POST /api/ops/drain/exit` (admin or deploy token, only in `drained`) sets uvicorn's `should_exit`. The normal lifespan shutdown then runs with nothing left to stop, and `stonks serve` returns exit code 75 ("restart requested"). Nothing kills the process.

**Launcher loop.** `deploy/pc/run-app.ps1` (lane A) runs `stonks serve` in a loop: on exit 75 it waits while `control\hold` exists in the deploy home (at most 30 minutes, then it starts anyway and logs), reads `current.json`, and starts again. Any other exit code is a crash: it restarts with backoff, as a supervisor does. The deployer's swap is therefore: create `hold`, drain, exit, wait for the process tree and port 8001 to free, write `previous.json` then `current.json`, delete `hold`. A console Restart needs no deployer: drain, exit, the loop starts the same release. Before the cutover the task still runs `data\run-app.ps1`, which has no loop and must not be edited (it lives in `data\`): until the cutover the console offers Prepare for restart only, and says the owner stops the task after it shows Drained.

**Deadline and Force (CD-56).** The drain deadline is 10 minutes by default (`[deploy] drain_max_minutes`). When it passes the drain is lifted, held jobs start, nothing is stopped, admins get a notice naming what still runs, and the deployer records `deferred`. Force, in the console only, needs a reason and the typed phrase FORCE RESTART and is refused while a tick runs or a submit window is open. It parks what can park, asks `wait` jobs to cancel (lab-type jobs park at the next trial when they can, others end `interrupted by Force` with the reason), waits 60 s, then exits; if the process still lives the runner ends the task. Every Force writes an `audit_log` row and appears in the notice.

**Expiry.** A drained app that is not asked to exit within 15 minutes (the deployer died) lifts the drain by itself. A drain never outlives its expiry, so a dead deployer cannot leave the app holding work.

### 12.5 Trading is never inside a restart (CD-50, CD-51)

- The `algo_slices` job fires every 5 minutes day and night. It counts as a trading job that is due only while a sliced order is being worked, or when that cannot be read.
- The drain checks blockers before it starts and on every status poll: a tick running or due within 15 minutes, a live submit window open or holding approved tickets, the intraday engine running, a restore. A blocker before the start refuses the drain with its name. A blocker that comes due during the drain cancels the drain, so the tick runs on time and the restart waits for after it.
- The order path gets a gate in `execution/` used by manual orders, tickets and Telegram: while draining, a new order is saved as a held draft and its owner gets "Stonks is updating. Your order was not sent. Confirm it again after the update." After the restart the draft opens with a fresh price and must be confirmed again. A held order is never sent by itself: a late order is worse than no order (P49).
- An order already between "sending" and "broker answer recorded" keeps the drain Busy until the answer is stored, bounded by the broker call timeout.

### 12.6 Chat streams (CD-53)

- A turn in progress gets 2 minutes to finish. After that the agent loop stops before its next model step (every tool result is stored by then, never inside a tool call), saves the turn as paused, and the run's stream sends `stonks.paused` with `{runId, resumeAfter: "update"}` and ends with `paused_update`.
- The console shows "Paused for an update, continues by itself" under the message and reconnects after the restart. The turn continues from the saved step on the server, so a tool that already ran (and a drafted order) is never run again.
- A message sent while draining is stored with the turn marked waiting; the console shows it as sent with "Answered after the update".
- This touches the agent loop that `feat/agentic-chat` is changing. Lane B builds the participant against whatever is on `main` when it starts, and the chat rows in `assistant-chat.md` get a cross-reference.

### 12.7 After the start (CD-57, CD-58)

1. Startup stays light (P49): the app serves first. A background thread then reads the last `app_drain` row. When the deployer started this release it waits for `POST /api/ops/drain/release` after the health gate (at most 5 minutes, then it resumes by itself), so work is not resumed in a release that is about to be rolled back (CD-62). Ticks and other trading jobs never wait for this: the scheduler runs them as usual.
2. Parked jobs resume from `resume_json`, held and queued jobs start in arrival order, one at a time per lane. A job whose kind no longer exists in the new release, or whose saved parameters fail validation, ends `failed` with a plain sentence and is listed.
3. The backfill starts through `start_hosted` from its saved wish, as today; no unit is in flight, so no crash is counted.
4. The scheduler starts the runs that gave way to the restart again (CD-68), and its normal catch-up runs the fires that fell due, with their own session dates.
5. The app compares the manifest with what resumed and sends one notice to admins (the deployer's `done` notice carries it when a deploy caused the restart): "Paused for the update: backfill (unit DU:2026-11-30), ingest of 1,240 tickers (812 left), 2 held jobs, 1 chat turn. Resumed: all." Anything that did not resume is named with its reason.

### 12.8 When Windows ends the session (CD-61)

A Windows shutdown, restart or sign-out cannot wait 10 minutes. The app registers a console control handler. On `CTRL_SHUTDOWN_EVENT` or `CTRL_LOGOFF_EVENT` it starts a fast drain: the backfill parks the unit in flight, checkpoint jobs park at once, and the app records `interrupted by the PC` for the rest. Windows gives a few seconds, and whether a hidden `conhost --headless` process receives these events is not confirmed: lane B proves it on the PC with a sign-out test before claiming it. Open question 4.

### 12.9 Tests (CD-60)

| Scenario | Proof |
|---|---|
| Restart during a backfill unit | fake source blocks mid-unit; drain; unit finished or parked, `in_flight_at` NULL, `crashes` unchanged; after start the backfill resumes and the unit completes once |
| Restart during an ingest | 3 batches of tickers, drain after batch 1; job `parked` with the tickers left; after start only those are fetched (fake source call log), two `ingest_runs` rows, no ticker twice |
| Restart during a lab run | `wait`: the drain stays Busy, then expires and defers, the run finishes untouched. `checkpoint` setting: parks after the current trial, resumes, total trials equal the budget, no trial scored twice |
| Restart during a chat stream | fake model with slow steps; `paused` event with marker; after start the turn finishes; the fake tool's call count is 1 |
| Restart during a tick | the drain is refused while the tick runs, and cancelled when a tick comes due during it; the tick finishes and its orders are recorded once |
| Held and queued jobs | jobs submitted while draining are `held`; after exit and a fresh app on the same state DB they start in order and succeed; none is `cancelled` or `failed` |
| Order during drain | a manual order while draining becomes a held draft; the fake broker gets no call before or after the restart until it is confirmed again |
| Notices across a restart | a claimed, unsent delivery is released and sent exactly once after the start |
| Deadline and Force | a never-ending `wait` job: expiry lifts the drain and nothing is killed; Force during a tick is refused |
| Every case | no `jobs.status = 'failed'` with `interrupted`, no `scheduled_runs` left `running`, no `crashes` increment |

Unit tests use fakes for each participant. The integration test starts the real app in a subprocess on a scratch port and scratch data folder, drains it, calls exit, checks exit code 75, starts a second process on the same folders and checks the resume. It runs under the heavy lock with `-n 2`.

### 12.10 What was built, and how it differs from the plan

Lane B shipped the drain with these choices. Each is narrower than the plan above and says so in the console and the notices.

| Plan | Built | Why |
|---|---|---|
| `held` and `parked` job statuses | Rows stay `queued`; `jobs.held_at`, `jobs.parked_at` and `jobs.resume_json` mark them (migration 081) | No rebuild of the `status` CHECK on a large table |
| Lab runs park and feed finished trials back to the tuner | With `long_jobs = "checkpoint"` a lab run parks after its current trial. Its finished trials are kept beside the ledger (`lab/trial_memory.py`). After the start the tuner runs again and each candidate with the same params and seed is answered from them, in the same ledger run. No tuner declares `resumable`. | Every tuner is deterministic, so it proposes the same candidates and ends with the same winner. New data or other options start a new ledger run, because the old scores no longer hold. |
| Sweeps and data jobs | A sweep keeps its finished rows and goes on with the combinations left. Ingest, ensure, top-up and calendar jobs park after the ticker or calendar in hand, with one `ingest_runs` row per part (`app/part_cursor.py`). A universe refresh is one batch with one write, so it either has not started or runs to its end. | |
| The deployer asks a drained app to exit | Also `exit_when_drained`: the console Restart and `stonks ops restart` start a drain that the app leaves by itself | Nobody has to keep a page or a shell open |
| Orders during a drain become held drafts | A new manual order is not sent. It is kept as an order draft (409 `order_held` with `held_draft_id`), and its owner approves it in Approvals after the update. Approval is refused while draining, and the price is checked fresh against the band then. A change to an order already at the broker is refused with 409, and so is approving an order ticket (it keeps waiting). | A draft is only placed by its owner, so nothing is sent late by itself (P49) |
| A paused chat turn continues on the server | It does, for the chat (`app/assistant_chat_update.py`). The old `/api/assistant` message stream still stops between two events with `event: paused` and asks for the message again | That stream is deprecated and the console does not use it. |
| A Telegram participant | None: the bot poller stops with the normal shutdown and keeps its offset | It holds nothing a restart can lose |
| CD-61, sign-out of Windows | Not handled. A sign-out or a forced shutdown still ends the app at once; the next start records it as a crash. | Unproven that a hidden process gets the console events. Sign out only after Prepare for restart shows Drained. |

The deployer side follows the review of 2026-12-06. Its findings and the fixes:

| Finding | Fix |
|---|---|
| Files written by Windows PowerShell 5.1 start with a BOM | Python reads every deploy-home file with `utf-8-sig`; the scripts write UTF-8 without a BOM |
| A put-off drain is tried again every poll | Drains back off 5, 10, 20 up to 60 minutes; one notice per blocker set |
| A drained app could expire while its backup runs | Every backup status call renews the drain |
| A down app was deployed over without a backup | Only a launcher in `waiting_stop` (failed-down) or `backoff` (crash loop) is deployed over; an app stopped on purpose (exit code 0) is left alone |
| The dev checkout was a rollback target | Only until the first release passes its gate: a cutover that fails without a database change puts the saved task back and starts it (CD-36). It is never in `previous.json`, so no later rollback reaches it |
| Main renumbered two state migrations (two `072` files, PR #144) after the home PC's database ran them | Rows 72 to 74 are set from the schema (`SqliteState._reconcile_renumbered_072`, PR #152) and their old names cleared, so the chat migrations are recorded as 073 and 074 and the gateway migration that never ran now runs |
| Any branch could be built, or an older commit | The mirror holds `main` only; an older commit, a missing migration or a migration number another file took is refused |
| The app could be undrained after its exit was asked | The app refuses it, and the deployer never asks |
| Only the app's 15-minute trading lead was checked | The next trading fire must be later than the longest update (drain, exit, start and gate, plus the backup and its check when the release migrates the lake) |
| Failed-down stopped a release that still served | A migrated release that keeps answering for a minute stays up; otherwise `stop` holds the launcher and the deployer waits for `waiting_stop` |
| No alert while the app was down outside a deploy | After 10 minutes down, an `app_down` notice goes out (Telegram directly while the app cannot), then every 2 hours |
| Locks trusted a pid Windows may give to another process | Locks record the process start time; a second deployer exits with code 4, which the supervisor does not count as a crash |
| A crash between the pointer switch and its journal line | The journal writes the switch intent first |
| The launcher passed every env file line to the app | `env_keys` in `bin\app-env.json` can list the keys; keys removed from the file are cleared |
| The rehearsal could answer for another process | It uses a free port, checks the sha the serve reports and stops the whole process tree |
| Aborted deploys retried at a fixed pace | The wait doubles, up to 16 times the base |
| The supervisor's fallback deployer could be pruned | It is kept |
| One error ended the deployer loop | A failed pass is logged in `state.json` and the loop goes on |
| A backup on another drive was not checked for space | It is, against `min_free_disk_gb` |
| `uninstall.ps1` ran mid-deploy | It refuses unless the deployer is idle and the launcher is not held |
| `hold` was set for the whole drain | It is set just before the exit request |
| Logs grew without limit | The launcher and supervisor logs are cut at 50 MB, one older copy kept |

## 13. Build lanes

Two lanes in separate worktrees off `feat/auto-deploy`. Lane A writes `src/stonks/autodeploy/contract.py` first (the file shapes of section 8 plus the drain models `DrainRequest`, `DrainStatus`, `DrainItem`, `ResumeReport`) and pushes it, so lane B codes against it without editing it. A change either lane needs in the contract goes through lane A.

Order inside lane B: the drain (section 12) comes first and ships before any automatic deploy is switched on, because the cutover itself needs it (section 10 step 4). The owner rule holds from the first restart.

### Lane A: deployer core

| Owns | What |
|---|---|
| `src/stonks/autodeploy/` | `contract.py`, `settings.py` (`deploy.toml` model), `github.py` (ls-remote, checks API, ETag, backoff), `planner.py` (quiet period, superseded, newest green, runtime-change filter), `guards.py` (memory, disk, heavy lock), `release.py` (mirror, worktree, uv, npm, `RELEASE.json`, prune), `rehearsal.py`, `app_client.py` (readiness, drain, drain status, exit, resume report, notice, banner, roster, backup), `runner.py` (`AppRunner`, `ScheduledTaskRunner`; its `stop` is used only by Force), `swap.py` (hold file, drain, exit, wait, pointers), `gate.py`, `rollback.py`, `journal.py`, `history.py`, `control.py` (inbox, pause, locks), `notices.py` (outbox, direct Telegram, the paused and resumed list), `selfupdate.py`, `agent.py` (main loop), `__main__.py` and `cli.py` (`stonks-deploy run, status, pause, resume, deploy-now, restart, rollback [--restore ID], self-check`) |
| `deploy/pc/` | `install.ps1`, `supervisor.ps1`, `run-app.ps1` (the serve loop, exit code 75, `hold` wait, crash backoff), `restart-app.ps1` (a graceful restart for scripts and agents: drain, wait, exit; never `Stop-ScheduledTask`), `deploy.example.toml` |
| `pyproject.toml` | the `stonks-deploy` script entry only |
| `tests/unit/autodeploy/` | every module, with fakes for GitHub, the app (including a drain that expires, a process that does not exit), the runner and the clock; no network, no real task |
| `tests/integration/autodeploy/` | scratch deploy home, a local bare repo as origin, two tiny releases, deploy, gate failure, rollback |
| `docs/deploy.md` | the "Local PC without Docker" section: auto deploy, install, cutover, restart, CLI |

Rule: `stonks.autodeploy` imports only the standard library, `httpx` and `pydantic`, never the app, so it starts in under a second and cannot break when app code breaks.

### Lane B: app and console integration

| Owns | What |
|---|---|
| `src/stonks/app/drain.py`, `src/stonks/app/drain_participants/` (`http`, `jobs`, `scheduler`, `backfill`, `notify`, `orders`, `assistant`, `telegram`, `blockers`) | the drain controller, the participant registry, the manifest, the resume after start, the resume report, the Windows console handler (CD-42 to CD-61) |
| `src/stonks/app/jobs.py` | `restart=` on `register`, `held` and `parked`, `resume_json`, `submit` while draining, `shutdown` and `recover_interrupted` that keep held and parked jobs |
| `restart=` on every `runner.register` call | `app/account.py`, `assistant_research.py`, `backfill_topup.py`, `backups.py`, `calendars.py`, `factors.py`, `ingest.py`, `lab.py`, `lab_verify.py`, `model_versions.py`, `options.py`, `screener.py`, `signals.py`, `studio.py`, `ticks.py`, `universes.py` (one-line changes, plus the checkpoint code in `ingest.py`, `backfill_topup.py`, `calendars.py`, `universes.py`, and the trial resume in `lab.py` and `studio.py`) |
| `src/stonks/app/backfill_job.py`, `src/stonks/ingest/backfill/runner.py` | park the unit in flight under a drain, wish stays `running` |
| `src/stonks/scheduling/in_process.py`, `scheduling/scheduler.py` | hold new fires while draining |
| `src/stonks/notify/worker.py` | stop claiming, release unsent claims |
| `src/stonks/app/assistant.py`, `src/stonks/api/routers/assistant.py`, the assistant agent loop | step-boundary pause, `paused` event, server-side continue |
| `src/stonks/execution/` order gate, `app/manual_orders.py`, `app/orders.py`, `production/tickets.py` approve path, `telegram/` order path | held order drafts |
| `src/stonks/api/app.py`, `src/stonks/cli` `serve` and `ops restart` | exit on request with code 75, the lifespan shutdown that parks rather than cancels |
| `src/stonks/store/migrations_sqlite/081_drain.sql` | `jobs.resume_json`, `jobs.held_at`, `app_drain` |
| `src/stonks/app/deploys.py` | readiness (blockers), history and state readers, command writer, notice fan-out, roster, health warning |
| `src/stonks/app/deploy_settings.py`, `config/default.toml` | `[deploy] home = ""` (off when empty), `drain_max_minutes = 10`, `drain_expiry_minutes = 15`, `trading_lead_minutes = 15`, `long_jobs = "wait"`, `chat_turn_grace_seconds = 120` |
| `src/stonks/api/routers/deploys.py`, `src/stonks/api/routers/ops_drain.py` | agent routes, admin routes (`GET /api/deploys`, `GET /api/deploys/state`, `POST /api/deploys/commands`), the drain routes of section 8 |
| `src/stonks/auth/policy.py` | `Permission.DEPLOY_AGENT`, `Permission.DEPLOY_MANAGE` and `Permission.APP_RESTART` (admin), the machine token principal |
| `src/stonks/notify/events.py` | deploy and restart event kinds and templates |
| `src/stonks/app/status_board/probes/updates.py` | only after `feat/status-page` merges |
| `web/src/app/pages/ops/deploys.page.*`, the drain panel, `ops.routes.ts`, the shell banner, job list labels (held, parked), the chat paused line, the held order draft, the generated client | console |
| `tests/unit/` and `tests/integration/` for the above (the CD-60 scenarios of section 12.9), `tests/e2e/` one journey for the Deploys view and one for Restart | |
| `docs/operations.md` (restart section), `docs/backfill.md` (restart note), `docs/principles.md` (P49 enforcement line), `docs/api/*` (generated) | |

Integration (the orchestrator, not a lane): `docs/requirements/ops.md` statuses, this file.

Merge order: lane A's contract, then lane B's drain (deployable on its own: the owner's restarts become safe at once), then lane A's deployer and lane B's console, then the cutover in the Ship phase.

### Test plan

- Unit, deployer: the planner over sequences of heads and check results (burst, red head, cancelled E2E, missing check); guards with fake memory and disk; the swap and gate against a fake runner and fake app (a drain that expires, a process that will not exit after the exit request, a migration applied then failure); journal recovery at every step; inbox and pause; self-update fallback.
- Unit, drain: each participant with fakes; the controller over Quiet and Busy sequences, a blocker coming due, expiry, cancel, Force refused during a tick; the registry test that every job kind has a restart policy.
- Integration: the restart scenarios of section 12.9 against the real app in a subprocess; the deploy and rollback of lane A. Both under the heavy lock with `-n 2`.
- Every test names its requirement ID in its docstring.
- Live on the PC (Ship phase): Prepare for restart while the backfill runs (no crash record after), then the cutover of section 10, then one docs-only merge (`no_runtime_change`) and one real change end to end, timing merge to running and checking the notice lists the backfill as paused and resumed.
