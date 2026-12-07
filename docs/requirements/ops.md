# Stonks operations: requirements

Date: 2026-12-06. Baseline: branch feat/roadmap at b1e2d520. Area OPS: deploy, scheduler, backups and restore, health, observability, CI and releases, performance. Read only pass: no tests or servers were run, so every "existing" item cites code, a test or a doc as checked in the tree. A completeness review pass followed the first draft (see "Changes after review" at the end).

## How to read this

- Owner correction (2026-12-06): Stonks has open sign-up. Anyone who reaches the platform can register an account, and an admin can still create accounts. Rows here follow that. Rows marked "Intent review" come from the open sign-up and cross-area review of the same day. Sign-up itself is specified in [acct.md](acct.md) section 15 (REG).
- ID: `REQ-OPS-<SUB>-<n>`. Numbers are stable. Add new items at the end of a section.
- Priority: must (v1 ships without it only by an owner decision), should (v1 target), could (later or if cheap).
- Status: existing (the code does it today, evidence cited), partial (what is missing is named), new (not built, or not found in this read).
- Every requirement is one testable sentence. Process items (a written note, a yearly review) are tested by the presence of the file or record.
- Sources: a code path with line, a test, a doc, a principle (P-number in `docs/principles.md`, which runs P1 to P48), or an external URL. External sources used:
  - SRE-SLO: Google SRE workbook, Implementing SLOs, https://sre.google/workbook/implementing-slos/
  - SRE-EBP: Google SRE workbook, Example error budget policy, https://sre.google/workbook/error-budget-policy/
  - SRE-ALERT: Google SRE workbook, Alerting on SLOs, https://sre.google/workbook/alerting-on-slos/
  - SRE-GOLD: four golden signals (SRE book ch. 6), summary at https://clickhouse.com/resources/engineering/golden-signals
  - SRE-PM: Google SRE book, Postmortem culture, https://sre.google/sre-book/postmortem-culture/
  - DORA: four key metrics, https://www.atlassian.com/devops/frameworks/dora-metrics
  - CISA-321: CISA backup guidance (3 copies, 2 media, 1 offsite), https://www.cisa.gov/back-business-data
  - 3211: the 3-2-1-1-0 extension (one immutable copy, zero restore errors), https://www.veeam.com/blog/what-is-3-2-1-backup-rule.html
  - SLSA: SLSA build levels, https://slsa.dev/spec/v1.1/levels
  - RTS6: MiFID II RTS 6 (Delegated Reg. 2017/589) annual self-assessment and business continuity, https://www.deloitte.com/uk/en/services/audit-assurance/blogs/mifid-ii-rts-6-requirements-annual-self-assessment.html and https://www.fca.org.uk/publications/multi-firm-reviews/algorithmic-trading-controls-high-level-observations (practice only: Stonks is not a broker or an investment firm, and each person trades their own broker account)
  - OWNER-BAR: the bar this requirements set uses for every area ("never crash, never stall, never lose data, never send a late or doubled order"). It is P49 in `docs/principles.md` (PR #101).
- The real install today is the owner's Windows PC running `stonks serve` from a checkout on 127.0.0.1:8001 (`docs/deploy.md` "Local PC without Docker", `docs/operations.md:7-25`). The Docker and cloud path is built and tested but not in use. Requirements say which path they cover when it matters.
- Roles used below: viewer, trader, admin (`src/stonks/auth/policy.py`), and the first-time admin on a fresh install (empty lake, no strategies).

Bar for every item: never crash, never stall, never lose data, never send a late or doubled order, phone first, admin only for anything that changes the system.

## 1. Deploy and install (DEP)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-OPS-DEP-1 | One container image holds the API, the built console and the scheduler, and runs as a non-root user (uid 10001). | should | existing | `Dockerfile:52-53,74`; `docs/deploy.md` "The picture"; Owner S8, OPS7: the home PC is the install, the Docker and cloud path drops to should (2026-12-06) |
| REQ-OPS-DEP-2 | The image healthcheck asks the liveness probe, and Compose starts Caddy and the scheduler only after the readiness probe passes. | should | existing | `Dockerfile:78`; `tests/unit/test_deploy_probes.py:14,20`; Owner S8, OPS7: the home PC is the install, the Docker and cloud path drops to should (2026-12-06) |
| REQ-OPS-DEP-3 | Optional services (scheduler, lab worker, backup, IB Gateway paper and live, model server) are Compose profiles, and the core starts with none of them. | should | existing | `deploy/compose.yaml`; `tests/unit/test_deploy_lib.py:44` |
| REQ-OPS-DEP-4 | A Docker deploy pulls the image, stops every writer, snapshots the data volume, takes an off-server backup, runs migrations, starts the new tag and waits up to 180 s for health. | should | existing | `deploy/scripts/deploy.sh:4-5,74-90`; Owner S8, OPS7: the home PC is the install, the Docker and cloud path drops to should (2026-12-06) |
| REQ-OPS-DEP-5 | A failed migration or a failed health check restores the snapshot, starts the previous tag and sends an alert naming the outcome, including a rollback that is itself unhealthy. | should | existing | `deploy/scripts/deploy.sh:46-69`; `tests/unit/test_deploy_lib.py:153`; Owner S8, OPS7: the home PC is the install, the Docker and cloud path drops to should (2026-12-06) |
| REQ-OPS-DEP-6 | `rollback.sh` returns to the previous or a named tag, and restores the pre-deploy data only with `--with-data`. | should | existing | `docs/deploy.md` section 5; `tests/unit/test_deploy_lib.py:176`; Owner S8, OPS7: the home PC is the install, the Docker and cloud path drops to should (2026-12-06) |
| REQ-OPS-DEP-7 | The deploy keeps the last 5 local snapshots and installs the maintenance crontab on every run. | should | existing | `deploy/scripts/deploy.sh:100-104` |
| REQ-OPS-DEP-8 | A repository without `DEPLOY_HOST` skips the automatic deploy with a notice and stays green, and a manual run without it fails naming the missing secret. | should | existing | `tests/unit/test_deploy_workflow.py:52,69`; Owner S8, OPS7: the home PC is the install, the Docker and cloud path drops to should (2026-12-06) |
| REQ-OPS-DEP-9 | Pre-release tags (`-rc`) are never deployed automatically. | should | existing | `tests/unit/test_deploy_workflow.py:78`; Owner S8, OPS7: the home PC is the install, the Docker and cloud path drops to should (2026-12-06) |
| REQ-OPS-DEP-10 | Retired 2026-12-06: nothing is public; the install is the home PC reached over Tailscale, which the Tailscale profile already covers. Was: A public deploy profile serves the console on a public hostname over HTTPS, with an automatic certificate from Caddy. The Tailscale-only profile stays available for private installs. | goal | partial | Tailscale profile exists (`deploy/compose.tailscale.yaml`). No public profile is documented.; Intent review (owner correction, was: no public port by default); Owner S8 (2026-12-06) |
| REQ-OPS-DEP-11 | The API answers only the configured host name (`STONKS_API_ALLOWED_HOSTS`). | must | existing | `docs/deploy.md` table (Caddyfile row), `docs/security.md#allowed-hosts` |
| REQ-OPS-DEP-12 | App containers never receive the backup secrets, which only the restic container and host scripts read. | should | existing | `tests/unit/test_deploy_lib.py:238,245`; Owner S8, OPS7: the home PC is the install, the Docker and cloud path drops to should (2026-12-06) |
| REQ-OPS-DEP-13 | A deploy refuses the placeholder API token, and the example env file holds no working credential. | should | existing | `tests/unit/test_deploy_lib.py:57,74`; Owner S8, OPS7: the home PC is the install, the Docker and cloud path drops to should (2026-12-06) |
| REQ-OPS-DEP-14 | Terraform creates the server, firewall and data volume, and `cloud-init` sets up users, Docker, firewall, unattended upgrades and Tailscale. | could | existing | `infra/terraform/hetzner/`, `deploy/cloud-init.yaml` |
| REQ-OPS-DEP-15 | Retired 2026-12-06: the hidden scheduled task is replaced by the Windows service of the new DEP row (WinSW). Was: The local PC install starts `stonks serve` hidden at sign-in through a scheduled task, applies migrations at each start, and restarts it up to 3 times after a crash. | goal | partial: documented script only (`docs/deploy.md` "The hidden scheduled task"), not a checked-in, tested script; after 3 failed restarts nothing retries or alerts (HLT-10 covers the alert) | `docs/deploy.md` sections 2 and 3; Owner OPS3 (2026-12-06) |
| REQ-OPS-DEP-16 | An upgrade on the local PC pauses the backfill, takes a verified backup and keeps that backup until the new version has passed one full trading day of health runs. | must | partial: manual steps only (`docs/deploy.md` "5. Upgrade"); no script enforces the order; "runs well" had no test, now one trading day | `docs/deploy.md`; CLAUDE.md (DuckDB 2.0 files unreadable by 1.5) |
| REQ-OPS-DEP-17 | A deploy or upgrade refuses to start while a live portfolio has approved tickets in its submit window or the intraday engine is running, unless the admin passes an explicit override with a reason that is audited. | must | new | P40, P41; `docs/operations.md` "Tickets and the submit window"; RTS6 (change management) |
| REQ-OPS-DEP-18 | A one-command upgrade script for the local PC implements DEP-16 (pause, backup, checkout, `uv sync`, `db init`, start, health check) and returns to the previous tag and data when the health check fails within 180 s. | should | new | parity with DEP-4 and DEP-5; SRE-EBP |
| REQ-OPS-DEP-19 | The console shows the running version, git sha and data folder to admins only. | should | partial: `/api/health` returns the version (`src/stonks/api/routers/health.py:38-40`); no console view of version, sha or data folder found | `.github/workflows/deploy.yml:151` |
| REQ-OPS-DEP-20 | On the local PC, the install keeps the machine awake during market hours of every exchange it trades (power plan or a wake lock held by `stonks serve`), and the health report warns when the machine slept through a scheduled fire. | must | new | `docs/deploy.md` "Local PC without Docker"; SCHED-5 (catch up only repairs after the fact) |
| REQ-OPS-DEP-21 | A fresh install (first-time admin) runs `db init`, `users bootstrap` and `serve` with no other step, and the console shows a setup checklist (data source key, first ingest, scheduler running, first backup) until each item is done. | should | partial: `users bootstrap` installs the starter set and onboarding probes the scheduler (`src/stonks/app/onboarding.py:264-268`); no checklist item for the first backup found | `docs/deploy.md`; product area onboarding |
| REQ-OPS-DEP-22 | The server clock is checked at start and in each health run, and the health report fails when it differs from a trusted time source by more than 2 seconds. | should | new | SCHED-1, SCHED-3 depend on the clock; the `Clock` seam in `core/` |
| REQ-OPS-DEP-23 | Retired 2026-12-06: there is no public profile (S8). Was: In the public profile, `[api].trusted_proxies` is set to Caddy, HSTS is on, `open_reads_on_loopback` is refused (REQ-ACCT-SEC-6), and Caddy limits request body size and connection rate per IP. | goal | partial | Caddy sets HSTS (`deploy/Caddyfile:14`). Source: Intent review: ASVS V3.4; Owner S8 (2026-12-06) |
| REQ-OPS-DEP-24 | The sending domain has SPF, DKIM and DMARC, and `stonks health` fails when verification mail cannot be sent. | should | new | Intent review: sign-up depends on mail; Owner S8: mail still sends verification and security notices (2026-12-06) |
| REQ-OPS-DEP-25 | The console sets only strictly necessary cookies and loads no analytics, so no consent banner is needed. A privacy policy and the legal notice the owner's country requires are linked from the landing page, sign-up and the footer. | should | new | Intent review: ePrivacy Art. 5(3), GDPR Art. 13; Owner S8: private family install (2026-12-06) |
| REQ-OPS-DEP-26 | On the local PC, `stonks serve` runs as a Windows service under WinSW: it starts at boot without anyone signing in, opens no window, applies migrations at each start, restarts after every crash without a limit (with backoff), and alerts admins after 3 crashes in an hour. | must | new | Owner OPS3 (2026-12-06) |

Note on DEP-15: the owner runs this path every day, but only the Docker path has scripted rollback. The local path gets DEP-18 so the two match.

## 2. Scheduler (SCHED)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-OPS-SCHED-1 | Jobs fire on exchange calendars with holidays, early closes and DST, and never on a weekend or holiday. | must | existing | `src/stonks/scheduling/calendar.py`; `tests/unit/test_scheduling_scheduler.py:137`; `tests/unit/test_scheduling_calendar.py` |
| REQ-OPS-SCHED-2 | Triggers are `session` (offset from open or close), `daily` (IANA zone, DST gaps run once) and `interval`. | must | existing | `src/stonks/scheduling/triggers.py`; `tests/unit/test_scheduling_triggers.py` |
| REQ-OPS-SCHED-3 | Each fire is one `scheduled_runs` row keyed by job and run key, so a fire never runs twice across restarts or two schedulers. | must | existing | `src/stonks/scheduling/runs.py:96`; `tests/unit/test_scheduling_scheduler.py:211,237` |
| REQ-OPS-SCHED-4 | Only one scheduler runs per state DB: a second one finds the lock taken and exits with code 2. | must | existing | `src/stonks/scheduling/scheduler.py:71-109`; `tests/unit/test_scheduling_scheduler.py:249` |
| REQ-OPS-SCHED-5 | At start, missed fires inside `catch_up_window_hours` (72) are handled by `catch_up` (`none`, `latest` default, `all` capped at `max_catch_up_runs`). | must | existing | `src/stonks/scheduling/scheduler.py:219-240`; `tests/unit/test_scheduling_scheduler.py:155-202` |
| REQ-OPS-SCHED-6 | A run left running by a crash is marked failed ("interrupted") at the next start. | must | existing | `src/stonks/scheduling/scheduler.py:188`; `runs.py:144`; `tests/unit/test_scheduling_scheduler.py:259` |
| REQ-OPS-SCHED-7 | A tick row left running by a dead process is closed as error at the next start of the tick host, a row from another host only after 12 hours, and the next health run clears the buy halt it caused. | must | existing | `src/stonks/production/tick.py:2147-2217`; `docs/operations.md:191` |
| REQ-OPS-SCHED-8 | A job with `deadline_minutes` that has not succeeded or skipped in time sends exactly one error alert, also across restarts. | must | existing | `src/stonks/scheduling/deadman.py:112-193`; `runs.py:272`; `tests/unit/test_scheduling_deadman.py:102` |
| REQ-OPS-SCHED-9 | A job with `ping_url_env` pings start, success or fail to an external dead-man monitor with a 5 s timeout, never raises on a ping error and never logs the full URL. | must | existing | `src/stonks/scheduling/deadman.py:42-94`; `src/stonks/scheduling/config.py:390`; `tests/unit/test_scheduling_deadman.py:60-75` |
| REQ-OPS-SCHED-10 | The scheduler runs `api`, `in_process` or `local` backends so the lake keeps one writer, and `auto` picks `api` when an API URL is set. | must | existing | `src/stonks/scheduling/backends.py`, `api_backend.py`, `in_process.py:227`; `docs/operations.md:173-183` |
| REQ-OPS-SCHED-11 | The API backend sends the token only over https, to loopback, or to trusted hosts. | must | existing | `docs/operations.md:183`; `src/stonks/scheduling/api_client.py` |
| REQ-OPS-SCHED-12 | A scheduled tick buys a ticker only when the lake holds the bar of its latest closed session, and still marks and sells when the price ingest failed. | must | existing | `docs/operations.md:161`; P12 |
| REQ-OPS-SCHED-13 | An admin can run a job now from the console, API or CLI, and each such run is audited as `schedule.run_now` with the actor. | must | existing | `src/stonks/api/routers/schedule.py:42-49`; `src/stonks/app/schedule.py:490-505` |
| REQ-OPS-SCHED-14 | The Schedule page states in one sentence whether a scheduler is running, and warns that jobs only start by hand when none is. | must | existing | `web/src/app/pages/ops/schedule.page.ts:124-132` |
| REQ-OPS-SCHED-15 | The Schedule page shows job times in the viewer's zone with the server zone in brackets. | should | existing | `web/src/app/pages/ops/schedule.page.ts:90-112` |
| REQ-OPS-SCHED-16 | Jobs for features that are off still fire and skip, carry an `off_reason`, and are folded away from Run now. | should | existing | `docs/operations.md:264`; `src/stonks/app/schedule.py:331,389` |
| REQ-OPS-SCHED-17 | A failed scheduled run of a trading job (`tick`, `live_submit`, `live_stops`) is never retried by itself and alerts once. | must | existing | `docs/operations.md:189` |
| REQ-OPS-SCHED-18 | A failed idempotent data job (`ingest_prices`, `ingest_metadata`, `calendars_refresh`, `universes_refresh`) retries up to 3 times with backoff, only while it can still finish before its deadline, and alerts once when the last try fails. | should | new | OWNER-BAR (never stall); SRE-ALERT (avoid pages for transient faults); Owner OPS4 (2026-12-06) |
| REQ-OPS-SCHED-19 | Every in-process job has a timeout (`[scheduler].job_timeout_minutes`, default 180), after which it is marked failed, alerts, and frees its slot for the next job; a job may set a shorter timeout of its own. | must | partial: global timeout exists (`src/stonks/scheduling/config.py:376`, `in_process.py:62,253`); no per-job override and no test found that a timed-out job frees the queue | OWNER-BAR |
| REQ-OPS-SCHED-20 | A long backfill, backup or lab job never delays `ingest_prices`, `tick` or `live_submit` past their deadline, because trading jobs run on a lane they do not share with research or maintenance jobs. | must | partial: `[api].max_concurrent_jobs` defaults to 2 (`src/stonks/config.py:491`) and the backfill writes through the `lake_write` lane; no priority lane for trading jobs found | OWNER-BAR; `docs/backfill.md` |
| REQ-OPS-SCHED-21 | Run now on a job that touches live orders (`live_submit`, `live_stops`, a tick with live books) needs a reason and its own typed phrase `RUN LIVE JOB`, and its confirmation names the live portfolios it affects. | must | existing | `src/stonks/app/schedule.py` (`run_now`: `RUN LIVE JOB` and a reason for `tick`, `live_submit`, `live_stops`, `algo_slices`, `options_live` while a portfolio trades real money; `live_portfolios` on each job); console `web/src/app/pages/ops/schedule.page.ts`; `tests/integration/app/test_api_schedule.py`. P41; Owner OPS8 (2026-12-06) |
| REQ-OPS-SCHED-22 | Run now refuses a job that already has a running row and tells the admin when it started. | must | new (not found in this read) | SCHED-3; OWNER-BAR (no doubled order) |
| REQ-OPS-SCHED-23 | The Schedule page lists the last 30 runs per job with state, start, duration, actor (scheduler or admin) and the plain error sentence, and admins also see `error_detail`. | should | partial: run history exists (`stonks schedule runs`, `scheduled_runs`); the per-job view and the admin-only detail split on this page were not confirmed | CLAUDE.md "Error columns" |

## 3. Backups and restore (BAK)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-OPS-BAK-1 | A backup is one folder with the state DB, the lake, Parquet bars, artifacts and a manifest of hashes and row counts. | must | existing | `src/stonks/ops/backup.py:213-286`; `tests/integration/test_ops_backup.py:80` |
| REQ-OPS-BAK-2 | A backup taken while the app runs is made by the app itself, with the lake copied in one DuckDB transaction and the state DB through SQLite online backup, so no writer stops. | must | existing | `src/stonks/ops/server_backup.py`; `tests/integration/test_ops_backup.py:107-185`; `tests/unit/test_ops_server_backup.py:49,123,130` |
| REQ-OPS-BAK-3 | A backup that finds no state DB or no lake fails, and then nothing is pruned. | must | existing | `src/stonks/ops/backup.py:569-616`; `docs/operations.md:321` |
| REQ-OPS-BAK-4 | Retention keeps the newest backup of each of the last 7 days, 4 weeks and 12 months, and always the newest one. | must | existing | `src/stonks/ops/config.py:11-20`; `tests/unit/test_ops_retention.py:20-46` |
| REQ-OPS-BAK-5 | Verify re-checks checksums, schema versions, row counts and SQLite `integrity_check`, and flags corruption and missing files. | must | existing | `src/stonks/ops/backup.py:459-536`; `tests/integration/test_ops_backup.py:223,236` |
| REQ-OPS-BAK-6 | Backup files are readable by the owner only. | must | existing | `src/stonks/ops/backup.py:658-673` |
| REQ-OPS-BAK-7 | A restore refuses a non-empty target, moves existing data aside with `--force`, keeps WAL files paired and rolls back when a move or copy fails. | must | existing | `src/stonks/ops/restore.py:60-182`; `tests/integration/test_ops_backup.py:248-316` |
| REQ-OPS-BAK-8 | A restore from the console or API needs `backups.restore` (admin, fresh second factor) and the typed phrase `RESTORE <backup id>`, and restores into a new folder without touching live data. | must | existing | `src/stonks/api/routers/backups.py:83-100`; `src/stonks/auth/policy.py:92` |
| REQ-OPS-BAK-9 | Admins can list, start and verify backups on the Schedule page, and viewers and traders see neither the list nor the actions. | must | existing | `web/src/app/pages/ops/schedule.page.ts:191,232-253`; `backups.py:37` |
| REQ-OPS-BAK-10 | The Docker install sends an encrypted restic copy off the server nightly and on each deploy, keeping 7 daily, 4 weekly and 12 monthly. | should | existing | `deploy/backup/backup.sh`; `deploy/crontab`; `docs/deploy.md` section 6; Owner S8, OPS7: the home PC is the install, the Docker and cloud path drops to should (2026-12-06) |
| REQ-OPS-BAK-11 | A disaster restore refuses a snapshot without the state DB, the lake or the artifacts of its strategies, and checks users, strategies and orders row counts after. | must | existing | `src/stonks/ops/disaster.py:112-193`; `tests/integration/test_ops_disaster_restore.py:139-229` |
| REQ-OPS-BAK-12 | A restore test runs monthly on every install into a scratch folder, fails when the state DB is missing, empty or short of rows, and deletes the scratch copy afterwards. | must | partial: Docker cron only (`deploy/crontab`, `deploy/backup/restore-test.sh`); the local PC install has no scheduled restore test | 3211 (zero restore errors) |
| REQ-OPS-BAK-13 | The local PC install sends an encrypted copy of every nightly backup to a cloud bucket (Backblaze B2 or Cloudflare R2) at least daily, and the health report fails when the newest off-machine copy is older than 48 hours. | must | new | CISA-321; `docs/deploy.md` "Backups off the machine"; only `LocalFilesystemTarget` exists (`src/stonks/ops/backup.py:162,628`); Owner OPS2 (2026-12-06) |
| REQ-OPS-BAK-14 | Off-machine targets sit behind the `BackupTarget` seam (local folder, S3 compatible, SFTP), chosen in `[backup]`, with restic kept only in deploy scripts. | should | partial: the ABC exists (`src/stonks/ops/backup.py:138-160`) with one implementation | P43, P47 |
| REQ-OPS-BAK-15 | At least one off-site copy is immutable for its retention window (bucket object lock or append-only key), so a stolen app or backup key cannot delete it. | should | new | 3211; `docs/deploy.md` "Why two files" |
| REQ-OPS-BAK-16 | Every backup copy that leaves the data disk is encrypted, with the key kept outside the backup. | must | new for the local path (the Docker restic copy is encrypted, BAK-10) | CISA-321; `src/stonks/security/crypto.py`; the state DB holds users, 2FA secrets and broker tokens |
| REQ-OPS-BAK-17 | The operations docs state the recovery point objective (at most 24 hours of data) and the recovery time objective (app back within 4 hours of a lost machine), and the monthly restore test records its duration against them. | must | new | SRE-SLO; RTS6 (business continuity); Owner OPS2: RPO 24 h, RTO 4 h (2026-12-06) |
| REQ-OPS-BAK-18 | After any restore into the live data folder, live books stay halted (buys and sells through the broker) until a reconcile of positions, open orders and tickets against the broker passes, and the admin clears the halt with a reason. | must | new | P40, P41; `docs/operations.md` "Reconciliation and drift"; `execution/drift.py` |
| REQ-OPS-BAK-19 | A restore never rewrites `known_at` or any `_versions` row, so point-in-time reads after a restore match those before it. | must | partial: restores copy whole files and check schema (`src/stonks/ops/restore.py:143`), which keeps the rows; no test asserts `_versions` parity | P12 |
| REQ-OPS-BAK-20 | Starting, verifying, pruning and restoring a backup each write an `audit_log` row with actor, backup id and outcome. | must | new: no audit call found in `src/stonks/api/routers/backups.py` or `src/stonks/app/backups.py` | P41; CLAUDE.md "Append-only state" |
| REQ-OPS-BAK-21 | A backup checks free space on its target before it starts and fails with a plain sentence naming the space needed when the target cannot hold it, leaving older backups untouched. | must | new (not found in this read) | `docs/runbooks/disk-full.md`; OWNER-BAR |
| REQ-OPS-BAK-22 | Only one backup or restore runs at a time; a second request is refused with the id of the one running. | should | new (not found in this read) | OWNER-BAR (never stall) |
| REQ-OPS-BAK-23 | A failed or missed nightly backup sends one alert to admins on every install, and the Health page shows the age of the newest verified local and off-machine backup. | must | partial: Docker scripts alert (`deploy/backup/backup.sh`); no health check for backup age found in `src/stonks/production/health.py` | CISA-321; SRE-ALERT |
| REQ-OPS-BAK-24 | The manifest records the moment of the lake copy and of the state copy, and a restore warns when they differ by more than 5 minutes, since orders in state may then point at bars the lake lacks. | should | new | P12; data correctness between the two stores |

## 4. Health and alerting (HLT)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-OPS-HLT-1 | `stonks health` checks bar freshness, stuck ticks, stuck ingests, recent ingest failures, VaR accuracy, the lab queue, broker gateways and open halts, and exits 1 when unhealthy. | must | existing | `docs/operations.md:199-213`; `tests/integration/test_health.py:31-136` |
| REQ-OPS-HLT-2 | A check that raises is reported unhealthy and never crashes the health run. | must | existing | `tests/integration/test_health.py:108` |
| REQ-OPS-HLT-3 | Freshness counts exchange holidays, so a long weekend is not stale. | must | existing | `tests/integration/test_health.py:161` |
| REQ-OPS-HLT-4 | Stale data or a stuck run opens the global operational halt on buys, and passing checks clear it. | must | existing | `tests/integration/test_health.py:136`; `src/stonks/api/routers/health.py:84-96` |
| REQ-OPS-HLT-5 | `GET /api/health/report` only reads, and never opens or clears a halt. | must | existing | `src/stonks/api/routers/health.py:43-55` |
| REQ-OPS-HLT-6 | `/api/health`, `/api/health/live` and `/api/health/ready` are open without sign-in, answer 503 naming failing checks, return the version only to signed-in callers, and put details only in the log. | must | partial: open probes exist (`src/stonks/api/routers/schedule.py:55-79`), but `/api/health` returns the version to anyone (`src/stonks/api/routers/health.py:38-40`) | `src/stonks/api/routers/schedule.py:55-79`; `tests/unit/test_scheduling_metrics.py:207-221`; Owner OPS9 (2026-12-06) |
| REQ-OPS-HLT-7 | The Health page names every check in plain words with a one-line meaning, and gives admins a link to act on a failing one. | must | existing | `web/src/app/pages/health/health-state.ts`; `docs/operations.md:213` |
| REQ-OPS-HLT-8 | The Docker host check alerts when disk passes 80%, memory 90% or load 90%, or a container is down, at most once an hour for the same problem. | should | existing | `deploy/monitor/check-host.sh:16-18,58-65` |
| REQ-OPS-HLT-9 | The health report fails when free space on the data disk is under 15% or under 20 GB, on every install, Windows included. | must | new | `docs/runbooks/disk-full.md`; SRE-GOLD (saturation); full EODHD lake on the owner PC |
| REQ-OPS-HLT-10 | Every install has an external dead-man check, so a machine that is off, asleep or crashed, or a scheduler that stopped, raises an alert within 1 hour on a trading day. | must | partial: ping URLs exist per job (`HC_PING_*`, `src/stonks/scheduling/deadman.py`), but the local guide does not set them and nothing outside the machine notices a dead scheduler | SRE-ALERT; `docs/deploy.md` section 8 |
| REQ-OPS-HLT-11 | Operational alerts (missed deadline, failed job, halt opened, backup failed, rollback) reach every admin through their own channels (push, Telegram, email), not only a single webhook. | should | partial: ops alerts go to `STONKS_NOTIFY_WEBHOOK_URL` and notifier channels; per-admin routing for ops alerts not confirmed | `docs/operations.md` "Alerts", "Push and per-user notifications"; Owner OPS6: every admin on their own channels (2026-12-06) |
| REQ-OPS-HLT-12 | Each alert says what broke, what the system already did (for example "buys halted") and links the matching runbook in `docs/runbooks/`. | should | partial: 11 runbooks exist (`docs/runbooks/`), the Health page links actions; alert text does not carry runbook links | SRE-ALERT; SRE-PM |
| REQ-OPS-HLT-13 | A failure that recovered by itself (a retry that passed, SCHED-18) is a log line and a metric, never an alert. | should | new | SRE-ALERT |
| REQ-OPS-HLT-14 | The health report fails when the scheduler heartbeat is older than 5 minutes while a scheduler is configured. | must | partial: the heartbeat and `scheduler_liveness` exist (`src/stonks/scheduling/metrics.py:533`) and onboarding uses it (`src/stonks/app/onboarding.py:268`); `check_health` does not (`src/stonks/production/health.py:57`) | SRE-GOLD; OWNER-BAR |
| REQ-OPS-HLT-15 | The same ops problem alerts at most once per hour per channel, and a burst of more than 10 ops alerts in 10 minutes is folded into one summary alert. | should | partial: host check dedupes per hour (HLT-8) and deadlines alert once (SCHED-8); no cross-source rate limit found | SRE-ALERT |
| REQ-OPS-HLT-16 | When a health problem clears, one "resolved" message goes to the channels that got the alert. | should | new (not found in this read) | SRE-ALERT |
| REQ-OPS-HLT-17 | On a fresh install with an empty lake and no strategies, the Health page shows "no data yet" with the next step for each check, never a wall of red, and opens no halt. | should | new (not verified) | first-time admin; DEP-21 |
| REQ-OPS-HLT-18 | The Health page shows when the report was made and marks it stale, with a refresh action, when it is older than 10 minutes or the API cannot be reached. | should | new (not verified) | console states (loading, stale, error) |

## 5. Observability (OBS)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-OPS-OBS-1 | Logs are structlog JSON, and cross-block actions carry a `run_id` or `tick_id`. | must | existing | `src/stonks/logging.py:18-40`; `src/stonks/scheduling/scheduler.py:314`; `tests/unit/test_logging_json.py` |
| REQ-OPS-OBS-2 | Logs never hold a secret: ping URLs, tokens and keys are redacted. | must | existing | `src/stonks/scheduling/deadman.py:13,52`; `tests/unit/test_scheduling_deadman.py:75`; `tests/unit/test_logging_http_clients.py` |
| REQ-OPS-OBS-3 | `GET /metrics` serves Prometheus text for ticks, orders, jobs, scheduled jobs, scheduler heartbeat, gateways, reconcile drift, the lab queue and the intraday engine, labelled never by account. | must | existing | `src/stonks/scheduling/metrics.py`; `src/stonks/api/routers/schedule.py:83`; `tests/unit/test_scheduling_metrics.py:36-258` |
| REQ-OPS-OBS-4 | Metrics need the scrape-only token except from loopback, and the API token is refused there. | must | existing | `docs/operations.md:223`; `src/stonks/api/deps.py` (`MetricsAccessConfig`) |
| REQ-OPS-OBS-5 | Metrics collection works on an unmigrated state DB. | should | existing | `tests/unit/test_scheduling_metrics.py:199` |
| REQ-OPS-OBS-6 | `/metrics` adds HTTP request count, error count by status class and latency histogram per route group, so the four golden signals can be read for the API. | should | new | SRE-GOLD; no request metric found in `src/stonks/scheduling/metrics.py` |
| REQ-OPS-OBS-7 | Logs rotate by size on every install, keeping at most 10 files of 50 MB, including the local PC `app.log`. | must | partial: Docker keeps 5 x 10 MB per container (`docs/deploy.md` section 8); the local start script appends to `app.log` with no rotation (`docs/deploy.md` "The start script") | OWNER-BAR (never stall on a full disk) |
| REQ-OPS-OBS-8 | Admins can read the last 500 log lines, filtered by level and `run_id`, in the console without a shell, and the view never shows another user's email or any secret. | could | new | PRODUCT.md (phone first); SRE-PM; OBS-2 |
| REQ-OPS-OBS-9 | The operator console shows the stated SLOs (PERF-6) with the current 28-day result. | should | new | SRE-SLO |
| REQ-OPS-OBS-10 | Log lines carry user ids, never emails, names or broker account numbers. | should | new (not verified) | privacy; OBS-3 (metrics already avoid accounts) |
| REQ-OPS-OBS-11 | `audit_log` rows for ops actions are kept for at least 10 years, are included in every backup, and are readable by admins in the console with filters by actor, action and date. | should | partial: `audit_log` is append-only and lives in the state DB that BAK-1 copies; retention period and console view not confirmed | P41; RTS6 (record keeping, practice only); Owner OPS10, ACCT11 (2026-12-06) |

## 6. CI and releases (CI)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-OPS-CI-1 | CI runs lint, format, a pyright gate, the Python tests in 4 shards with coverage floors, a Python 3.12 run (push to main and nightly), console lint, tests and build, and a check that the generated API client is current. | must | existing | `.github/workflows/ci.yml:16-230`; `.github/workflows/python-3-12.yml`; CONTRIBUTING.md |
| REQ-OPS-CI-2 | CI fails when combined coverage drops below 90 or a package below its floor. | must | existing | `.github/workflows/ci.yml:176-188`; `tools/coverage_gate.py` |
| REQ-OPS-CI-3 | CI runs `pip-audit` and `npm audit` with an allowlist that carries a reason and a review date, and CodeQL. | must | existing | `.github/workflows/ci.yml:303-336`; `.github/workflows/codeql.yml` (push to main and nightly); CONTRIBUTING.md |
| REQ-OPS-CI-4 | CI builds the image and smoke-tests it, validates every Compose profile, runs shellcheck and Terraform validate, on every push to main and on pull requests that change their inputs. | must | existing | `.github/workflows/ci.yml:74-90,320-380` |
| REQ-OPS-CI-5 | Console journeys run headless in sharded e2e on each push to main and on pull requests that touch code. | must | existing | `.github/workflows/e2e.yml:5-6,112` |
| REQ-OPS-CI-6 | Every console page passes axe on desktop and phone widths with no sideways scroll. | must | existing | `tests/e2e/test_accessibility.py:1-2,130` |
| REQ-OPS-CI-7 | A weekly soak runs a simulated quarter and a DST switch, and weekly mutation testing runs on the core money code. | should | existing | `.github/workflows/soak.yml:10`; `tests/soak/test_soak.py:20,67`; `.github/workflows/mutation.yml:150` |
| REQ-OPS-CI-8 | A release tag builds amd64 and arm64 images with SBOM and signed provenance, and fails when the tag is not on main or does not match `pyproject.toml`. | must | existing | `.github/workflows/release.yml:13,34-37,88-93`; `docs/deploy.md` section 3 |
| REQ-OPS-CI-9 | Each release publishes the CHANGELOG section as release notes. | should | existing | `.github/workflows/release.yml`; CONTRIBUTING.md "Releases" |
| REQ-OPS-CI-10 | Dependabot opens grouped update PRs weekly for every ecosystem. | should | existing | `docs/deploy.md` section 4 |
| REQ-OPS-CI-11 | The docs site builds from main on each push. | could | existing | `.github/workflows/docs.yml` |
| REQ-OPS-CI-12 | The deploy verifies the image's provenance attestation before it runs the image. | should | new | SLSA (Build L2 consumer check) |
| REQ-OPS-CI-13 | A small report gives the four DORA numbers per month: releases, lead time from merge to running, share of releases rolled back or hot-fixed, and time to restore after a failed release. | could | new | DORA |
| REQ-OPS-CI-14 | A release whose migrations cannot be undone, or that writes DuckDB 2.0-only files, is marked as such in its CHANGELOG section and release notes. | must | partial: SemVer rule (CONTRIBUTING.md); no marker for one-way migrations | CLAUDE.md (DuckDB 2.0 files unreadable by 1.5); the backup-before-upgrade part lives in DEP-16 |
| REQ-OPS-CI-15 | Default test runs make no network call outside loopback. | must | existing | CLAUDE.md "Hermetic default runs"; P48 |
| REQ-OPS-CI-16 | CI runs every migration from an empty DB and from a copy of the previous release's schema, and fails when either path errors. | should | new (not verified) | DEP-4, DEP-16 (upgrade safety) |

## 7. Performance and capacity (PERF)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-OPS-PERF-1 | Capacity is measured and published for 1, 5 and 20 traders: tick seconds, lab seconds per preset, memory and API latency. | should | existing | `docs/capacity.md:26-90` |
| REQ-OPS-PERF-2 | A tick with 20 strategies and 1 portfolio, or 5 strategies and 20 portfolios, finishes within 5 seconds on the reference machine. | must | partial: measured once on synthetic data (2.13 s and 1.33 s, `docs/capacity.md:42-48`); no gate keeps it true (PERF-7) | `docs/capacity.md` |
| REQ-OPS-PERF-3 | API p95 latency stays under 100 ms with 4 clients while a lab run is active. | should | partial: measured once (50 ms, `docs/capacity.md:75-79`); no gate | `docs/capacity.md` |
| REQ-OPS-PERF-4 | Heavy lab work can run on a separate worker with its own CPU and memory limits and a quarter of the API's CPU weight. | should | existing | `docs/deploy.md` section 10; `tests/unit/test_deploy_lab_worker.py` |
| REQ-OPS-PERF-5 | Lab pools are capped by `max_workers` and by `worker_memory_gb`, so a wide universe never runs the machine out of memory. | must | existing | `docs/operations.md:306-307`; P45 |
| REQ-OPS-PERF-6 | Written SLOs exist for: tick finished by its deadline on 99% of sessions per quarter, price ingest by its deadline on 99%, and API availability 99.5% in market hours, each measured on the owner's home PC; a spent error budget warns admins and does not block a release. | should | new | SRE-SLO; SRE-EBP; Owner OPS5, PERF (2026-12-06) |
| REQ-OPS-PERF-7 | CI fails when the tick benchmark is more than 25% slower than the stored baseline. | could | new | `docs/capacity.md`; DORA (change failure) |
| REQ-OPS-PERF-8 | Capacity is re-measured on the full EODHD lake and the owner PC, and `docs/capacity.md` states the lake size, backup time and restore time there. | should | new | `docs/capacity.md` (synthetic data only); BAK-17 |
| REQ-OPS-PERF-9 | Health, Schedule and Halts pages show first content within 2 s on a phone over Tailscale with a mid-range 4G link, and a slow API shows a loading state, never a blank page. | should | new (not measured) | PRODUCT.md (phone first) |
| REQ-OPS-PERF-10 | A backup of the full lake on the owner PC finishes within 1 hour and never stops the API from answering health and order pages (p95 under 500 ms during the backup). | should | new | BAK-2; PERF-8 |
| REQ-OPS-PERF-11 | A load target for open sign-up is written down (concurrent signed-in people and requests a second on the home PC), and a load test proves sign-in, Today and the tick stay inside their budgets at that target. | should | new | Intent review: never stall |

## 8. Cross-cutting rules applied to OPS (XC)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-OPS-XC-1 | Never crash: a failing check, ping, notifier or metric source is logged and contained, and the scheduler loop keeps running. | must | existing | `tests/unit/test_scheduling_deadman.py:75,153`; `tests/integration/test_health.py:108` |
| REQ-OPS-XC-2 | Never stall: every outbound HTTP client and every job, probe and backup call has a timeout, enforced by a unit test that fails on an HTTP client built without one. | must | partial: server backup timeout (`tests/unit/test_ops_server_backup.py:67`), job timeout (SCHED-19), pinger timeout (`deadman.py:76`); no test that checks every client | OWNER-BAR |
| REQ-OPS-XC-3 | Point in time: scheduled runs use the session date as `as_of`, catch-up runs keep the missed session's date, and a tick refuses an `as_of` older than its latest snapshot. | must | existing | `docs/operations.md:59,165,187`; P12 |
| REQ-OPS-XC-4 | Vendor-agnostic: dead-man pings, backup targets and metrics sit behind seams (`Pinger`, `BackupTarget`, Prometheus text), and no vendor name appears in a table or metric name. | must | existing | `src/stonks/scheduling/deadman.py:42`; `src/stonks/ops/backup.py:138`; P43, P47 |
| REQ-OPS-XC-5 | Mobile first: Health, Schedule, Halts and Data quality pages work at 360 px with 44 px targets, and Run now and Back up now are reachable on a phone. | must | existing | `tests/e2e/test_accessibility.py:43-47,130`; PRODUCT.md |
| REQ-OPS-XC-6 | Roles: viewers and traders can read health and the schedule, only admins run jobs, start or verify backups, change settings or run health; restore and settings changes also need a fresh second factor. | must | existing | `src/stonks/auth/policy.py:91-113`; `src/stonks/api/routers/schedule.py:33-47`; `backups.py:37,87` |
| REQ-OPS-XC-7 | Paper vs live: every ops view that lists runs, halts or tickets marks live items with the LIVE stamp, and an operation that can affect live orders (deploy, restore, restart, Run now on a live job) names that impact in its confirmation. | must | partial: LIVE stamps exist in the console; Run now and deploy confirmations do not name live impact (SCHED-21, DEP-17) | PRODUCT.md "Real money is never ambiguous" |
| REQ-OPS-XC-8 | Every human ops action (Run now, settings change, halt clear, backup start, verify, prune and restore, deploy override) leaves an `audit_log` row with actor, time and, for actions that change state, a reason. | must | partial: Run now audited without a reason (`app/schedule.py:490`); settings reset and halts need a reason (P41); backup actions are not audited (BAK-20) | P41 |
| REQ-OPS-XC-9 | Secrets never sit in TOML, the image, logs or git, and console settings overrides never hold one. | must | existing | CLAUDE.md "Secrets never land in git"; `docs/deploy.md` section 2 |
| REQ-OPS-XC-10 | After any incident that stopped trading or lost data, a short blameless note (what, impact, cause, fix, follow-up) is filed under `docs/incidents/` within 7 days. | could | new | SRE-PM; RTS6 (annual review of controls) |
| REQ-OPS-XC-11 | Once a year a dated record is filed of a review of live controls, business continuity and the restore test, using the kill switch drill record and the soak report. | could | new | RTS6; `stonks halts drill`, `stonks live soak-report` |
| REQ-OPS-XC-12 | Accessibility: every ops state (healthy, failing, stale, running, halted) is given in text and an icon as well as colour, and status changes on Health and Schedule are announced to screen readers through a polite live region. | should | partial: axe passes (CI-6); text-not-only-colour and live regions not confirmed | WCAG 2.2 SC 1.4.1, 4.1.3 |
| REQ-OPS-XC-13 | A full disk, a locked lake file or a lost DB connection fails the running job with a plain sentence, leaves the lake and state DB readable, and never leaves a `scheduled_runs` or `ingest_runs` row in `running`. | must | partial: interrupted runs are closed at next start (SCHED-6); no test with a full disk or a locked lake found | OWNER-BAR; `docs/runbooks/disk-full.md` |
| REQ-OPS-XC-14 | Interactions: a backup, upgrade or restore pauses the in-app backfill and the intraday engine first and resumes them after, and the backfill call budget is not spent by catch-up runs after downtime beyond the configured daily budget. | should | partial: backfill pause exists (`stonks ingest backfill pause`); no ops step calls it automatically | `docs/backfill.md`; DEP-16 |

## Conflicts resolved

- P49 now exists in `docs/principles.md` (PR #101); OWNER-BAR in this file means P49. Owner decisions of 2026-12-06 are in [decisions.md](decisions.md).
- The Docker path has scripted deploy, rollback, off-server backup, restore test and host checks; the owner's real install (local PC) has none of them scripted. The Docker items stay "existing", and the local path gets its own items (DEP-15, DEP-16, DEP-18, DEP-20, BAK-12, BAK-13, BAK-16, BAK-23, HLT-9, HLT-10, OBS-7) so the gap is visible.
- SCHED-17 (never retry) and SCHED-18 (retry) no longer clash: SCHED-17 now names the trading jobs only, and SCHED-18 the idempotent data jobs, with retries only while the deadline can still be met.
- DEP-16 and CI-14 both asked for a backup before upgrade. CI-14 now covers only the release-note marker; the backup lives in DEP-16, and DEP-18 is the script that implements DEP-16.
- DEP-19 (version visible) and HLT-6 (open probes carry no details): `/api/health` without sign-in already returns the version. The owner chose to hide it from unsigned callers (OPS9), so HLT-6 is now partial.
- 3-2-1 asks for two media types. The cloud setup uses disk plus object storage; the local PC uses one disk. BAK-13 requires an off-machine copy, which also gives a second medium.
- SRE practice suggests SLO-based alerting; the codebase alerts on fixed deadlines. Keep deadlines (they match the trading day) and add SLO reporting (OBS-9, PERF-6) on top.
- PERF-2 and PERF-3 were "existing" on a single synthetic measurement. Now partial until a gate (PERF-7) keeps them true.

## Out of scope

- Multi-region, high availability or a second live server. One machine is the design (`docs/deploy.md`).
- Kubernetes, Helm or a managed database.
- A hosted log platform or paid APM. Prometheus text and JSON logs are the contract.
- Formal regulatory compliance (MiFID II RTS 6, EU DORA, SEC rules). Stonks is not a broker or an investment firm. Each person trades their own broker account. Those sources are used as practice only. The owner confirmed the legal check before sign-up (S3).
- Broker-side operations (IB Gateway login, reconcile logic, stops): covered by the live trading area. Only their health, metrics and the post-restore halt (BAK-18) appear here.
- Backfill phases and data quality rules: covered by the data area. Only the pause interaction (XC-14) appears here.
- Sign-in, 2FA and roles themselves: covered by the accounts area. This file only states which role may do each ops action.


## Changes after review

- Added: DEP-20 (keep the PC awake), DEP-21 (first-time setup checklist), DEP-22 (clock check), SCHED-21 (live Run now needs reason and phrase), SCHED-22 (no double Run now), SCHED-23 (run history view), BAK-20 (audit backup actions), BAK-21 (space check), BAK-22 (one backup at a time), BAK-23 (backup age alert), BAK-24 (lake and state copy times), HLT-14 (scheduler heartbeat in health), HLT-15 (alert storm limit), HLT-16 (resolved message), HLT-17 (empty install), HLT-18 (stale report), OBS-10 (no PII in logs), OBS-11 (audit retention), CI-16 (migration paths), PERF-9 (phone load), PERF-10 (backup on the full lake), XC-12 (accessibility of states), XC-13 (full disk and locked lake), XC-14 (backfill and engine pause).
- Status fixes: SCHED-19 (the timeout is configurable, `job_timeout_minutes`; only per-job override and test missing), PERF-2 and PERF-3 (existing to partial), BAK-16 (should to must, encryption of copies off the data disk).
- Testability fixes: DEP-16 ("runs well" to one trading day of health runs), XC-2 (a unit test over HTTP clients), XC-10 and XC-11 (a filed record), SCHED-18 (deadline bound).
- De-duplication: CI-14 narrowed, SCHED-17 narrowed, OBS-9 points at PERF-6 for the numbers.
- P49 replaced by OWNER-BAR throughout.
