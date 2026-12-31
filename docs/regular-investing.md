# Regular investing

A plan puts a set amount into one of your portfolios every week, month or quarter. You find it in the console under **Regular investing** (`/plans`). It needs no broker.

A plan buys one of two things:

- **A fixed mix**: tickers with their shares, for example 80% of a world fund and 20% of a bond fund. New money buys what is furthest below its share first. A plan never sells.
- **A strategy the portfolio follows**: the plan only adds money, and the strategy invests it.

## Three ways to act

| Way | What happens on a date |
|---|---|
| Remind me | You get a message and a list. You buy at your own broker and mark each line done, changed or skipped. |
| Ask me first | Stonks gets the list ready and buys nothing until you say yes. With no answer the date closes at the next one. |
| Automatic | Stonks buys by itself, inside every limit of the portfolio. |

Every plan starts as Remind me or on paper. An unanswered list is repeated once, after 2 days, and then stays open in the app. No message names an amount.

## The way to real money

```mermaid
flowchart LR
  A[Plan on paper] --> B[20 paper days]
  B --> C[Live stages of the portfolio]
  C --> D[Your account checks]
  D --> E[You move the plan to your broker]
```

A paper day is a trading day on which the plan held its mix on paper and no halt was in force. A fixed mix claims no edge, so it needs no lab test. Everything else is the same as for a strategy: the stages on Going live, the account checks and every order check. No admin approves it. Raising the amount, changing the mix or moving to Automatic with real money asks for a fresh second factor.

An API token, MCP and the assistant can only draft a change to a plan with real money. The CLI makes a change itself, except one that asks for a second factor: that becomes a draft too. A draft waits on the plan's page until you make it there.

## Your money

Stonks never moves money from a bank or a card. For a date that spends your own money, the page names the amount and the latest day your standing order may leave your bank, 3 business days before the buy.

**The money so far** adds up to the cent: what was invested, the fees, what waits for a buy and what is carried over make the money put in. Below it stands the planned cost of each date beside the real one, and the whole cost so far as a share of all money put in. The planned cost is the fees and what changing money should cost. The real one is what your broker charged. When it does not report what changing money cost, the page says so.

A plan that needs another currency changes money once per currency for all the buys of a date. The page shows the least that costs before the other fees. Fees and changing money above 1% of the amount give a warning, on the form, on the page and on each order ticket. Paper does not charge for changing money, and the page says so.

## One fund as the whole plan

A portfolio has a limit for one ticker. One broad fund may pass it, only when all of this holds:

- The plan is a fixed mix of that one fund.
- Stonks sees at least 50 names inside it, in a list that is not too old. No part is above your limit for one ticker. The part the list does not explain counts as one name.
- You said yes once on the plan's page. With real money it asks for a fresh second factor. You can take it back at any time.

Stonks looks inside the fund again before every buy. Every other limit and every halt still holds, and an order you place by hand keeps the limit.

## Your broker's own plan

Interactive Brokers has its own plan for recurring investments. It buys parts of a share, and its API does not. When a few tickers and a small amount would leave a large part of the money waiting for a whole share, Stonks says first that the broker's plan fits better. It gives the amounts to type there. Its smallest amount is 10 euro, and it is open to clients of the Irish company.

Set it up at the broker by hand, then tick that it buys this plan. Stonks then lists each date, fills it in from your synced trades and never sends an order for it. A part below one share is marked **Sell this part at your broker** on Today and on Health, because Stonks can sell whole shares only there.

## What a plan does when something is wrong

| Case | What happens |
|---|---|
| The day is a holiday | It moves to the next open day of each ticker's exchange. |
| Stonks was off | It runs once on return, up to 5 trading days late. A later date is missed, and you can still buy it with one tap. |
| One share costs more than the money for it | The money is kept until it pays for a share. The page says about how many months that takes before you save the plan. |
| The money is not at your broker, or your broker does not say how much is free | It tells you 3 business days ahead when the money is short. It looks again on each of 5 trading days, then marks the date missed and asks: skip it, invest what arrived, or wait 5 more trading days. No answer is the same as skip. It never borrows. |
| Your broker login has lapsed | It tells you that day to approve it, looks again on each of 5 trading days and waits for a price of the day. Then the date is missed. Nothing is bought twice. |
| A ticker is delisted, merged or suspended, or you may not buy it any more | The plan stops buying it, keeps its share of the money and tells you the same day. It never picks something else. You change the mix on the plan's page, under Change how it works. |
| A split between the list and the purchase | The list is counted again in new shares. If what you type looks like old shares, Stonks asks before it stores it. |
| Trading is stopped | The plan buys nothing, and its page says so. |
| The portfolio is paused or archived | The date is skipped and says why. The plan goes on once the portfolio is active again. |
| A trading run is working when a date comes | The date waits and is bought at the next run. After 5 trading days without a start it is missed, and you can buy it with one tap. |
| You change the day, the amount or the way it buys | The change counts for every date not worked yet. Each date keeps what it bought and where, so shares you bought by hand are never mixed with paper ones. |

## Drift

When a ticker moves further from its share than your band (5 percentage points unless you change it), the plan's page suggests a full rebalance with its trades, cost and tax. Nothing is ordered. You open it in the rebalancing planner if you want it.

## From the shell

```bash
uv run stonks plans create --user you@example.com --help   # every option
uv run stonks plans list --user you@example.com
uv run stonks plans replay PLAN --user you@example.com     # the same terms over past prices
uv run stonks plans run                                    # what the daily job does, for everyone
```

The `plans` job runs 43 minutes after the close, before the trading run ([operations](operations.md#default-jobs)). The routes are in the [API reference](api/rest.md), and the MCP tools in [MCP](mcp.md).

## In the code

`src/stonks/plans/` holds the terms, the schedule and the runner. `src/stonks/app/plans.py` is the service behind the API, the CLI and MCP. The buying step is `allocate_contribution` in `src/stonks/portfolio/contributions.py`, and the replay uses the same one.

A plan on a followed strategy only adds money, so its replay is a backtest of the strategy that gets the plan's amount on every due date (`src/stonks/app/plan_strategy_replay.py`). It counts as a test of the strategy and stops at its practice end. The return of such a backtest leaves the deposits out, and `money` in its result is the return on what was put in.
