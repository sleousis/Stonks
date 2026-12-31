# Intraday trading

Stonks trades once a day by default. Intraday trading adds decisions on
minute bars during market hours. Nothing trades during the day until a
person sets it up on one of their own paper portfolios.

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
- The loss limits are always on. An intraday portfolio buys nothing new once
  it is 2% under its high of the day, and sends nothing new at 3%. From 1%
  under the high it buys at half size. You can only make them tighter.
- If prices stop arriving, no new position opens until they come back. A
  ticker that missed minutes opens nothing until they are filled in.
- At most 30 orders go out in a minute and 300 in a day.
- No order carries into the next day. What still works at the close ends,
  and `[engine] on_stop_orders` says what a stop during the day does.
- The day trading check follows the rule your broker applies to the account.
  See below.
- If Stonks goes down during the day, it goes on with the day when it is back.
- A refused order shows why in plain words, and its owner gets a notice.
- Stop trading and every halt apply on each bar, as they do daily.

## Start on paper

Anyone can do this from a phone, with no admin and no file:

1. Open Portfolios and the details of a paper portfolio.
2. Choose Trade during the day.
3. Pick a strategy, up to 10 US tickers and a daily loss limit, and say when
   it may buy. Turn it on.

It trades from the next open. Change it or turn it off after the close. Stop
trading stops it at once.

You need real-time prices for this. The prices of the install's data key are for
the holder of that key only, until the vendor agrees to more in writing. The
holder is the first admin of the install. An admin records the vendor's answer
in Settings, System, under Who sees real-time prices.

## Real-time prices

`stonks serve` streams real-time prices by itself when the data key includes them.
It picks up to 50 symbols: open orders, holdings and intraday portfolios
first, then price alerts, then watchlists, then what you have open. US and
European stocks, currencies and crypto are covered. A change is followed
within a minute.

Holdings, watchlists, charts and the order ticket show the latest price with
its age and where it comes from, such as "Real time, Cboe only, 3 s ago". After a
minute without an update it shows its time instead, and after the close the
day's closing price. Your figures and strategies keep using closing prices.

With your own Interactive Brokers login you see your broker's prices, and only
you see them.
 A price alert of the key's holder can then fire during the day. With
a key that has no real-time prices everything runs on end-of-day prices, and the
key's holder is told once.

The US stream shows the trades of one venue. Fills and average prices on such
minutes use the volume the ticker usually trades in that minute. In the night
the vendor's final minutes replace the streamed ones.

An admin turns this off in System settings. The switch Real-time prices on
stops the prices and intraday trading, and Intraday trading on stops only the
trading.

## After the close

Each day is replayed. The day's prices go through the same strategy again,
and every order is compared with what happened. If one differs, the owner of
the portfolio gets a message. The replay takes your real fills as given, so
only decisions are compared.

## Before real money

A real-money portfolio trades during the day only after it showed this on
paper:

- 20 finished sessions on real-time prices, each replayed after the close,
- 30 filled orders,
- no unexplained difference in its last 20 sessions,
- a mean fill cost of at most 1.5 times what the backtest expects.

You see the four checks under Trade during the day, and on the way to real
money in Real-money settings. No admin is needed to pass them.

## Day trading rules

US brokers had to stop day trades on a margin account under 25,000 USD: at
most 3 in 5 trading days. On 4 June 2026 a new rule for intraday margin took
its place. Brokers may take until 20 October 2027 to switch. Some accounts,
for example at a European company of a broker, have no such rule.

Ask your broker which one applies. Then set it in Real-money settings, under
Account profile, with the day you were told. Until you do, the old rule
holds, because it is the strictest. When an order is refused, the reason
names the rule.

## Without the app

Running the engine in its own process works too. List the books under
`[[engine.books]]` in the config, set `run_in_app = false` under both
`[streaming]` and `[engine]`, and use `uv run python -m stonks.engine run`. It needs the Parquet bar store next
to a running app. Its days are not replayed after the close, so they do not
count for the real-money checklist.

Check it with `uv run python -m stonks.engine status`, or open the
Intraday page. Paper accounts can run on delayed quotes. A real-money
portfolio never does.

## Learn more

The full design, with every rule and setting, is in
[design/intraday.md](../design/intraday.md).
