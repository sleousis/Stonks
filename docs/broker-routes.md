# Broker routes

This page lists each way Stonks can reach a broker, with the facts that decide what it may do there. Each fact carries the date it was last checked on the broker's own pages or in the design notes named below. A test (`tests/unit/test_broker_routes_doc.py`) fails when a checked date is older than 180 days, so the facts get checked again. A cell that says "Not checked" is a known gap, not a fact.

Which routes may be added is decided in LEAD6 of [decisions.md](requirements/decisions.md). Routes Stonks refuses live in `src/stonks/connections/route_policy.py`. Every route that can place orders also has to pass the broker checks (`tests/integration/brokers`) in the installed version, or it only reads. A route that never places orders has one row that says so.

## The routes

| Route | Fact | Value | Checked | Source |
|---|---|---|---|---|
| Interactive Brokers | Official API | TWS API through IB Gateway | 2026-12-14 | [beyond-competitors.md](design/beyond-competitors.md) |
| Interactive Brokers | Licence | Interactive Brokers Ireland Limited, Central Bank of Ireland, reference C423427, investment firm under MiFID | 2026-12-23 | [Central Bank of Ireland register](https://registers.centralbank.ie/FirmDataPage.aspx?firmReferenceNumber=C423427) |
| Interactive Brokers | Fractions | No. Its retail API refuses fractional orders, so Stonks sends whole shares | 2026-12-14 | [beyond-competitors.md](design/beyond-competitors.md#9-choices-and-why) |
| Interactive Brokers | Paper account | Yes, a paper account behind its own gateway | 2026-12-14 | [beyond-competitors.md](design/beyond-competitors.md) |
| Interactive Brokers | Resting stops | Yes, a stop rests at the broker | 2026-12-14 | [beyond-competitors.md](design/beyond-competitors.md) |
| Interactive Brokers | Fees | One tiered order in the euro area costs 1.25 euro, before third party fees | 2026-12-14 | [beyond-competitors.md](design/beyond-competitors.md#8-the-delivery-plan) |
| Interactive Brokers | Smallest order | One share | 2026-12-14 | [beyond-competitors.md](design/beyond-competitors.md#9-choices-and-why) |
| eToro | Official API | eToro public API with a key pair per environment | 2026-09-29 | [etoro.md](design/etoro.md) |
| eToro | Licence | eToro (Europe) Ltd, Cyprus Securities and Exchange Commission, licence 109/10 | 2026-12-15 | [eToro regulation page](https://www.etoro.com/customer-service/regulation-license/) |
| eToro | Fractions | Yes, where the instrument allows fractional units | 2026-09-29 | [etoro.md](design/etoro.md) |
| eToro | Paper account | Yes, a demo account with its own key | 2026-09-29 | [etoro.md](design/etoro.md) |
| eToro | Resting stops | No. The public API has no resting limit or stop order | 2026-09-29 | [etoro.md](design/etoro.md) |
| eToro | Fees | A stock costs 1 or 2 US dollars to open and again to close, by exchange. ETFs are free. Converting currency costs extra | 2026-12-23 | [eToro fees](https://www.etoro.com/trading/fees/) |
| eToro | Smallest order | The minimum position size eToro reports per instrument | 2026-09-29 | [etoro.md](design/etoro.md) |
| Alpaca | Official API | Alpaca trading API through its own library | 2026-12-23 | [Alpaca orders](https://docs.alpaca.markets/docs/orders-at-alpaca) |
| Alpaca | Licence | Alpaca Securities LLC, broker-dealer registered with the SEC, member of FINRA and SIPC. No EU licence is named there | 2026-12-23 | [Alpaca client summary](https://files.alpaca.markets/disclosures/library/FormCRS.pdf) |
| Alpaca | Fractions | Yes, for stocks it marks as fractionable, with day orders only | 2026-12-23 | [Alpaca fractional trading](https://docs.alpaca.markets/docs/fractional-trading) |
| Alpaca | Paper account | Yes, free, with its own key and address | 2026-12-23 | [Alpaca paper trading](https://docs.alpaca.markets/docs/paper-trading) |
| Alpaca | Resting stops | Yes for whole shares, good until cancelled. Alpaca cancels them after 90 days | 2026-12-23 | [Alpaca orders](https://docs.alpaca.markets/docs/orders-at-alpaca) |
| Alpaca | Fees | No commission in general. FINRA fees are passed on, one on sells and one on every trade | 2026-12-23 | [Alpaca client summary](https://files.alpaca.markets/disclosures/library/FormCRS.pdf), [Alpaca regulatory fees](https://docs.alpaca.markets/us/docs/regulatory-fees) |
| Alpaca | Smallest order | 1 US dollar for a fractional order, else one share | 2026-12-23 | [Alpaca fractional trading](https://docs.alpaca.markets/docs/fractional-trading) |
| Kraken | Official API | Kraken spot REST API with a key that cannot withdraw | 2026-12-29 | [Kraken add order](https://docs.kraken.com/api-reference/trading/add-order.md), [crypto-exchanges.md](design/crypto-exchanges.md) |
| Kraken | Licence | Payward Europe Solutions Limited, Central Bank of Ireland, crypto firm in ESMA's register since 2025-06-25 | 2026-12-25 | [crypto-exchanges.md](design/crypto-exchanges.md) |
| Kraken | Fractions | Yes, coins trade to 8 decimals | 2026-12-29 | [Kraken BTC/EUR limits](https://api.kraken.com/0/public/AssetPairs?pair=XBTEUR) |
| Kraken | Paper account | No. Stonks practises on its live quotes instead, and `validate=true` checks an order without placing it | 2026-12-25 | [crypto-exchanges.md](design/crypto-exchanges.md#practice) |
| Kraken | Resting stops | Kraken takes them. Stonks sends it market and limit orders only for now | 2026-12-29 | [Kraken add order](https://docs.kraken.com/api-reference/trading/add-order.md) |
| Kraken | Fees | First tier 0.40% maker and 0.80% taker, no minimum | 2026-12-29 | [Kraken fees](https://www.kraken.com/pro/fees) |
| Kraken | Smallest order | Per coin. For BTC in euro 0.00006 BTC and 0.45 euro | 2026-12-29 | [Kraken BTC/EUR limits](https://api.kraken.com/0/public/AssetPairs?pair=XBTEUR) |
| Trading 212 | Automatic trading | Refused. Its API terms (sections 4.2(a), 6.2 and 6.3) forbid algorithmic trading | 2026-12-14 | [beyond-competitors.md](design/beyond-competitors.md#9-choices-and-why) |
| SnapTrade | Trading | None. It links accounts at many brokers, and Stonks asks it for a connection that only reads | 2026-12-25 | [SnapTrade connection types](https://docs.snaptrade.com/reference/Authentication/Authentication_loginSnapTradeUser) |
| DEGIRO | Trading | None. Stonks reads its CSV exports only | 2026-09-29 | [degiro.md](design/degiro.md) |

## Keeping it current

When a fact is checked again, change its value if it moved and put the new date in its row. A fact that cannot be confirmed becomes "Not checked" rather than keeping an old date.

After a change to a broker's adapter run `uv run python -m tools.broker_conformance`. It runs the broker checks and, when they all pass, writes the new record (`src/stonks/execution/brokers/conformance.json`). Commit that file with the change. Without it the route only reads, and `tests/integration/brokers/test_broker_conformance.py` fails.
