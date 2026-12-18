# Runbook: margin call

Use this when a push says the margin cushion is low or "Margin call". Margin accounts only.

## What Stonks does on its own

- Below the first limit it warns. Below the second the next run of the live book closes positions until the cushion is back, and opens nothing new.
- Below zero the account is in a margin call. The broker may sell positions at any moment and picks them itself. Stonks cannot stop that.

## Steps

1. Open the account at the broker. Trust its figures over Stonks' until the next check.
2. Add cash, or close positions at the broker, until the account is above its maintenance margin.
3. Positions you or the broker closed by hand show as drift at the next check. Follow [reconcile-drift.md](reconcile-drift.md).
4. Before you resume, lower the portfolio's allocation or its gross exposure, or the same call comes back.
