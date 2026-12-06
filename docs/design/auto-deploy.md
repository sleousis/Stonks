# Auto deploy to the home PC

Design for continuous deploy of `main` to the owner's PC. The owner asked: "a CI/CD so that the app running on the PC automatically updates when a new PR gets merged on main, automatically and immediately."

Status: design. Requirements: [ops.md](../requirements/ops.md) section 9 (`REQ-OPS-CD-1` to `REQ-OPS-CD-41`). Build lanes are in section 12.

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
  control\inbox\*.json                  commands from the console or the CLI
  control\done\*.json                   processed commands with their outcome
  outbox\*.json                         notices not yet delivered
  roster.json                           admin Telegram chats, cached from the app for app-down alerts
  deploy.lock                           {pid, deploy_id, started_at}
  bin\supervisor.ps1  bin\run-app.ps1   copied by install.ps1
  logs\deployer.log
```

- `env_file` points at `C:\Git\Stonks\.env` (one copy of the secrets). `data_dir` points at `C:\Git\Stonks\data\eodhd`. Neither moves (CD-16, CD-36).
- `run-app.ps1` reads `current.json`, sets the working folder to the release (so `config/default.toml` and `web/dist` come from the release), loads the env file without echoing it, sets `STONKS_DATA_DIR`, runs `stonks db init` and then `stonks serve` from the release `.venv`, logging to `data\eodhd\app.log` as today.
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
2. **Gate on checks.** One call to the checks API for the head sha, every 30 s with an ETag, until `test`, `ui` and `e2e` each have a `success` run (CD-2). A failure, a cancel or 60 min without a result marks the head `skipped` with the check name, and the deployer looks for the newest green commit newer than the running one (CD-5).
3. **Runtime change?** If the diff from the running release touches only docs, Markdown outside `src/` and `tests/`, or `.github/`, record `no_runtime_change` and stop (CD-6).
4. **Guards.** Paused, deploy lock, available memory at least 8 GB, disk at least 10 GB (CD-12, CD-14, CD-31, CD-32).
5. **Build** into `releases\<sha>` while the old app serves: `git worktree add --detach` from `mirror.git`, `uv sync --frozen --no-dev`, console build (`npm ci`, `npm run build`) under the shared heavy lock at below-normal priority, write `RELEASE.json` (CD-13, CD-15).
6. **Rehearse** (CD-17): import check, `stonks --version`, pending migrations applied to a scratch copy of the last state backup, then `stonks serve` on a scratch port (8011) with a scratch data folder must answer `/api/health` within 60 s. Then it is stopped.
7. **Readiness** (CD-8, CD-9): `GET /api/deploy/readiness`. Blockers: a trading job running or due within 15 min, an open submit window or approved tickets in one, the intraday engine, a backup or restore, a running lab run or app job. Busy means `deferred` with the blocker named, one notice per blocker, repeated at most every 6 h.
8. **Heads-up and drain** (CD-10, CD-30): banner to signed-in users ("Stonks is updating, back in about a minute"), then `POST /api/deploy/drain` with an expiry of 15 min. New jobs queue, the scheduler holds new fires, the backfill pauses between batches. If readiness is not clear within 10 min, undrain and defer.
9. **Backup** (CD-18): `POST /api/backups` and wait for the verified result. State DB always; the lake DB file too when the new release has a pending lake migration. A failure undrains and aborts.
10. **Swap** (CD-19): stop the `Stonks app` task, wait for the process tree to exit and port 8001 to free (kill after 60 s), write `previous.json` and then `current.json`, start the task.
11. **Health gate** (CD-20): `/api/health` 200 within 60 s of `serve` starting (the `db init` time before it is measured separately, limit 10 min), then `GET /api/deploy/readiness` reports the new sha and every migration in the release applied, then 2 minutes with no crash and health still 200.
12. **Done.** Resume the backfill if it ran before (CD-24), notice `done`, history record, prune old releases (keep 5 plus current, previous and the deployer's own).
13. **Gate failed.** No migration applied: start the previous release and gate it (CD-21). A migration applied: leave the app stopped and alert (CD-22, section 7).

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
| `POST /api/deploy/drain` `{deploy_id, expires_at}` and `POST /api/deploy/undrain` | hold new work; the drain ends by itself at `expires_at` |
| `POST /api/deploy/notice` `{deploy_id, kind, sha, pr, title, reason}` | admins' Telegram and push, idempotent on `(deploy_id, kind)` |
| `POST /api/deploy/banner` `{eta_seconds}` | the heads-up banner |
| `GET /api/deploy/roster` | admin Telegram chat ids, cached in `roster.json` for app-down alerts |
| existing `POST /api/backups`, backfill pause and resume | reused, the token's permission covers them |

**Notices** (CD-29): started, done, deferred, failed, rolled back, failed-down, paused, resumed. With the app up they go through the app's notify block to every admin (OPS6). With the app down the deployer sends Telegram itself from `roster.json` with the bot token from the env file, and queues the notice in `outbox\` for push once the app is back. Each notice is delivered once.

**Console** (CD-26): Operations, Deploys, admins only. Running release (sha, PR, since), the phase and what it waits for, the last 50 deploys, the DORA figures, and the buttons Pause, Resume, Deploy now and Roll back. Each takes a reason, writes an `audit_log` row and drops a command in the inbox. Deploy now can force past a lab run or app job (CD-11), never past a tick, a submit window or the intraday engine.

**Status page** (CD-28): an "Updates" part in the Platform group of the public status page (`docs/status-page.md`, in progress on `feat/status-page`). Working when the last deploy succeeded or none is pending, degraded when paused, deferred for over 24 h or rolled back. A swap in progress shows as an update, not an outage. No sha, host or error text.

**Health** (CD-39): `stonks health` and the Health page warn when a deploy has failed, is failed-down, or has been deferred or skipped for over 24 h.

## 9. The deployer keeps itself alive

- Task `Stonks deployer`: current user, Interactive, Limited (no admin), at sign-in and every 5 minutes, hidden with `conhost --headless`, "do not start a new instance" (CD-33).
- `supervisor.ps1` starts `python -m stonks.autodeploy run` from the release named in `deployer.json`, restarts it after a crash with backoff, and logs. It is tiny and changes only through `install.ps1`.
- A single-instance lock in the deploy home stops two deployers; `deploy.lock` stops two deploys (CD-32). A lock older than 2 h with a dead pid is taken over and the takeover is logged.
- At start the deployer reads `journal.jsonl` and finishes or rolls back the deploy in progress (CD-34).

**Self-update** (CD-35): after a deploy succeeds, if `src/stonks/autodeploy/` or `deploy/pc/` changed between the old and new sha, the deployer runs `python -m stonks.autodeploy self-check` from the new release. If it passes, it writes `deployer.json` and exits with code 3; the supervisor starts the new one. If the new deployer fails its self-check, or crashes 3 times in 10 minutes, the supervisor puts the previous `deployer.json` back and alerts. A changed `deploy/pc/supervisor.ps1` or `run-app.ps1` is not applied by itself: the Deploys view says "installer update waiting" and the owner runs `install.ps1` once.

**App runner seam** (CD-41): `AppRunner` with `start`, `stop`, `status`. Today `ScheduledTaskRunner` (`Start-ScheduledTask`, `Stop-ScheduledTask` on `Stonks app`). The WinSW service of REQ-OPS-DEP-26 becomes a second runner later; it needs admin once to install.

## 10. Cutover from the dev checkout

Done once, in the Ship phase, at a quiet time. It never touches the data folder except through the app (CD-36).

1. `deploy\pc\install.ps1` (no admin): creates the deploy home and `deploy.toml` (env file and data folder point at today's paths), clones `mirror.git`, copies `supervisor.ps1` and `run-app.ps1` to `bin\`, adds `STONKS_DEPLOY_TOKEN` to the env file only if missing (it creates the machine token through the running app and never prints it), and registers `Stonks deployer` paused.
2. Records the dev checkout as release `devcheckout` in `previous.json`, so the first rollback target is today's working app.
3. Builds and rehearses the newest green `main` commit while the old app serves.
4. Runs the normal drain, backup and swap, but the swap repoints the `Stonks app` task action from `data\run-app.ps1` to `bin\run-app.ps1`. Port 8001 stays, so `tailscale serve` needs no change.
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
| Waiting for memory | View | "Waiting for free memory: 5.2 GB free, needs 8 GB." | Close other work | Re-checked every 60 s | Minor |
| Waiting for checks | View | "Merged 2 min ago. Waiting for checks on main: test running, ui passed, e2e running." | Nothing | Checks API every 30 s; skipped after 60 min | Minor |
| Paused | View banner, notice | "Automatic updates are paused by Ana: 'family dinner demo'. 3 versions are waiting." | Resume | Stays until resumed, across restarts | Minor |
| Installer update waiting | View | "This version changes the installer. Run `install.ps1` once on the PC to finish." | Run it on the PC | Until done | Minor |
| Updating (everyone) | Banner on every page | "Stonks is updating. Back in about a minute." Then "Stonks was updated." | Keep working; unsaved forms stay in the page | Banner 60 s before the swap; the console reconnects by itself | Minor |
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
| A commit changes the deployer and breaks it | Self-check and crash counter fall back to the previous deployer | CD-35 | Major |

### Open questions

1. Move the data folder and `.env` out of the dev checkout (for example `D:\StonksData`)? Today any `git clean -xdf` there deletes the live data. The move is a planned stop-and-copy done once by the owner, not by the deployer.
2. Should a docs-only change still restart the app so the in-app help pages update? The design says no (CD-6); the help pages served from `docs/` would lag until the next code change.
3. The WinSW service (REQ-OPS-DEP-26) needs admin once. Until the owner runs that install, the scheduled-task runner stays, which needs the owner signed in.

## 12. Build lanes

Two lanes in separate worktrees off `feat/auto-deploy`. Lane A writes `contract.py` first (from section 8) and pushes it, so lane B codes against it without editing it.

### Lane A: deployer core

| Owns | What |
|---|---|
| `src/stonks/autodeploy/` | `contract.py`, `settings.py` (`deploy.toml` model), `github.py` (ls-remote, checks API, ETag, backoff), `planner.py` (quiet period, superseded, newest green, runtime-change filter), `guards.py` (memory, disk, heavy lock), `release.py` (mirror, worktree, uv, npm, `RELEASE.json`, prune), `rehearsal.py`, `app_client.py` (readiness, drain, notice, banner, roster, backup, backfill), `runner.py` (`AppRunner`, `ScheduledTaskRunner`), `swap.py`, `gate.py`, `rollback.py`, `journal.py`, `history.py`, `control.py` (inbox, pause, locks), `notices.py` (outbox, direct Telegram), `selfupdate.py`, `agent.py` (main loop), `__main__.py` and `cli.py` (`stonks-deploy run, status, pause, resume, deploy-now, rollback [--restore ID], self-check`) |
| `deploy/pc/` | `install.ps1`, `supervisor.ps1`, `run-app.ps1`, `deploy.example.toml` |
| `pyproject.toml` | the `stonks-deploy` script entry only |
| `tests/unit/autodeploy/` | every module, with fakes for GitHub, the app, the runner and the clock; no network, no real task |
| `docs/deploy.md` | the "Local PC without Docker" section: auto deploy, install, cutover, CLI |

Rule: `stonks.autodeploy` imports only the standard library, `httpx` and `pydantic`, never the app, so it starts in under a second and cannot break when app code breaks.

### Lane B: app and console integration

| Owns | What |
|---|---|
| `src/stonks/app/deploys.py` | readiness (blockers from scheduled runs, jobs, lab runs, tickets and submit windows, engine status, backups), drain with expiry, history and state readers, command writer, notice fan-out, roster, health warning |
| `src/stonks/app/deploy_settings.py`, `config/default.toml` | `[deploy] home = ""` (off when empty), `drain_max_minutes`, `trading_lead_minutes` |
| `src/stonks/api/routers/deploys.py` | agent routes (section 8) and admin routes: `GET /api/deploys`, `GET /api/deploys/state`, `POST /api/deploys/commands` |
| `src/stonks/auth/policy.py` | `Permission.DEPLOY_AGENT`, `Permission.DEPLOY_MANAGE` (admin), the machine token principal |
| drain hooks | `src/stonks/app/jobs.py` (queue, do not start), the scheduler hold, the backfill pause reuse |
| `src/stonks/notify/events.py` | deploy event kinds and templates |
| `src/stonks/app/status_board/probes/updates.py` | only after `feat/status-page` merges |
| `web/src/app/pages/ops/deploys.page.*`, `ops.routes.ts`, the shell banner, the generated client | Deploys view, buttons, update banner |
| `tests/unit/` and `tests/integration/` for the above, `tests/e2e/` one journey for the Deploys view | |
| `docs/operations.md`, `docs/api/*` (generated) | |

Integration (the orchestrator, not a lane): `docs/requirements/ops.md` statuses, the requirements index, this file.

### Test plan

- Unit: the planner over sequences of heads and check results (burst, red head, cancelled E2E, missing check); guards with fake memory and disk; the swap and gate against a fake runner and fake app (timeouts, a process that will not exit, a migration applied then failure); journal recovery at every step; inbox and pause; self-update fallback. Each requirement ID sits in its test's docstring.
- Integration: a scratch deploy home, a local bare repo as "origin", two tiny releases of the real app on a scratch port and scratch data folder, deploy, a forced gate failure and rollback. Runs under the heavy lock with `-n 2`.
- Live on the PC (Ship phase): the cutover of section 10, then one no-op docs merge (`no_runtime_change`) and one real change end to end, timing merge to running.
