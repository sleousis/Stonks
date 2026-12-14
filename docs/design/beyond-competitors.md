# Better than the competitors

Status: plan, not built. Written 2026-12-14. The requirements are [LEAD](../requirements/lead.md), 217 rows in ten stages. The choices are LEAD9 to LEAD22 in [decisions.md](../requirements/decisions.md), made by Claude and open to the owner's change. Eight questions wait for the owner in [open-questions.md](../requirements/open-questions.md) (LEAD1 to LEAD8).

Competitor facts were read on their official pages on 2026-12-14. "Excerpt" means only a search excerpt was seen. The links are in the [source list](../requirements/lead.md#sources). Nothing here is legal, tax or investment advice.

## 1. The short version

Stonks cannot beat these products on size. It can beat each of them on something a person can check.

| Competitor | It leads on | Stonks aims to be better at | The proof |
|---|---|---|---|
| QuantConnect | Brokers, second and tick data, futures, cloud | Saying why the real result differs from the test, in parts that add up | The parts sum to the gap within 1 basis point |
| Composer | 175,000 investors, 2,000+ shared strategies, a finished editor with AI | A library ordered by evidence, usable in the EU and with no broker | A test fails when a high return with weak evidence is listed first |
| NautilusTrader | Engine speed, order books, venues | One decision path from test to real money, checked every day | A daily replay gives the same orders. A public benchmark shows our losses too |
| Freqtrade | Live crypto on about a dozen exchanges | Few exchanges, each proven, with keys that cannot withdraw | No order sent twice in 1,000 fault runs per route |
| Portfolio123 | 20 years of stock data, ranking tools | Saying per value how well the past is known | 99% match with the figures companies filed with the SEC |

The owner's six gaps come first, in the owner's order: a real-money record, regular investing, easy building, more brokers, live prices and intraday, live crypto and options.

**The honest limit.** Code can close gaps 2 to 6. It cannot close gap 1. That needs the owner's account, the owner's money and about a year of trading days. Nothing in this plan makes a strategy profitable.

## 2. Where Stonks stands today

| Gap | What works | What is missing |
|---|---|---|
| 1 Real-money record | Five live stages with gates (`src/stonks/production/live/`), a path to real money, order costs, reruns of lab results | No real-money stage has run. No frozen expectation, no replay of the live period, no seal, no public page. All ten starter funds are US funds that an EU retail client cannot buy |
| 2 Regular investing | Deposits on simulated portfolios, a rebalancing planner, conversion, tax lots | No plan, no schedule, no carry-over, no test with deposits. A 200 euro deposit into 50,000 euro stays cash under today's smallest-change rule |
| 3 Easy building | The form Studio, templates, the assistant. Stages 0 and 1 of the [visual Studio](visual-studio.md) are being built | A switch between two sets of names, a fixed mix, a library by evidence, stored results for the built-in ideas |
| 4 More brokers | Interactive Brokers and eToro trade. DEGIRO is file import | One shared test suite for all adapters. eToro sizes round down to whole shares although its adapter can send fractions |
| 5 Live prices, intraday | A stream, an engine with crash recovery, one driver for test, paper and live | Both are off. No page shows a live price. No European feed. Gaps in a session and one-venue volume are probably handled wrongly |
| 6 Live crypto and options | Crypto data, tests and paper. A live options path that closes and rolls | No exchange adapter, a live submit window that follows New York only, no strategy that opens options, crypto test costs that are too low |

Beyond the gaps: statements loaded from the vendor are treated as first filed although nothing proves it, estimates are overwritten at each refresh, and ranking uses one factor at a time.

## 3. QuantConnect

**What it leads on**

- About 21 live routes besides paper, futures included.
- Tick, second and minute data for US stocks in its paid plans. Order book depth is not mentioned on that page.
- Cloud machines. Live trading starts at USD 84 a month. An 8-core node is USD 96 a month.
- A backtest that runs beside every live deployment. Its page names possible causes of a gap and describes no automatic split.

**What we will do**

- Run the same comparison for every real-money portfolio, add the model book, and split the gap by cause (REQ-LEAD-GAP-1, -2 and -10).
- Prove each route with one shared suite before it may take live orders (REQ-LEAD-BRK-1 to -5).
- Add futures for research and paper, sized by full contract value (REQ-LEAD-FUT-1 to -4).
- Use ticks where they improve fills and cost estimates, for a few chosen tickers (REQ-LEAD-TICK-1 to -5).
- Use the home PC's 32 threads first, and rent a machine only for a rare large run under a hard cap (REQ-LEAD-RENT-1 to -4).

**How we prove it**

| Measure | QuantConnect | Stonks target |
|---|---|---|
| Live against test | Two curves and a list of causes | Parts that add up within 1 basis point |
| Orders sent twice | We saw no figure | 0 in 1,000 fault runs per adapter, in public code |
| Price to trade live | From USD 84 a month | No platform fee |

**Where we will not compete:** the number of routes, years of futures and tick data, cloud size, always-on hosting. Several of its routes are for US clients or institutions.

## 4. Composer

**What it leads on**

- More than 175,000 investors and 2,000+ shared strategies, by its own page of June 2026. An earlier post said 3,000+.
- A finished editor with if/else, weights and filters, and building with AI in plain English.
- Returns per strategy with deposits taken out, and since June 2026 the test drawn beside the live line.

**What it does not do**

- It serves US residents only, by its terms. A person living in the EU cannot use it.
- Its public list showed returns of 4,067%, 1,783% and 1,373% first, so it looks sorted by return. We saw no count of how many versions were tried.
- It stopped crypto on 2026-01-31.

**What we will do**

- A library where an entry climbs by evidence: idea only, tested, passed the robustness tests, held up in its lockbox, held up on paper. Failed ideas stay visible (REQ-LEAD-LIB-1 to -4, REQ-LEAD-IDEA-2). It waits for LEAD5.
- The two blocks its own tutorial needs and FLOW lacks: Switch and Fixed mix (REQ-LEAD-DRAW-1, -2 and -4).
- A pass mark before building by describing is on by default, in both languages (REQ-LEAD-AI-1).
- A monthly plan that places the buys, carries what is left and works with no broker (REQ-LEAD-PLAN-1 to -10).

**How we prove it**

| Measure | Composer | Stonks target |
|---|---|---|
| Usable by an EU resident | No | Yes, and with no broker |
| What its list puts first | Looks like the highest return | Evidence, guarded by a test |
| Times an idea was tried | Not shown, as far as we saw | Beside every result |
| AI accuracy | No figure found | At least 18 of 20 in English and in Greek |
| Monthly investing | A deposit and a separate buy. We found no page saying a deposit is invested by itself | One plan. 12 taps on a phone, 99% of dates explained, every cent accounted for |

**Where we will not compete:** the number of people and strategies, being its own broker, a native phone app, and a large cloud model behind its AI.

## 5. NautilusTrader

**What it leads on**

- A compiled core written for events, with tick, quote and order book data at three depths.
- About 22 integrations, Interactive Brokers and large crypto venues among them.
- The same strategy code in test and live.

We found no official figure for events per second. "Nanosecond" on its site is the precision of its timestamps. It calls itself beta and warns of breaking changes.

**What we will do**

- Publish one benchmark that runs the same cases in Stonks, NautilusTrader and LEAN, counts only cases with equal trades, and shows where we lose (REQ-LEAD-SPEED-1 to -3).
- Score whole blocks of tickers and days in one call, which the code suggests is the slow part today. The time split proves that first (REQ-LEAD-SPEED-5 and -6).
- Replay each intraday paper day through the backtest and alert on any difference (REQ-LEAD-INTRA-5).

**How we prove it:** a normal daily test of 500 stocks over 20 years in under 10 seconds on one core. That number is a proposal with no baseline, and it is set again after the first measurement.

**Where we will not compete:** raw event speed, order book replay, queue position and reaction time. Expect to lose the minute-bar case and publish the loss. We will not claim to be faster overall.

**Why not use its engine.** One order pipeline serves the trading run, the backtest and the intraday engine. Halts, reconcile and go-live evidence rest on that. A second engine would decide and fill in its own way. It would cost 2 to 4 months and steady upkeep, by our estimate. As a yardstick it costs days.

## 6. Freqtrade

**What it leads on**

- 12 spot exchanges and 7 futures exchanges named on its page, with more that its users tested.
- Stops that rest at the exchange on most of them, placed right after the fill.
- Years of real orders by many users.

**What we will do**

- One adapter family on the free CCXT library, the same library Freqtrade uses, with each exchange as one small profile (REQ-LEAD-COIN-5 and -6).
- Only exchanges in the EU register of authorised crypto firms. Kraken first, then Bitvavo if it agrees in writing (REQ-LEAD-COIN-7, -19 and -20). It waits for LEAD6.
- Refuse a key that can withdraw money (REQ-LEAD-COIN-8 and -9).
- A stop at the exchange within 60 seconds, or a written acceptance (REQ-LEAD-COIN-14 and -16).
- Honest costs. Our crypto tests charge a 0.10% fee today, while the first taker tier is 0.25% at Bitvavo and 0.80% at Kraken (REQ-LEAD-COIN-1).

**How we prove it**

| Measure | Freqtrade | Stonks target |
|---|---|---|
| Keys that can withdraw | Its configuration page names no check. That is not proof that none exists | Refused, with a daily recheck |
| What one view holds | Crypto only | Stocks, coins and options, one kill switch, one set of tax files |
| Orders sent twice | We saw no figure | 0 in 1,000 fault runs |

**Where we will not compete:** the number of exchanges, and crypto futures. The EU regulator said in February 2026 that perpetual futures are likely to fall under its retail limits for contracts for difference. Stonks will not offer them.

## 7. Portfolio123

**What it leads on**

- US, Canadian and European stocks, with Asia and emerging markets since 2026-12-02.
- Up to 20 years of statements from FactSet with delisted names, in its USD 2,400 a year plan. A second region adds 40%.
- Ranking trees, rank tests with up to 20 buckets, estimates from about 2002, and machine learning billed by the hour.

**What its own help page says:** its statement feed does not strictly follow a point-in-time approach, later figures are filled back, and the same system can give different results on different days.

**What we will do**

- Grade every statement value: as filed, seen live, loaded later or date assumed. Show the mix beside each result (REQ-LEAD-HIST-1 to -4).
- Read US figures as first filed from the SEC's free data (REQ-LEAD-HIST-8 to -12).
- Build ranking trees, rank tests after costs, and separate buy and sell ranks, with every look counted and the last year locked (REQ-LEAD-RANK-1 to -12).

**How we prove it**

| Measure | Portfolio123 | Stonks target |
|---|---|---|
| Old statement values | Filled back, said on a help page | A grade on each value, beside the result |
| Same test, later date | Can differ | The same numbers, or the changed tickers named |
| Times a system was tried | No count found on its pages | Counted and shown |
| US as-filed values | Not stated | 99% match on 200 companies, 50 of them delisted |
| Price | USD 300 to 2,400 a year, one region | No extra fee on the data plan already paid |

**Where we will not compete:** statement history before about 2009, estimates from before we start storing them, deep European and Canadian statements, and 4,300 ready factors. A paid source could fill part of the first. Sharadar lists USD 399 a year, and its personal licence is for one person. Do not buy it before the free data is measured (REQ-LEAD-HIST-15).

## 8. The delivery plan

Effort is a rough guess for one lane of work with tests and docs. Nothing was measured. All stages together are about 52 to 74 weeks for one lane. Stages whose files do not overlap can run side by side.

| Stage | What a person gets | Effort | Needs first | New running cost | Waits for the owner |
|---|---|---|---|---|---|
| 0 Right numbers, clocks started | Dates on the path to real money, European starters, true crypto costs, fractions at eToro, graded history, estimates stored from now on | 2 to 3 weeks | Nothing | None. Up to 30,000 of the vendor's calls a week, spread out | Nothing |
| 1 Ready for the first real order | A declared record with daily seals, a frozen expectation, real result, model and test on one chart | 3 to 4 weeks | Stage 0 for the gate | None | LEAD1, LEAD3, the broker account |
| 2 A monthly plan | 200 euro a month on paper or as reminders, with a replay over past years | 3 to 4 weeks | Nothing | None | LEAD4 before real money |
| 3 Easy building and a library | Switch and Fixed mix, ideas with their results, the library, AI with a pass mark | 8 to 11 weeks | FLOW stages 0 to 4, part by part | None. One night of computing for the first results | LEAD5 |
| 4 More brokers | Every route through one suite, plans on real accounts, maybe Saxo | 3 to 4 weeks, Saxo 2 more | Stages 1 and 2 for real plans | None known. Saxo's fees are not confirmed | LEAD6 for Saxo |
| 5 Live prices and intraday | Prices with age and source, European feeds, an intraday paper portfolio from the phone | 4 to 6 weeks, then 20 trading days | Stage 0 stream fixes | None on the current data plan | LEAD7 and the vendor's written answer |
| 6 Live crypto and options | Kraken, then Bitvavo if allowed, coins at Interactive Brokers, options strategies with a known worst loss | 7 to 10 weeks, then 30 days on one exchange and one options expiry | Stage 4 suite | Trading fees. Options quotes USD 1.50 a month, waived at USD 20 of commissions | LEAD6, an exchange account |
| 7 Deep stock data and ranking | As-filed US figures, ranking trees, rank tests, a trained model as one factor | 9 to 13 weeks | Stage 0 grades | None | LEAD8 |
| 8 Speed, fine data and futures | The public benchmark, faster tests, ticks for fills, futures on paper | 10 to 15 weeks | Stage 5 for ticks | Optional, see below | LEAD6 for live futures |
| 9 The proof, in public | The gap by cause, months checked against the broker, a public page, outside testers | 3 to 4 weeks of work and 252 sessions of waiting | The first real order | None on a free static host. A legal opinion, price not known | LEAD2 and a legal check |

**What can run at once**

- Stages 0, 1 and 2 can start together. Each owns its own files.
- Stage 3 follows the Studio's own stages.
- Stage 7 needs nobody and no broker, so it can fill any waiting time.
- Stage 9 begins by itself with the first real order.

**Earliest dates for gap 1**

| Starting point | First real order | A year of proof |
|---|---|---|
| Everything from zero on 2026-12-15 (63 paper days, 5 read-only days, 20 clean broker-paper days) | Around 22 April 2027 | Around late April 2028 |
| A strategy has already finished its paper period and the gateway starts on 2026-12-21 | Around 27 January 2027 | Around late January 2028 |

Both are best cases from the New York calendar. They assume an approved and funded account, and one bad session restarts the clean count. We did not look at how many paper days the installed app already has.

**Existing rows that must also be done before the first real order.** They are not repeated in LEAD: REQ-EXEC-STAGE-7 (rehearsals), REQ-EXEC-DOWN-2, -3, -4, -5 and -8 (stops and the PC-off drill), REQ-EXEC-SAFE-14 and -15, REQ-OPS-ABS-1 to -4, REQ-ACCT-REG-7 and REQ-QUAL-THR-5.

### Only the owner can do

- Open, fund and get approval for the broker account, and answer the retail or professional question truthfully.
- Set up the second username and phone approval, and approve the login each week.
- Choose the amount and the first strategy, and promote each stage.
- Ask the data vendor in writing who may see live prices, and whether an index line may be public.
- Open an exchange account if crypto is wanted, and ask Bitvavo about its terms.
- Get legal and tax advice before anything is published.

### Running cost in one place

| Item | Price | When |
|---|---|---|
| EODHD All-in-one | 99.99 a month | Paid already |
| Interactive Brokers US data bundle | USD 10 a month, waived at USD 30 of commissions (excerpt) | Stage 1 |
| US options quotes | USD 1.50 a month, waived at USD 20 of commissions | Stage 6 |
| US tick history | Included or USD 9.99 a month. The vendor's pages disagree | Stage 8, optional |
| Futures history | From USD 0.50 a GB | Stage 8, optional |
| Rented machines | Up to the cap, 20 EUR a month | Stage 8, optional |
| Timestamps and a static page | Free on the services we read about | Stages 1 and 9 |

What 200 euro a month costs at the broker: one tiered order in the euro area is 1.25 euro or 0.63%, five orders are 3.1%, before third party fees. The plan therefore buys fewer tickers per date (REQ-LEAD-COST-2).

## 9. Choices and why

| Question | Chosen | Not chosen, and why |
|---|---|---|
| Proof that a record was not edited | A hash chain and an outside timestamp | Database triggers alone, which the PC's owner can drop. A paid notary, which adds cost and little more |
| Public page | Static files on another host | Opening the app to the internet, which the deploy guide forbids |
| Monthly investing | A plan that buys only what is furthest below target | Using the planner as it is. It sells to exact weights and creates tax for 200 euro |
| Fractions | eToro where the instrument allows it. Whole shares with carry-over at Interactive Brokers, or its own plan set up by hand | Sending fractions to Interactive Brokers. Its retail API refuses them. Trading 212, whose terms forbid algorithmic trading |
| Order of the library | A named evidence level | One score, which can be gamed and hides its reasons |
| Crypto | One library behind our seams | One vendor library per exchange, or a second trading program with its own ledger |
| Engine | Ours, with block scoring | A second engine inside the product |
| Old statements | Grade them, then load the SEC's free data | Buying data before the gap is measured |
| Ranking | A ranking system behaves as a factor, so every tool takes it | A second ranking engine beside the factor library |

## 10. Rules in the EU

These limits are real for a retail user, and the rows follow them. This is a layman's reading.

- **US funds.** A retail client in the EU generally cannot buy a US fund that has no key information document. That is why the starter set and the first live strategy matter.
- **Public results.** The EU regulator's leaflet of January 2026 says that promoting a strategy in public can count as an investment recommendation, and that a line saying "not advice" does not protect you.
- **Crypto.** The change-over period for crypto firms ended on 2026-07-01. Only firms in the EU register are on our list.
- **Fractions.** A derivative on part of a share is not a fractional share and must not be called one.
- **Data.** The vendor's terms for a personal plan bar sharing access and showing the data to others. They do not mention family.

## 11. What was checked and what was not

**Checked:** code on main at c602c881b, by reading. Competitor prices, features and terms on their own pages, with a few re-read while this document was written.

**Not confirmed**

- Whether the same-day gap filling fails in a real session. It follows from the vendor's page and needs a live check.
- Which European funds eToro offers in fractions as the real fund, and whether Interactive Brokers converts currency by itself for an API order.
- Which exchanges report a key's permissions by API.
- Saxo's fees, custody cost and fractions.
- Whether the data plan includes US ticks or futures.
- What share of delisted US companies can be matched to the SEC's numbers.
- Every speed and effort number in this plan.
- Interactive Brokers refused some direct reads, so a few of its prices come from search excerpts.

## 12. Main risks

1. **Too much at once.** 217 rows are more than a year of work. Stages 0 to 2 bring the most for the least, so the rest can wait without harm.
2. **A first year that loses money.** It may happen. The record must show it, or the whole idea of an honest record is worth nothing.
3. **One year proves little.** At a yearly Sharpe ratio of 1 it takes about 2.7 years to be 95% sure that a result is above zero. The page says so.
4. **Upkeep per route.** Each exchange changes its API. Add one only when the last one has run clean.
5. **The vendor's answer.** If live prices may not be shown to the family, each person needs their own broker's prices.
6. **Memory.** The PC has 31 GB. Ranking runs and data loads wait in the queue and never push out a trading run.
