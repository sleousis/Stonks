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
```

## The table

| Rule | Records | Personal data | Kept | Removed by |
| --- | --- | --- | --- | --- |
| `audit_log` | `audit_log` (state) | yes | at least 10 years (`records_years`) | nothing. Append only, never pruned. It survives an account's erasure under the pseudonymous user id and is in every backup of the state file. |
| `trade_and_tax_records` | `orders`, `fills`, `portfolio_cash_flows`, `tax_lot_picks`, `corporate_action_ledger` (state) | yes | at least 10 years (`records_years`) | nothing. Never pruned, kept under the pseudonymous user id after an erasure. |
| `log_files` | `*.log` files in `log_dirs` (default: `logs/` and `engine/` next to the state file) | yes | 90 days (`log_days`) | the retention job. Container logs are rotated by Docker (10 MB, 5 files). |
| `quarantined_bars` | `quarantined_bars` (lake) | no | 2 years (`quarantine_days`) | the retention job |
| `ingest_runs` | finished `ingest_runs` rows (lake) | no | 2 years (`ingest_run_days`) | the retention job. A running row is never pruned. |
| `assistant_chats` | `assistant_conversations` with their messages and files, reported answers in `assistant_cases` (state) | yes | 180 days after the last message (`[assistant] retention_days`, or the days the person chose), 7 days in Recently deleted (`deleted_retention_days`). A pinned chat stays. A file that was never sent goes after 7 days. A reported answer goes after 180 days unless an admin made it an eval case, which holds no personal data. | the daily `assistant_purge` job on the server (04:30 UTC), which never cuts a running answer. It leaves a line with the chat id and counts, no text. |
| `option_quotes` | end-of-day `option_quotes` rows (lake) | no | every day by default. Set `option_quote_days` to keep only that many days. | the retention job, once `option_quote_days` is set. `stonks db info` shows the rows and size per underlying. |
| `slo_samples` | `slo_api_slots` (state): whether the API answered, per five minutes of market hours | no | 400 days (`slo_sample_days`) | the retention job |
| `dormant_accounts` | `users` (state) | yes | until 24 months without a sign-in (`dormant_months`), then 30 days after a warning (`dormant_grace_days`) | the retention job: a warning first, the erasure later |

Two rules live elsewhere:

- Accounts never confirmed are deleted after 7 days by the `account_cleanup`
  job ([signup.md](signup.md)).
- Backups follow `[backup.retention]` (7 daily, 4 weekly, 12 monthly).

## What is never pruned

- **Bars.** The lake's bars (`bars`, the Parquet store, the `prices` view)
  are the owner's data. No rule may name them; a test enforces it.
- **The bar revision log** (`bar_revisions`), kept for point in time
  research (P12).
- Strategies, lab runs and their artifacts.

## Dormant accounts

1. An account with no sign-in for 24 months is dormant. Admins are left
   out: they run the install.
2. The job stamps `users.dormant_warned_at`, writes `account.dormant_warned`
   to the audit log and notifies the person (push, Telegram or email, as
   they set it).
3. If the person signs in, the warning lapses.
4. 30 days after the warning, the account is erased the way a person
   deletes their own: the personal data goes, the audit log and trade and
   tax records stay under the pseudonymous id. A live portfolio or open
   orders block the erasure; the job reports it as `blocked`.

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
quarantine_days = 730
ingest_run_days = 730
dormant_months = 24
dormant_grace_days = 30
```

Run it by hand: `uv run stonks retention run [--dry-run]` (stop `stonks
serve` first, it holds the lake), or `POST /api/ops/retention` as an admin.
`uv run stonks retention show` prints the table with the current settings.
