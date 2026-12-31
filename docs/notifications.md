# Notifications

How an alert travels from the code that raises it to a person's phone,
inbox, Telegram chat or webhook. The tables on this page are made from the
code by `uv run python -m tools.notify_tables`, and a test fails when they
are stale.

```mermaid
flowchart LR
    P[Producer] -->|Event| R[Router]
    R --> F[Feed row, always]
    R --> O[Outbox and one delivery per channel]
    O --> W[Delivery worker]
    W --> C[Push, email, Telegram, webhook]
```

## The path of one alert

1. A producer publishes an `Event`: a category, a level, an urgency, an
   audience and often a dedupe key (`src/stonks/notify/events.py`).
2. The router writes a feed row for each person in the audience, always,
   and queues one delivery per channel the person has on
   (`src/stonks/notify/router.py`).
3. The delivery worker sends what is due (`src/stonks/notify/worker.py`).

## Rules the worker keeps

- **Urgent first.** Each pass claims `high` urgency rows before `normal`
  and `low` ones.
- **Too old is not sent.** A row older than its category's time below ends
  `expired`. After an outage or a restore every stale row expires at once,
  and each person gets one feed note: "N notifications were not delivered
  while delivery was down".
- **Bursts are summed up.** After 5 messages of one category to one person
  on one channel within 10 minutes, the rest of that window waits and goes
  out as one "N more notifications" message. Each event keeps its own feed
  row. `high` urgency is never held. The limits are
  `STONKS_NOTIFY_BURST_LIMIT` and `STONKS_NOTIFY_BURST_WINDOW_MINUTES`.
- **Quiet hours.** `low` and `normal` rows wait for the end of the
  person's quiet hours and go out as one "N notifications while you were
  away" message.
- **Paused or muted.** While a person pauses alerts from the bell, or
  mutes a strategy, anything below `high` gets its feed row and no delivery.
- **Telegram is paced.** At most 25 messages a second across chats and one
  a second per chat. A message over the limit goes back to the outbox with
  no attempt counted. A 401 means Telegram refused the bot token: admins
  get one alert and nothing is sent there until the token changes or
  Telegram takes it again.
- **Cancelled, not failed.** A row for a disabled person, a channel they
  turned off, or a device or chat that is gone ends `cancelled`. Disabling
  or enabling an account cancels everything still queued for it, so a
  person who comes back gets no backlog.

## Languages

Each person reads notifications and account emails in the language of their
profile. Write the text in English and add its Greek to
`src/stonks/i18n/notifications_el.json`, `emails_el.json` or, for an API
error, `errors_el.json`. A changing part is `{0}`, `{1}` in both. A sentence
with no Greek goes out in English, and `tests/unit/test_server_words.py`
fails until it has one. `uv run python -m tools.server_words --unread` lists
the texts the check cannot read. Bot replies on Telegram are English only.

## Seeing what happened

- A person lists their own deliveries of the last 30 days on the alert
  settings page (`GET /api/notifications/deliveries`): channel, status,
  tries, when it went out or ended, and why it did not go. The channel's
  own error text stays on the server.
- The health report shows what waits, what was given up and whether a
  worker runs. When no delivery went out for 30 minutes while one was due
  (`[health] delivery_stalled_minutes`), the `notification_stalled` check
  fails and every admin gets a system alert.

## Categories

Urgency `high` skips quiet hours, mutes, daily summaries and bursts, and
falls back to the fallback channels when the person has no push device. An
event at level `error` is `high` whatever its category. A `high` event
about a paper portfolio goes out `normal`.

<!-- BEGIN generated: notification categories -->
| Category | Default urgency | Worth sending for | Channels on by default | Fallback when urgent and no push device |
| --- | --- | --- | --- | --- |
| `signal` | normal | 12 h | telegram, webpush | email, telegram, webhook |
| `order` | normal | 24 h | telegram, webpush | email, telegram, webhook |
| `risk` | high | 24 h | telegram, webpush | email, telegram, webhook |
| `system` | normal | 24 h | telegram, webpush | email, telegram, webhook |
| `price_alert` | normal | 12 h | telegram, webpush | email, telegram, webhook |
| `event_alert` | normal | 24 h | telegram, webpush | email, telegram, webhook |
| `screen_alert` | normal | 24 h | telegram, webpush | email, telegram, webhook |
| `briefing` | normal | 12 h | telegram, webpush | email, telegram, webhook |
| `fill` | normal | 24 h | telegram, webpush | email, telegram, webhook |
| `deploy` | normal | 24 h | telegram, webpush | email, telegram, webhook |
<!-- END generated: notification categories -->

## Producers

Every place in the code that publishes a notification. Urgency `default`
means the producer names none and the category's default applies. A new
producer gets a row in `src/stonks/notify/producers.py`, or
`tests/unit/test_notify_tables.py` fails.

<!-- BEGIN generated: notification producers -->
| Producer | What | Category | Level | Urgency | Audience | Dedupe key |
| --- | --- | --- | --- | --- | --- | --- |
| `access_alerts/watch.py` | unusual sign-in or access pattern | system | warning | high | admins | `access:{signal}:{hour}` |
| `accounts/data_export.py` | your data export is ready | system | info | default | users | none |
| `accounts/retirement.py` | a retired strategy needs your choice | order | warning | default | users | `retirement_choice:{id}:{ask or reminder}` |
| `app/access_requests.py` | someone asks for trader access, or the answer is no | system | info | default | admins, users | `access_request:{id}:{sent at}`, `access_request:{id}:declined` |
| `app/assistant.py` | the assistant's model is down | system | warning | default | admins | `assistant-model:{key}:{day}` |
| `app/assistant_tasks.py` | a task you set up has an answer, could not finish or did not run | briefing | info | default | users | `assistant-task:{run}` or `assistant-task-missed:{day}` |
| `app/briefings.py` | the morning briefing, or that it could not be written | briefing | info | default, low | users | `briefing:{kind}:{day}`, `briefing_failed:{kind}:{day}` |
| `app/briefings.py` | the briefing model is down | system | warning | default | admins | `briefing_model_down:{day}` |
| `app/deploys.py` | automatic updates of the app | deploy | info, warning, error | default, high | admins | `deploy:{deploy id}:{kind}` |
| `app/housekeeping.py` | an API token expires soon | system | info | default | users | `token_expiry:{token id}` |
| `app/lab_jobs.py` | your lab run, backtest, data update or other long job finished or stopped | system | info, warning | default | users | `lab_finished:{job}` |
| `app/lab_stalls.py` | a lab job stalled | system | warning | default | users, admins | `lab_stall:{job id}` |
| `app/notifications.py` | the test notification | system | info | high | users | `test_notification:{minute}` |
| `app/pnl_agreement.py` | two P&L figures disagree | system | warning | default | admins | `pnl_agreement:{portfolio}:{day}` |
| `app/services.py` | jobs stopped on low app memory | system | error | high | admins | none |
| `app/strategies.py` | someone reported a strategy | system | warning | default | admins | `strategy_report:{strategy}:{user}:{day}` |
| `app/stream_host.py` | prices are end of day, no real-time prices with this data key | system | info | default | users | `live-prices:{reason}` |
| `app/system_settings.py` | a circuit breaker was loosened | risk | error | high | admins | none |
| `assistant/ready_notice.py` | your assistant answer or drafted order is ready | briefing | info | default | users | `assistant-ready:{turn}` |
| `auth/notices.py` | account security notices | system | warning | high | users | none |
| `calendars/alerts.py` | earnings, dividends and economic releases | event_alert | info | low | users | `event:{kind}:{ticker}:{date}[:{event id}]` |
| `connections/exchange_checks.py` | an exchange key can withdraw or was not checked, or the EU register stops new buys | risk | warning, error | normal, high | users | `exchange_key:{connection id}:{day}`, `exchange_register:{exchange}:{day}` |
| `engine/crash_guard.py` | the intraday engine crashed too often | risk | error | default | admins | `engine-crash-limit:{minute}` |
| `engine/order_words.py` | an intraday order was rejected | order | warning | high | owner | `engine-rejected:{portfolio}:{day}:{ticker}:{side}` |
| `engine/parity.py` | the replay of an intraday day decided something else | risk | warning | default | owner | `intraday-parity:{portfolio}:{day}` |
| `futures/paper.py` | a paper futures roll did not finish | risk | error | high | owner | `futures:roll:{portfolio}:{symbol}:{day}` |
| `ingest/data_plan.py` | a data plan ends soon | system | warning, error | default | admins | `data_plan_end:{source}:{ends}:{mark}` |
| `lifecycle/stale.py` | a new model fit still waits for a decision | system | warning | default | admins | `stale_candidate:{strategy}:v{version}` |
| `notify/__main__.py` | a test sent from the shell | system | info | high, normal | users | none |
| `notify/bridge.py` | operations alerts (health, trading runs, jobs) | system | info, warning, error | default | admins | `ops:{key}` |
| `notify/digest.py` | the daily summary of a category | signal, order, risk, system, price_alert, event_alert, screen_alert, briefing, fill, deploy | info | normal | users | none |
| `notify/router.py` | a strategy signal | signal | info | default, low, normal, high | subscribers | `signal:{strategy}:{ticker}:{kind}:{as of}` |
| `ops/restored_tokens.py` | your API tokens after a restore | system | info | default | users | `restore:{backup id}:{time}` |
| `options/live/notices.py` | option orders and option events | order, risk | warning | normal, high | owner | `option_ticket:{portfolio}:{key}:{status}`, `option_event:{order}` |
| `options/live/run.py` | an options check on a live book | risk | warning, error | high | owner | `options:{key}:{portfolio}:{as of}` |
| `plans/messages.py` | a plan date is due, was worked or was missed, or a share stopped trading | order | info, warning | low, normal | users | `plan:{id}:{due date}`, `plan:{id}:missed:{due date}` |
| `platform_alerts/service.py` | platform alerts and when they clear | system | info, warning | default | admins | `platform:{alert}`, `platform:backup_late:{time}` |
| `price_alerts/evaluate.py` | a price alert fired, or has no recent price | price_alert | info | default | users | `price:{rule}:{ticker}:{observed at}`, `price-stale:{user}:{week}` |
| `production/absence.py` | you have been away while real money trades | risk | warning | high | users | `trader_away:{user}:{last seen}:{week}` |
| `production/auto_pause.py` | auto trading paused | risk | error | high | owner | `auto_paused:{portfolio}:{reason}:{as of}` |
| `production/broker_health.py` | the broker is down, or orders fill poorly | risk | error, warning | high, normal | owner, admins | `gateway_down:{broker}:{day}:{who}`, `order_efficiency:{status}:{broker}:{day}:{who}` |
| `production/broker_health.py` | the broker is back, or asks to sign in again | system | info | default, normal | owner, admins | `gateway_up:{broker}:{day}:{who}`, `ibkr_reauth:{week}:{who}` |
| `production/controls_review.py` | the quarterly controls review is due | system | warning | default | admins | `controls_review:{quarter}` |
| `production/fill_alerts.py` | an order filled on real money | fill | info | normal | owner | `fill:{client order id}` |
| `production/halt_notices.py` | a halt ended | risk | info | default | owner, admins, users | `halt-cleared:{halt}` |
| `production/halts.py` | trading halted | risk | error | default, high, normal | owner, users, admins | `halt:{halt id}` |
| `production/hooks/stale_universe.py` | a trading universe is out of date | system | warning | default | admins | `universe_stale:{universe}:{as of}` |
| `production/live/alerts.py` | a live stage moved, or trading costs run high | risk | info, warning | normal, high | owner, admins | `live_stage:{change id}`, `tca_gap:{portfolio}:{count}` |
| `production/live/checks.py` | broker and ledger disagree | risk | error, warning | high, normal | owner | `reconcile_outage:{portfolio}:{day}`, `reconcile_warn:{portfolio}:{kind}:{day}` |
| `production/live/downtime.py` | new buys wait after Stonks was off | risk | warning | high | owner | `downtime:{hold}` |
| `production/live/gates.py` | the weekly live stage report | risk | warning | normal | owner | `live_week:{portfolio}:{week}` |
| `production/live/holdings_watch.py` | a holding no longer trades, or trades again | risk | info, warning | normal, high | owner | `not_trading:{portfolio}:{ticker}:{reason}:{last price day}`, `trades_again:{portfolio}:{ticker}:{day}` |
| `production/live/margin.py` | margin is low | risk | warning, error | normal, high | owner | `margin:{portfolio}:{level}:{day}` |
| `production/live/return_gap_alert.py` | the real result differs from its replayed test | risk | warning | normal | owner | `return_gap:{portfolio}:{first day}` |
| `production/live/unprotected.py` | a position at a broker has no confirmed stop | risk | warning | high | owner | `stop_missing:{hash of portfolio, entry and stop}` |
| `production/new_strategy_watch.py` | a new strategy's first fill | fill | info | normal | users, admins | `fill:{client order id}` |
| `production/new_strategy_watch.py` | a new strategy broke a watch rule | risk | warning | normal | users, admins | `watch_rule:{day}:{strategy hash}:{digest}` |
| `production/plan_login.py` | a plan waits because the broker login lapsed, or missed its date | order | warning | high, normal | owner | `plan:{id}:login:{due date}:{day}`, `plan:{id}:missed:{due date}` |
| `production/quit_rule.py` | a strategy met its quit rule | risk | error | default | admins | `quit_rule:{strategy}` |
| `production/risk_metrics.py` | a risk limit was breached | risk | warning | default | owner | `{kind}:{portfolio}:{strategy}:{as of}` |
| `production/status_notices.py` | a strategy you follow changed status | risk, order | error, warning, info | default | users | `strategy_status:{strategy}:{change}` |
| `production/submit.py` | prices gapped before the open | risk | warning | high | owner | `preopen_gap:{portfolio}:{day}` |
| `production/tick.py` | orders rejected, waiting, unreconciled or deferred | order, system | warning | default, normal, high | owner | `rejected:{portfolio}:{tick}`, `tickets:{portfolio}:{batch}`, ... |
| `registry/reviews.py` | a strategy review is due | system | warning | default | admins | `strategy_review:{strategy}:{date}` |
| `retention/rules/dormant.py` | a dormant account will be closed | system | warning | default | users | `retention:dormant:{user}` |
| `screener/alerts.py` | a saved screen found new names, or keeps failing | screen_alert | info, warning | default, low | users | `screen:{screen}:{as of}`, `screen_failing:{screen}:{as of}` |
| `signup/service.py` | sign-ups for admins, and sign-up notices | system | info, warning | low, normal, high | admins, users | `signup:new:{user}`, `signup:approval:{user}`, `signup:surge:{day}`, ... |
| `slo/job.py` | the service level budget | system | warning, info | default | admins | `slo:spent:{level}:{quarter}`, `slo:weekly:{week}` |
| `telegram/token_state.py` | Telegram refused the bot token | system | error | high | admins | `telegram:token_refused:{token hash}:{day}` |
<!-- END generated: notification producers -->
