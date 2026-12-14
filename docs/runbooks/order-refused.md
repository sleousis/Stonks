# Runbook: refused or held order

Use this when a push says "Orders rejected", "Order refused" or "Orders held before the open".

## What Stonks does on its own

- A refused order is final. Stonks books it as `rejected` with the broker's reason and never sends it again. The next trading run decides afresh.
- A held opening order waits because its price moved too far or had no quote. It is checked again before the open and goes out only if it passes. Otherwise it expires.

## Steps

1. Read the reason on the order, in the console under Orders or with `uv run stonks orders list --portfolio <id>`.
2. Fix what it names:
   - **Not enough cash or margin**: add cash, or lower the portfolio's allocation.
   - **No permission for the product**: ask the broker for it, or leave the ticker out of the universe.
   - **Not shortable, or no such ticker**: nothing to fix. The next run picks something else.
   - **Price outside the broker's limits**: usually a halted or very fast stock. Wait for the next run.
3. Do not place the same trade by hand at the broker. Stonks would see it as a trade it does not know.
4. The same reason two days in a row means the setup is wrong. Set the follow to alerts only until it is fixed.
