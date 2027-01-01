# Retention

How long Stonks keeps each kind of record, and what removes it. The owner
set these on 2026-12-06 (decisions ACCT11, DATA10, QUAL8 in
[requirements/decisions.md](requirements/decisions.md)).

The daily `retention` job (04:45 UTC) applies the table. Each row is one
rule in `src/stonks/retention/rules/`. A rule that fails is reported and
the others still run. Settings live under `[retention]`.

```mermaid
flowchart LR
  job[retention job, daily] --> state[(state file)]
  job --> lake[(lake)]
  job --> files[log files]
  state --> keep[audit log, trades, tax: kept 10 years]
  state --> dormant[dormant accounts: warn, then erase]
  lake --> prune[quarantined bars, ingest runs: 2 years]
  files --> logs[logs: 90 days]
  state --> signin[sign-in records: 90 days]
  state --> engine[engine telemetry: 365 days]
  state --> runs[scheduler runs: 120 days, idle ones 7]
  state --> daily[feed and alerts: 180 days, use counters: 90]
```

## The table

| Rule | Records | Personal data | Kept | Removed by |
| --- | --- | --- | --- | --- |
| `audit_log` | `audit_log` (state) | yes | at least 10 years (`records_years`) | nothing. Append only, never pruned. It survives an account's erasure under the pseudonymous user id and is in every backup of the state file. |
| `trade_and_tax_records` | `orders`, `fills`, `portfolio_cash_flows`, `tax_lot_picks`, `corporate_action_ledger`, `corporate_action_revisions`, `tax_year_data`, `tax_files` (state) | yes | at least 10 years (`records_years`) | nothing. Never pruned, kept under the pseudonymous user id after an erasure. |
| `log_files` | `*.log` files in `log_dirs` (default: `logs/` and `engine/` next to the state file) | yes | 90 days (`log_days`) | the retention job. The app's own log file (`[logging] file`) drops old lines itself. Docker rotates container logs by size (50 MB, 10 files), and `deploy/scripts/prune-container-logs.sh` clears lines by age every day. |
| `login_attempts` | `login_attempts` (state) | yes | 90 days (`sign_in_days`, at least 90) | the retention job |
| `ended_sessions` | signed-out and expired `sessions` (state) | yes | 90 days after the sign-out or the expiry (`sign_in_days`) | the retention job |
| `expired_api_tokens` | `api_tokens` past their expiry (state) | yes | 90 days after the expiry (`sign_in_days`) | the retention job. A revoked token that has not expired is kept, because its row revokes the token again after a restore from an older backup. |
| `intraday_snapshots` | five-minute `intraday_snapshots` (state) | yes | 365 days (`engine_telemetry_days`) | the retention job. End-of-day snapshots are not touched. |
| `engine_status` | `engine_status` rows with their latency samples (state) | no | 365 days after the engine's last sign of life (`engine_telemetry_days`) | the retention job. A running engine's row is always fresh, so it stays. |
| `quarantined_bars` | `quarantined_bars` (lake) | no | 2 years (`quarantine_days`) | the retention job |
| `ingest_runs` | finished `ingest_runs` rows (lake) | no | 2 years (`ingest_run_days`) | the retention job. A running row is never pruned. |
| `assistant_chats` | `assistant_conversations` with their messages, files and share links, reported answers in `assistant_cases` (state) | yes | 180 days after the last message (`[assistant] retention_days`, or the days the person chose), 7 days in Recently deleted (`deleted_retention_days`). A pinned chat stays. A temporary chat goes 5 minutes after its last answer (`reattach_window_seconds`), swept every 30 seconds by the server. A file that was never sent goes after 7 days. A reported answer goes after 180 days unless an admin made it an eval case, which holds no personal data. | the daily `assistant_purge` job on the server (04:30 UTC), which never cuts a running answer. It leaves a line with the chat id and counts, no text. |
| `lab_jobs` | finished lab jobs in `jobs` (state): lab runs, sweeps, backtests, verify, signal IC, Studio runs, with their stored result and progress tree | yes | 180 days after the job ends (`lab_job_days`) | the retention job. A pruned job answers "job expired". The trial ledger rows the run wrote (`lab_runs`, `lab_trials`) are kept forever. Other jobs go after 30 days through the `api_housekeeping` job. |
| `option_quotes` | end-of-day `option_quotes` rows (lake) | no | every day by default. Set `option_quote_days` to keep only that many days. | the retention job, once `option_quote_days` is set. `stonks db info` shows the rows and size per underlying. |
| `slo_samples` | `slo_api_slots` (state): whether the API answered, per five minutes of market hours | no | 400 days (`slo_sample_days`) | the retention job |
| `scheduled_runs` | `scheduled_runs` (state): one row for each time the scheduler started a job | no | 120 days (`scheduled_run_days`). 7 days when a job that fires all day had nothing to do (`skipped_run_days`), which is most of the about 2,500 rows a day. Kept whatever their age: every run that could send, change or cancel an order (the trading run, ticket submits, stops, sliced orders, live options, the regular investing plans, the kill switch's cancels, the engine's start and stop), a run that still runs, a run that passed on a retry (a metric counts them), and per job the newest run and the newest success. | the retention job |
| `deadline_alerts` | `scheduler_deadline_alerts` (state): the note that a missed deadline was told, so it is told once | no | 120 days (`scheduled_run_days`) | the retention job |
| `usage_counters` | `usage_counters` (state): a person's use per day, such as vendor credits and chat messages | yes | 90 days (`usage_counter_days`) | the retention job. Only today's counter is ever read. |
| `unpicked_signals` | `signals` (state): the score a strategy gave each ticker each day | no | every day by default. Set `signal_days` to keep the scores of names it did not pick only that long. Always kept: a name the model book held, a day with an entry, an exit or another change, and the newest day of each strategy. | the retention job, once `signal_days` is set. The score history on a ticker's page gets shorter. |
| `undo_deletes` | `undo_deletes` (state): a copy of a watchlist, price alert, saved screen or screen alert a person just deleted | yes | 15 minutes after the delete, so Undo can put the item back | the next delete, else the retention job. A copy past its time can never be put back, and an account's erasure takes the copies with it. |
| `dormant_accounts` | `users` (state) | yes | until 24 months without a sign-in or token use (`dormant_months`), then 30 days after a warning (`dormant_grace_days`) | the retention job: a warning email first, the erasure later |

Five rules live elsewhere:

- The feed, the alerts for admins and what was sent for them (`alerts`,
  `notification_outbox`, `notification_deliveries`) are deleted after 180
  days by the `account_cleanup` job
  ([operations.md](operations.md#retention-and-clearing-the-feed)).
- Raw trades and quotes (`data/raw_trades`) keep at most `[raw_trades]
  max_days` (90) and `max_gb` (50). The store drops its oldest days itself
  ([raw-trades.md](raw-trades.md)).
- Spent and expired email links (`account_tokens`) are deleted after 30
  days by the `account_cleanup` job.
- Accounts never confirmed are deleted after 7 days by the `account_cleanup`
  job ([signup.md](signup.md)).
- Backups follow `[backup.retention]` (7 daily, 4 weekly, 12 monthly).
  A backup keeps what was in the data when it was taken, deleted chats
  included, until this rotation removes it. A restore purges again the
  chats purged after the backup, unless the admin asks to keep them.

## What is never pruned

- **Bars.** The lake's bars (`bars`, the Parquet store, the `prices` view)
  are the owner's data. No rule may name them; a test enforces it.
- **The bar revision log** (`bar_revisions`), kept for point in time
  research (P12).
- **The old volumes of a volume correction** (`repairs/daily_volume` next to
  the lake). Delete them by hand once you are sure of the correction.
- Strategies, lab runs and their artifacts.
- **What the trading runs did and why.** `tick_runs` (with the limits in
  force), `portfolio_runs`, `risk_snapshots`, `position_attribution`,
  `signal_events`, `shadow_decisions` and `shadow_portfolio_snapshots` are
  the record behind the performance figures. `reconcile_reports` is append
  only.
- **When your alerts fired** (`price_alert_events`, `screen_alert_events`).
  The console counts them and shows the last time.

## Dormant accounts

1. An account with no sign-in and no API token use for 24 months is
   dormant. Admins are left out: they run the install. Disabled accounts
   are left out too: their owner cannot sign in to keep them.
2. The job emails the person at their account address, even when email
   alerts are off, and tells them on their other channels. With the email
   queued it stamps `users.dormant_warned_at` and writes
   `account.dormant_warned` to the audit log. Without email on this server
   nobody is warned, so nothing is erased: the job reports `not_warned`.
   When the mail server never took the email, the job sends the warning
   again after the 30 days and they start anew.
3. If the person signs in or uses an API token, the warning lapses.
4. 30 days after the warning, the account is erased the way a person
   deletes their own: the personal data goes, the audit log and trade and
   tax records stay under the pseudonymous id. A live portfolio or open
   orders block the erasure; the job reports it as `blocked`. A last email
   says that the account is gone.

Any erasure keeps shared data. Bars, ingest runs and the rest of the lake
are global, so an erasure never touches them. Universes the person made
pass to an admin (the one who deleted the account, else the longest-serving
active admin) and keep their sharing switch, because lab runs, screens and
the daily tick may name them. The `account.deleted` audit row lists them.

## Settings

```toml
[retention]
enabled = true
records_years = 10       # at least 10
log_days = 90
log_dirs = []            # empty: logs/ and engine/ next to the state file
sign_in_days = 90        # login attempts, ended sessions, expired API tokens
engine_telemetry_days = 365  # intraday P&L snapshots, stopped engines
quarantine_days = 730
ingest_run_days = 730
scheduled_run_days = 120     # at least 100: the service levels count a quarter
skipped_run_days = 7         # a job that fires all day and had nothing to do
usage_counter_days = 90      # daily use per person
signal_days = 0              # scores of names not picked, 0 keeps every day
dormant_months = 24
dormant_grace_days = 30
```

Run it by hand: `uv run stonks retention run [--dry-run]` (stop `stonks
serve` first, it holds the lake), or `POST /api/ops/retention` as an admin.
`uv run stonks retention show` prints the table with the current settings.
