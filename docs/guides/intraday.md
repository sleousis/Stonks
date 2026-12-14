# Intraday trading

Stonks trades once a day by default. Intraday trading adds decisions on
minute bars during market hours. It is off by default, and a daily install
sees no change.

```mermaid
flowchart LR
  stream[Real-time prices] --> bars[1 minute bars]
  bars --> engine[Intraday engine]
  engine --> rules[Risk rules and halts]
  rules --> broker[Paper or real-money broker]
  engine --> page[Intraday page]
```

## What it does

- Real-time prices arrive from a stream and become 1 minute bars in the lake.
- The intraday engine runs each intraday book on every bar close. It uses
  the same order building and risk rules as the daily trading run.
- Orders go to the paper broker, or to Interactive Brokers for a live book.
- The Intraday page shows each running engine, its price stream, how fast
  it reacts and the P&L of each portfolio during the day.

## Safety

- Only regular trading hours count. Pre-market and after-hours prices are
  stored but never traded on.
- New entries pause for the first and last minutes of the session. Closing
  orders always go out.
- A loss limit per minute and a daily drawdown limit stop new buys when
  they trip. A larger loss stops every new order.
- If prices stop arriving, no new position opens until they come back.
- An order rate cap stops a runaway strategy.
- No order carries into the next day. What still works at the close ends,
  and `[engine] on_stop_orders` says what a stop during the day does.
- A US margin account worth less than 25,000 USD cannot day trade, so the
  engine refuses such a book.
- A refused order shows why in plain words, and its owner gets a notice.
- Stop trading and every halt apply on each bar, as they do daily.

## Turn it on

An admin does this on the server:

1. Set `[streaming] enabled = true` with the tickers to stream.
2. List the intraday books under `[[engine.books]]`: the portfolio, the
   strategies, the broker and the tickers.
3. Turn the engine on with `[engine] enabled = true`, or with the admin
   setting in the console. The scheduler then starts it before the open
   and stops it after the close. To run it by hand, use
   `uv run python -m stonks.engine run`.

Check it with `uv run python -m stonks.engine status`, or open the
Intraday page. Paper accounts can run on delayed quotes. A real-money
portfolio never does.

## Learn more

The full design, with every rule and setting, is in
[design/intraday.md](../design/intraday.md).
