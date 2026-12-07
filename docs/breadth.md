# Market breadth

Breadth tells you how many stocks take part in the market's move. An index
can rise on a few giants while most stocks fall. The Today page has a
"Market breadth" card with each number and a plain sentence.

It is display only. Nothing trades on it and no rule reads it.

| Number | What it means |
|---|---|
| Up and down | Stocks whose close rose or fell against the day before |
| Above 50 and 200 day average | Share of stocks closing above the mean of their last 50 or 200 closes |
| New highs and lows | Stocks at a one year high or low close |
| Distribution days | Sessions in the last 25 where the index fell 0.2% or more on higher volume than the day before |

Five or more distribution days in 25 sessions often means big sellers are
active (William O'Neil).

## Where the numbers come from

- Daily bars in the lake, adjusted closes, no bar after the day measured.
- Which stocks, in this order:
  1. a stored universe, when `universe_id` is set;
  2. the stored S&P 500 members on the day measured (`members_index`);
  3. else US common stocks with a bar in the last 10 days.
- Funds, ETFs, other markets and names that stopped trading are never
  counted. The index itself is left out.
- A stock needs 60 sessions before it counts for highs and lows, and 50 or
  200 for each average.

```toml
[breadth]
# universe_id = "my_universe"
members_index = "sp500"
recent_days = 10
index = "SPY.US"
distribution_window = 25
distribution_drop = 0.002
wait_seconds = 1.0
fresh_seconds = 900
```

## Never a stall

Measuring reads every member's bars for about 400 days, so it can take
seconds. The card never waits for it:

```mermaid
flowchart LR
  A[Card asks] --> B{Value known?}
  B -- fresh --> C[Serve it]
  B -- stale or none --> D[Start one refresh<br/>in the background]
  D --> E{Done in 1 s?}
  E -- yes --> C
  E -- no, old value --> F[Serve it with its age<br/>and refreshing]
  E -- no, no value --> G[computing:<br/>Measuring breadth]
```

- The route answers within `wait_seconds` (1 s). It serves the last value
  with its age while a refresh runs, `computing` before the first value, and
  `failed` with the reason.
- One measurement runs at a time, however many people open Today.
- Each prices ingest measures again in the background, so the next view is
  warm.
- The bars are read in one pass over the partition files the bar index
  names. No bar folder is listed per stock. A lake of 20,000 instruments
  measures in a few seconds.

## Reads

- REST: `GET /api/market/breadth` (any signed-in reader), with `as_of` for
  an earlier day.
- MCP: `get_market_breadth`.
