# Engine benchmark

How fast Stonks runs a backtest next to NautilusTrader and LEAN, measured the same way on the same machine, losses included (REQ-LEAD-SPEED-1 to -4, decision LEAD20). Stonks keeps its own engine. The other two are only measured.

## Run it

```bash
uv run python -m tools.engine_bench run                         # every case and engine
uv run python -m tools.engine_bench run --cases daily_ma --scale 0.05   # a quick look, never published
uv run --with nautilus_trader==1.231.0 python -m tools.engine_bench run   # with NautilusTrader, for this command only
```

A full run (scale 1, every case, every engine) writes `docs/benchmarks/results/engines-<date>.json`. Commit that file with the losses. Nothing needs the network: the bars come from a fixed seed.

## The three cases

| Case | Data | Trials |
|---|---|---|
| `daily_ma` | 500 tickers, 20 years of daily bars (5,040 each) | 1 |
| `minute_ma` | 50 tickers, a year of minute bars (98,280 each) | 1 |
| `sweep` | 50 tickers, 5 years of daily bars | 1,000 parameter pairs |

Every case runs one rule, written out in `tools/engine_bench/cases.py`: buy a fixed slot of a ticker when its fast moving average is above its slow one, sell it all when not, fill at the next bar's open, pay a fixed fee per order. `tools/engine_bench/rule.py` is the same rule in plain numpy. An engine adapter must make its trades before its numbers count.

## What is recorded

For each case and engine: seconds, bars per second, peak memory of the run, the exact version, the final value of each trial and a fingerprint of every trade. The file also holds the seed, the cost rule and the machine. Each engine runs in its own process pinned to one core, so the times and the memory are its own. Turning the bars into an engine's own format is not timed.

## When a case counts

A case counts only when every engine ran it, all made the same trades and all ended within 0.01% of the same value (`tools/engine_bench/compare.py`). Anything else is published as **Not comparable** with the reason, and its times are not ranked.

## Claims

No page may say Stonks is faster than another engine unless the same line links a full result here that is less than 180 days old. `uv run python -m tools.speed_claims` checks every tracked page, and a unit test runs it in CI.

## Status

- Stonks runs every case and matches the written rule trade for trade.
- NautilusTrader 1.231.0 runs every case and matches the written rule trade for trade on scaled data. It fills a market order against the newest price, so each bar is given to it as two events: a quote at the open, which orders fill on, and the bar at its close, which the strategy decides on. The quotes are extra work for it. At full size, 500 tickers, its daily case was stopped unfinished after 18 minutes. We do not know yet whether that is our adapter, so it says nothing about NautilusTrader's speed.
- The LEAN adapter is not written yet, so every case reads Not comparable and no full result exists. It needs a PC with Docker. Its pinned version goes in the adapter.
- Stonks alone at full size on the development PC, one core, on 2026-12-31 while other jobs ran on it: `daily_ma` in 24.1 seconds (about 105,000 bars a second, 1.7 GB) and `minute_ma` in 41.2 seconds (about 119,000 bars a second, 3.1 GB). The targets are 10 and 60 seconds (REQ-LEAD-SPEED-4), so the daily case misses its target. This is not a published result.
