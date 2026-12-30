# TradingView scripts

A strategy made of steps in the Studio can become a TradingView script. TradingView calls its script language Pine. The script is one text file that you paste into TradingView yourself. Stonks sends nothing to TradingView.

## Make one

- **Console.** Open a draft and its Ship tab, or the page of a strategy. Press Make the script, then download or copy it.
- **Shell.** The script goes to standard output and the notes go to standard error.

```bash
uv run stonks studio tradingview draft_1a2b3c4d5e6f > my-rules.pine
uv run stonks studio tradingview ride_the_trend_1a2b3c4d --out my-rules.pine
```

- **API.** `GET /api/studio/drafts/{draft_id}/tradingview` and `GET /api/studio/strategies/{strategy_id}/tradingview`. When there is no script, `script` is null and `refused` says why.

## Paste it once

Stonks cannot run Pine, so its tests cannot show that TradingView's own compiler takes the file. A person has to do this once after a change to the exporter:

1. Open a daily chart of a stock on TradingView and turn on ADJ under the chart.
2. Open the Pine Editor, clear it, paste an export and press Add to chart.
3. Check that no error shows, then compare a few values in the Data Window with the values Stonks shows for the same day.

## What the script does the same way

The tests run the script text with a small Pine reader of our own (`tests/unit/pine/runner.py`) and compare every measure and every trade with the Stonks code on the same bars.

| Part | In Stonks | In the script |
|---|---|---|
| EMA | Starts at the oldest candle of the window each decision reads | Its own function. `ta.ema` starts at the first candle of the chart |
| RSI | Wilder's smoothing, started at the oldest candle of the window | Its own function. `ta.rsi` starts from a simple average |
| ATR | Simple average of the true range | `ta.sma(ta.tr(true), n)`. `ta.atr` smooths it |
| Standard deviation | Divides by n - 1 | Its own function. `ta.stdev` divides by n |
| Z-score of a price that did not move | Unknown, or now and then 0 from rounding | Always unknown |
| Donchian high and low | The candles before this one | `ta.highest(high, n)[1]` |
| Crosses above | At or below one candle ago, above now | The same test, with the earlier value from the same window |
| When it decides | At the close | At the close |
| When an order fills | At the next open | At the next open |
| Stops | On the close, against the price paid, without dividends | The same rule on the prices of the chart, so with ADJ on they count dividends |

## What it leaves out

The file and the page both list these, so nothing goes missing in silence:

- choosing between stocks and holding several at once
- the market filter
- the check that enough names say yes
- a company figure that only orders the names
- your list of names (only how many there are, never which), and a stored list your strategy chooses from
- the risk limits of a portfolio and Stop trading
- the ranges the lab may tune

Prices, dividends, history and costs also differ, so results will not match.

## When there is no script

- A buy or sell rule reads a figure from company reports.
- A rule or the ranking reads a formula or a score, or weekly or monthly candles beside the strategy's own.
- The rules decide on set days, such as once a week.
- TradingView has no chart with candles of that length, such as 5 years.
- The strategy is written in Python.
- The draft is not finished.

## Where the code is

`src/stonks/strategies/rules/pine/` writes the script. A new measure needs a form in `measures.py`. Until it has one, the export refuses it by name, and a unit test fails.
