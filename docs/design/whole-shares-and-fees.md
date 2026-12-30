# Whole shares and broker fees

Roadmap 23.1 and 23.2. A backtest that buys 2.7 shares and pays 0.5 bps a trade
tests a book nobody can hold. This page covers the two settings that close that gap.

## Whole shares (23.1)

```mermaid
flowchart LR
  S[Signals] --> C[Constructor] --> O[Orders] --> R[Risk rules] --> L[Lot rule] --> B[Broker]
```

The lot rule is the last step of `build_orders`, the one order pipeline the backtest,
the paper books, the model books and the live books share. So all of them size the
same shares (P21). When a strategy decides alone in a backtest, the engine applies the
same rule right after it decides.

Per order, for an asset class traded in whole lots:

- a close of the whole position keeps its exact quantity
- anything else rounds down to whole lots, so an order never spends more than decided
- an order below one lot is skipped

Lot profiles (`stonks.portfolio.lots.LOT_PROFILES`):

| Profile | Whole lots for | Used by |
| --- | --- | --- |
| `fractional` | nothing | the default for backtests and paper books |
| `whole_shares` | equities, bonds, commodities | live books at IBKR (crypto stays fractional) |
| `whole` | every asset class | on request |

Which profile a book uses:

- Backtests, the lab, paper books and model books read `[backtest.lots] profile`. One
  setting for all of them keeps a paper book in step with its backtest.
- A live book uses its broker's profile. IBKR only takes whole shares, so it is
  `whole_shares`. Alpaca takes fractions. An unknown broker gets `whole_shares`.

### Why the default stays fractional

P21 asks the backtest, paper books and model books to fill alike. They all read the same
setting, so they stay alike with either profile. Turning whole shares on for everyone
would change every stored backtest result. So the default is `fractional`, and a live
IBKR book is sized to whole shares because the broker demands it. To test a strategy the
way an IBKR account will trade it, set:

```toml
[backtest.lots]
profile = "whole_shares"
```

### What gets reported

Every backtest report carries `lots`: orders rounded and skipped, the notional skipped,
and the weight lost to rounding per decision (mean and largest).

It also carries the **minimum capital**. An order for `q` shares decided on a book worth
`E` needs `E / q` to buy one share, whatever the price. The minimum capital is the 95th
percentile of that figure over the opening orders. It is measured against whole shares
even when the orders stay fractional, so every backtest shows it.

The figures show in the API backtest result (`lots`), in the `oos` survival report
(`min_capital`, `lot_skipped_share` and friends) and in the go-live checklist
(Minimum capital, Skipped by whole shares). They never change a verdict.

## The least fee of the typical costs

A broker takes a least fee for an order, so a small order is dear. The typical costs
(`realistic`, also the shipped `[backtest.costs]`) charge shares and bonds 0.005% or 0.01%
of the order, but at least `fee_min` (1.00 in the price's currency) and never more than
`fee_min_share` (1%) of the order:

| Order in shares | Fee before | Fee now |
| --- | --- | --- |
| 50 | 0.0025 | 0.50 |
| 200 | 0.01 | 1.00 |
| 5,000 | 0.25 | 1.00 |
| 50,000 | 2.50 | 2.50 |

1.00 and 1% are the figures IBKR publishes for its Fixed plan. Coins pay a percentage and
commodities a flat fee, so they have no least fee. The lab, backtests, the paper books, TCA
and the cost on an order ticket all read it, because they share one cost model (P21). A
stored lab run is scored again with the costs in its own manifest, so its numbers stand.
Set `fee_min = 0.0` for a class to turn it off.

The simulator charges per fill, so an order that fills over several bars pays the least fee
on each part. The amount is in the major unit of the share's own currency: one pound for a
London share, also when its price is in pence.

## Changing currency in a test

A test keeps its cash, values and costs in one currency. It is the one asked for
(`account_currency`, `--currency`, "Test currency" in the console), else the one most of the
tickers trade in. A share in another currency is converted at the rate known then: the close
of the day before for a fill at the open, the close of the day for the value at the close.
`[backtest.costs.conversion]` charges each such buy and sale for the conversion, with the
figures a live book plans its conversions with. Stops and limits are compared in the share's
own currency, so a currency move alone never fills one. Without a rate from the last trading
day nothing is bought, and a test whose rates do not cover its window is refused with the
pair to load.

## IBKR fees (23.2)

An asset class in `[backtest.costs.asset_classes.*]` can name a commission schedule and
pay the US regulatory fees. Both are off by default, so existing costs do not move.

| Schedule | Charge |
| --- | --- |
| `ibkr_fixed` | 0.005 USD a share, at least 1.00, at most 1% of the trade value |
| `ibkr_tiered` | 0.0035 USD a share falling with monthly volume, at least 0.35, at most 1%, plus exchange and clearing fees a share |

When 1% of the trade is below the minimum, the 1% cap wins, as IBKR's page says.

US regulatory fees (`us_sell_fees = true`):

- SEC fee on the value of a sale (27.80 USD per million)
- FINRA TAF per share sold (0.000166 USD, at most 8.30 a trade)
- CAT fee per share on both sides (0.000035 USD)

Every rate lives in `[backtest.costs.commissions]` with its source next to it in
`config/default.toml`. Check them before trusting a figure: SEC and FINRA change rates
each year.

The fee adds to the cost model's fee, so the lab, the paper books (their simulated
broker) and TCA's expected cost all see it. Ready-made presets: `--cost-model ibkr_tiered`
and `--cost-model ibkr_fixed` (also in the API and MCP). They keep the realistic spread
and impact and swap the equity `fee_bps` and least fee for the IBKR commission. The Lab's
backtest form and the Studio's Test tab offer both.

Every backtest result carries `costs`: where the rules came from, the preset, the schedules
that really priced a trade, the money for fees and for spread and price impact, and the total
as a share of the starting cash. The rates are for US shares. On another market the console
says so next to the schedule's name.

```toml
[backtest.costs.asset_classes.equity]
half_spread_bps = 2.0
fee_bps = 0.0
fee_min = 0.0   # the commission has its own minimum
commission = "ibkr_tiered"
us_sell_fees = true
```

A backtest with a commission counts as a costed run for the go-live `nonzero_costs`
check and the lab's zero-cost warning.

The `cost_stress` survival test (P19) scales commissions and regulatory fees with the
rest of the costs through `commission_multiplier` in `[backtest.costs.commissions]`
(1.0 by default). Its 1x level costs exactly what the backtest paid.

## Crypto fees (REQ-LEAD-COIN-1)

Crypto tests charge 80 basis points a trade by default. That is the highest first-tier
taker fee among the planned crypto routes (Kraken spot), so a low guess never makes a
losing idea look good (P18).

Each route's fees live in one module of `src/stonks/backtest/crypto_fees/`, with the
page they come from and the day they were read. A new route is one new module.

| Route | Maker | Taker | Minimum and cap |
| --- | --- | --- | --- |
| `kraken` | 0.40% | 0.80% | none |
| `bitvavo_eur` | 0.15% | 0.25% | none |
| `bitvavo_usdc` | 0.05% | 0.05% | none |
| `ibkr_crypto` | 0.18% | 0.18% | at least USD 1.75, at most 1% of the trade |

To charge one route, swap the flat fee for the `crypto_exchange` schedule and name it.
`liquidity = "maker"` charges the maker fee, for tests that rest limit orders.

```toml
[backtest.costs.asset_classes.crypto]
half_spread_bps = 5.0
fee_bps = 0.0
commission = "crypto_exchange"

[backtest.costs.commissions.crypto]
exchange = "kraken"   # leave out for the highest planned taker fee
liquidity = "taker"
```

`CostModelSettings.for_crypto_exchange(name)` builds the same settings in code. The route
is chosen for the whole install today. A choice per portfolio comes with the exchange
connection (REQ-LEAD-COIN-5), which is not built yet.

## Market taxes (REQ-LAB-DATA-21)

Some countries tax the purchase of their companies' shares. The rates live in
`src/stonks/backtest/market_taxes/`, one module per country, each number with its start
date and the official page it was read from. A new country is one new module. A number
with no official source is left out.

| Shares of | Tax on a buy | Pays nothing |
| --- | --- | --- |
| UK companies | 0.5% | ETFs since 2014-04-28, receipts, US listings, and companies first listed since 2025-11-27 for three years |
| Irish companies | 1% | ETFs and funds, receipts, US and Canadian listings, and from 2026 to 2030 companies worth less than EUR 1 billion |
| French companies | 0.2% from 2012-08-01, 0.3% from 2017, 0.4% from 2025-04-01 | ETFs and funds, and companies worth less than EUR 1 billion |
| Italian companies | 0.12% from 2013-03-01, 0.10% from 2014, 0.20% from 2026 | ETFs and funds, and companies worth less than EUR 500 million |

Sales pay nothing in these four. The country is the company's, read from its ISIN (from its
address for a receipt). So a French share bought in London pays the French tax, and an
American share bought in London pays none.

The size of a company is its shares outstanding times its price on 1 December of the year
before (the average of November in Italy).

**Where it is charged.** The tax is part of the cost model, so lab runs, backtests, the rank
test, paper books and the cost on an order ticket charge the same. The cost stress test
scales it with the other costs. Figures of a real broker's own preview stay the broker's.

**What we assume when the data is silent:**

- No known country on a London, Dublin, Paris or Milan ticker: no tax is charged and the
  result says so.
- An unknown size or kind of security: the tax is charged and the result says so.
- France and Italy tax what a person bought less what they sold in one day. We charge every
  buy, which costs more only when both fall on one day.
- Italy: the rate of a regulated market. A trade outside one pays twice as much.
- Ireland: a small company is taken to have sent Revenue the notice the exemption asks for.
- Shares on AIM (UK), and on Euronext Growth Dublin before 2026, pay nothing, but the data
  does not mark them. List them under `exempt`.

```toml
[backtest.costs.market_taxes]
enabled = true
exempt = ["ABC.LSE"]
```

The tax is on in the shipped settings and in the typical and IBKR presets. A lab run stored
before the taxes existed is scored again without them. `one_way_cost_bps`, the rough figure
behind the factor tear sheet, leaves the tax out because it knows no company. The intraday
engine's simulated books do not use this cost model yet.
