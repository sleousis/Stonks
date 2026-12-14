# Service levels

What Stonks promises to do on time, and how it checks itself. The owner set the targets on 2026-12-06 (decision OPS5). They are measured on the machine Stonks runs on, which is the owner's home PC.

A missed target warns the admins. It never blocks a release, a trading run or an order.

## Targets

| Level | Target | What counts as good |
|-------|--------|---------------------|
| Trading run on time | 99% of sessions | The daily `tick` job finished by its deadline |
| Price update on time | 99% of sessions | The daily `ingest_prices` job finished by its deadline |
| App available in market hours | 99.5% of minutes | The API answered while the New York exchange was open |
| Alerts sent in time | 99% of alerts | Push, Telegram or email took the alert within 5 minutes |

The deadlines are the ones the scheduler already watches (`deadline_minutes` of each job, see [operations.md](operations.md)).

## How each one is measured

- **Trading run and price update.** One reading per scheduled session from the scheduler's own run history. A run that failed, was late or never started is a miss.
- **App available.** The scheduler asks `/api/health/live` about once a minute while the market is open. A stretch with no reading counts as down, because the app or the whole PC was off. Counting starts with the first answer.
- **Alerts.** Every delivery in the last 28 days. Alerts held by someone's quiet hours and alerts with nowhere to go are left out.

## Error budget

The target allows a few misses each calendar quarter. That allowance is the error budget.

| Level | Budget in a quarter of about 64 sessions |
|-------|------------------------------------------|
| Trading run, price update | 0.64 of a session, so one missed session spends it |
| App available | about 2 hours of market time |
| Alerts | 1% of the alerts, at least one |

When a budget is spent the admins get one warning for that level and quarter. Nothing else changes. Use it to decide what to fix next.

## Where to see it

- **Console.** System, Service levels (`/health/service-levels`, admins only). It shows the last 28 days and the quarter's budget.
- **API.** `GET /api/status/service-levels`.
- **Weekly report.** The `slo_report` job runs at 08:30 UTC every day. It sends the admins one summary a week, and a warning the day a budget is spent.

## Settings

`[slo]` in `config/default.toml` holds the targets, the window and the alert limit. `enabled = false` stops the probe, the report and the warnings.

The readings are five-minute rows in `slo_api_slots`, kept for 400 days ([retention.md](retention.md)).

## Limits

- An outage shorter than about a minute can fall between two readings.
- The probe runs on the same machine as the app. It does not see a broken network between a phone and the PC.
- An alert counts when its channel accepted it. Stonks cannot see when a phone showed it.
