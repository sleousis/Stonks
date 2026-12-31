# Raw trades and quotes

Stonks can keep every single trade and quote of a few chosen tickers. They
serve two things: intraday backtests that fill at real trades, and charts in
bars of seconds. Off by default.

No strategy decides on them. The shortest bar a strategy sees is one minute.
In code and settings the feature is called `raw_trades`, because "tick"
already means the daily production run.

```mermaid
flowchart LR
  S[Price stream] -->|chosen tickers| K[(data/raw_trades)]
  V[Past trades of the data vendor] -->|one range at a time| K
  K --> F[Fills of an intraday backtest]
  K --> C[Charts of 1, 5, 15 and 30 seconds]
```

## Keep them

An admin turns it on in System, Settings, Intraday, or in the config:

```toml
[raw_trades]
keep = true
tickers = ["AAPL.US", "MSFT.US"]
max_days = 90
max_gb = 50
```

- At most 20 tickers. The price stream must follow them too: it does when
  somebody holds or watches them, and otherwise you name them there
  (`[streaming] tickers`).
- When a limit is reached the oldest days go first. When today alone passes
  the size limit, or the disk is full, only this store stops until the next
  day. It says so on the Data page, in the log and as an alert. The stream,
  its minute bars and the engine go on.
- A change in the console works within seconds, with no restart.
- When the price stream and the engine's own stream both run, each ticker is
  kept by one of them, so no trade is stored twice.
- Files are Parquet, one folder per UTC day. Expect about 4 to 8 bytes per
  trade. They are not part of a backup.

## Fetch past trades

Data page, Raw trades, or:

```bash
uv run stonks raw-trades status
uv run stonks raw-trades plan AAPL.US --start 2026-12-14 --end 2026-12-18
uv run stonks raw-trades fetch AAPL.US --start 2026-12-14 --end 2026-12-18
```

- The plan comes first and asks the vendor for nothing. It shows the days,
  the calls, and about how many trades, how much disk space and how long.
- The size is estimated from the stored daily volume. A day without one is a
  rough guess, and the plan says so.
- A range the limits cannot hold is refused before the first call.
- A day that is here already is skipped, so a stopped fetch goes on where it
  was.
- US listings only, in the regular session, 13 calls a day. A data plan
  without trade history gets one plain sentence, and fills and charts go on
  with minute bars.

## Bars of seconds

Choose a stored day on the Data page. `GET /api/raw-trades/{ticker}/bars`
gives bars of 1, 5, 15 or 30 seconds, at most an hour of 1 second bars per
answer. Sixty seconds of them add up exactly to the minute bar built from the
same trades.

Trades of today come from the vendor's stream, so they follow the rule of the
live prices: the holder of the data key reads them, and everyone once an admin
has recorded the vendor's written agreement. Days that are over are open to
everyone signed in.

## Backtest fills

Choose "Stored trades, then the bars" in the Lab's backtest form, or send
`fill_from: "trades"`. It works on bars shorter than a day. For each order in
each bar the test uses, in this order:

1. The stored trades of that bar, taken as they came, up to the participation
   cap of each.
2. The middle of the last stored quote, at most a minute old. The order pays
   the real half spread instead of the cost model's guess.
3. The bar, as every other backtest does.

The result says which share of the fills used trades, quotes and bars, and
shows the same test on bars alone next to it. Today's trades are never used.
Trades more than 5% off the bar's price range are left out: that is what a
split since then looks like.
