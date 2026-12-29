# Options research

The Options page lets you study listed options on the stocks you follow,
test an options strategy on past prices and run it on paper each day.
What you start there trades on paper.

```mermaid
flowchart LR
  chains[Stored chains] --> chain[Chain with Greeks]
  chains --> vol[Term structure and skew]
  chains --> payoff[Payoff and stress grid]
  chains --> covered[Covered call yield]
  chains --> backtest[Options backtest]
  backtest --> paper[Paper run each day]
```

## Where the data comes from

An admin loads end-of-day option chains with `stonks options ingest`. It
needs a data plan that includes options. Without `--since` it loads the
vendor's whole history, one week at a time. If it breaks off, it says which
day to go on from. Until then the page says no
chains are stored. Chains marked "Generated" are made up for trying the
page. They are never evidence.

## Read a chain

Pick an underlying, a day and an expiry. Calls sit on the left and puts on
the right, one row per strike. For each contract you see the bid, the ask,
our implied volatility and the Greeks:

- **Delta**: how much the option moves for a 1 dollar move in the stock.
- **Gamma**: how fast delta changes.
- **Vega**: the change in price for one point of volatility.
- **Theta**: the value lost per calendar day.

Stonks computes these itself, so they mean the same thing for every data
vendor. American options with a known dividend before expiry are priced
with the dividend on its date, so the value of exercising just before it
counts.

Every Greek, IV and payoff word on the page has a small question mark
beside it. Tap it to read the word in one line.

## Read the volatility

Below the chain, the Volatility section shows for each expiry the implied
volatility of the option nearest today's price (the term structure) and the
expected move: the price of the call plus the put at that strike, the move
the market prices in by then. A rough guide, not a forecast. Beside it, the
skew draws the implied volatility by strike for the expiry the chain shows.
A higher left side means protection against a fall costs more.

## Draw a payoff and stress it

Pick a structure (a covered call, a vertical spread, an iron condor and
more), a target delta and days to expiry. Stonks picks the legs from the
chain and draws the profit at expiry over a range of prices, with the max
loss, max gain and breakevens. A second line shows what the position is
worth today, priced at each option's own implied volatility. Pick a day in
"Also value on" to add its line too, any day after the chain's day up to
the first leg's expiry.

Below the drawing, the stress grid reprices the structure today if the
stock moves 5, 10 or 20 percent either way and volatility moves 10 points
either way. The worst cell is in bold. Use it to see what a bad day could
cost before expiry, not only at expiry.

## Covered call yield on your holdings

For each stock your book holds, Stonks finds the call nearest the delta
and days you pick and shows:

- the premium: the call's bid per share, what a sale would get now,
- the yield: that premium over the share price,
- the yearly figure: the yield scaled by the days left,
- the income: the premium for every 100 shares you hold.

A holding under 100 shares still shows the yield but covers no contract.

## Backtest a strategy

Pick an options strategy, the underlyings and a window. The backtest runs
on the stored chains with the same costs and checks as stock strategies.
Ask for validation to also run the out of sample, deflated Sharpe and
stress checks.

## Run a strategy on paper each day

Pick a strategy, its underlyings and the paper money under **Run a strategy
on paper**. It gets a paper portfolio of its own and trades there after each
US close. A day counts only when the option quotes of that day are stored,
so an admin has to turn on the daily option chains first.

The strip under its name fills with one mark for each day that counted. The
three checks below it say what is missing before real money:

1. a backtest with the same settings on at least 60 days of real quotes that passed,
2. 20 trading days on paper,
3. one option it opened on paper that reached its expiry.

When you stop a strategy it opens nothing new, and what it holds still
closes before its expiry.

When all three are done, start it from the **Real-money settings** of your
own portfolio, under Options strategy. You give a reason and a code, and
each order still waits for your approval. The order shows the most the whole
position can lose, in euro. An account in the EU or the UK also needs a key
information document at the broker before it buys an option. Record there
what you found.

## From the shell

```bash
uv run stonks options chain AAPL.US --as-of 2026-03-31
uv run stonks options stress AAPL.US --structure iron_condor
uv run stonks options covered-calls --portfolio pf_default --delta 0.3 --dte 30
uv run stonks options surface AAPL.US   # volatility surface and arbitrage checks
uv run stonks options backtest covered_call --underlyings AAPL.US --start 2025-01-01 --end 2026-01-01
```

## Storage

Option chains are large. `stonks db info` and the Data page show the rows
and size per underlying. To keep only recent days, an admin sets
`[retention] option_quote_days` (see [retention](../retention.md)).
