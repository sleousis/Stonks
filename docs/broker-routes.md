# Broker routes

This page lists each way Stonks can reach a broker, with the facts that decide what it may do there. Each fact carries the date it was last checked on the broker's own pages or in the design notes named below. A test (`tests/unit/test_broker_routes_doc.py`) fails when a checked date is older than 180 days, so the facts get checked again. A cell that says "Not checked" is a known gap, not a fact.

Which routes may be added is an owner question (LEAD6 in [open-questions.md](requirements/open-questions.md)). Routes Stonks refuses live in `src/stonks/connections/route_policy.py`. Every route that can place orders also has to pass the broker checks (`tests/integration/brokers`) in the installed version, or it only reads.

## The routes

| Route | Fact | Value | Checked | Source |
|---|---|---|---|---|
| Interactive Brokers | Official API | TWS API through IB Gateway | 2026-12-14 | [beyond-competitors.md](design/beyond-competitors.md) |
| Interactive Brokers | Licence | Not checked | Not checked | |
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
| eToro | Fees | Not checked | Not checked | |
| eToro | Smallest order | The minimum position size eToro reports per instrument | 2026-09-29 | [etoro.md](design/etoro.md) |
| Alpaca | Official API | Alpaca trading API through its own library | Not checked | |
| Alpaca | Licence | Not checked | Not checked | |
| Alpaca | Fractions | Not checked | Not checked | |
| Alpaca | Paper account | Not checked | Not checked | |
| Alpaca | Resting stops | Not checked | Not checked | |
| Alpaca | Fees | Not checked | Not checked | |
| Alpaca | Smallest order | Not checked | Not checked | |
| Trading 212 | Automatic trading | Refused. Its API terms (sections 4.2(a), 6.2 and 6.3) forbid algorithmic trading | 2026-12-14 | [beyond-competitors.md](design/beyond-competitors.md#9-choices-and-why) |
| DEGIRO | Trading | None. Stonks reads its CSV exports only | 2026-09-29 | [degiro.md](design/degiro.md) |

## Keeping it current

When a fact is checked again, change its value if it moved and put the new date in its row. A fact that cannot be confirmed becomes "Not checked" rather than keeping an old date.
