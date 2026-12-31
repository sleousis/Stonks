# Better than the competitors

Status: plan, not built. Written 2026-12-14. The requirements are [LEAD](../requirements/lead.md), 225 rows in ten stages, one of them in two parts. The choices are LEAD9 to LEAD22 in [decisions.md](../requirements/decisions.md), made by Claude and open to the owner's change. Ten questions to the owner (LEAD1 to LEAD8, LEAD23 and LEAD24) were answered by Claude at the owner's request on 2026-12-22. The [answers](../requirements/decisions.md#ten-open-questions-answered-by-claude) are open to the owner's change too. What still needs a person is in [open-questions.md](../requirements/open-questions.md).

Competitor facts were read on their official pages on 2026-12-14. "Excerpt" means only a search excerpt was seen. The links are in the [source list](../requirements/lead.md#sources). Nothing here is legal, tax or investment advice.

Which open source rival code to adopt, port or rebuild, with licences: [open-source-adopt-or-build.md](open-source-adopt-or-build.md). What to take from Vibe-Trading, an open source AI research agent: [vibe-trading-study.md](vibe-trading-study.md).

Where Stonks spends its time and how to make it faster and leaner, including the verdict on changing language: [performance-plan.md](performance-plan.md).

## 1. The short version

Stonks cannot beat these products on size. It can beat each of them on something a person can check.

| Competitor | It leads on | Stonks aims to be better at | The proof |
|---|---|---|---|
| QuantConnect | Brokers, second and tick data, futures, cloud | Saying why the real result differs from the test | At most 10 basis points a month, or 20% of the gap, stay unexplained. A planted fee, missed fill and late price are each found |
| Composer | 175,000 investors, 2,000+ shared strategies, a finished editor with AI | A library ordered by evidence, usable in the EU and with no broker | A test fails when a high return with weak evidence is listed first |
| NautilusTrader | Engine speed, order books, venues | Checking every day that the test still decides what the engine decided. It shares our aim of one strategy code for test and live, so that is no lead | A daily replay of each paper and real-money day, with an alert on any difference. A public benchmark shows our losses too |
| Freqtrade | Live crypto on about a dozen exchanges | Few exchanges, each proven, with keys that cannot withdraw | A report each quarter counts real orders sent twice, target 0. Kraken keys that can withdraw are always refused |
| Portfolio123 | 20 years of stock data, ranking tools | Saying per value how well the past is known | A grade on each value, 30 filings checked by hand, and the share of values the data vendor has changed since |

The owner's six gaps come first, in the owner's order: a real-money record, regular investing, easy building, more brokers, live prices and intraday, live crypto and options.

**The honest limit.** Code can close gaps 2 to 6. It cannot close gap 1. That needs the owner's account, the owner's money, up to a year on paper first and then about a year of real trading days. Nothing in this plan makes a strategy profitable.

## 2. Where Stonks stands today

| Gap | What works | What is missing |
|---|---|---|
| 1 Real-money record | Five live stages with gates (`src/stonks/production/live/`), a path to real money, order costs, reruns of lab results | No real-money stage has run. No frozen expectation, no replay of the live period, no seal, no public page. All ten starter funds are US funds that an EU retail client cannot buy |
| 2 Regular investing | Deposits on simulated portfolios, a rebalancing planner, conversion, tax lots | No plan, no schedule, no carry-over, no test with deposits. A 200 euro deposit into 50,000 euro stays cash under today's smallest-change rule |
| 3 Easy building | The form Studio, templates, the assistant. Stages 0 and 1 of the [visual Studio](visual-studio.md) are being built | A switch between two sets of names, a fixed mix, a library by evidence, stored results for the built-in ideas |
| 4 More brokers | Interactive Brokers and eToro trade. DEGIRO is file import | One shared test suite for all adapters. eToro sizes round down to whole shares although its adapter can send fractions |
| 5 Live prices, intraday | A stream, an engine with crash recovery, one driver for test, paper and live | Both are off. No page shows a live price. No European feed. Gaps in a session and one-venue volume are probably handled wrongly |
| 6 Live crypto and options | Crypto data, tests and paper. A live options path. An adapter for Kraken that reads and checks its key, and options strategies that run each day on paper | No practice stage for an exchange, so no real coin buy yet, a live submit window that follows New York only, crypto test costs that are too low |

Beyond the gaps: statements loaded from the vendor are treated as first filed although nothing proves it, estimates are overwritten at each refresh, and ranking uses one factor at a time.

## 3. QuantConnect

**What it leads on**

- About 21 live routes besides paper, futures included.
- Tick, second and minute data for US stocks in its paid plans. Order book depth is not mentioned on that page.
- Cloud machines. Live trading starts at USD 84 a month. An 8-core node is USD 96 a month.
- A backtest that runs beside every live deployment. Its page names possible causes of a gap and describes no automatic split.

**What we will do**

- Run the same comparison for every real-money portfolio, add the model book, and split the gap by cause (REQ-LEAD-GAP-1, -2 and -10). One part is always what is left over, so the parts adding up proves nothing. The size of that part is the measure.
- Prove each route with one shared suite before it may take live orders (REQ-LEAD-BRK-1 to -5).
- Add futures for research and paper, sized by full contract value (REQ-LEAD-FUT-1 to -4).
- Use ticks where they improve fills and cost estimates, for a few chosen tickers (REQ-LEAD-TICK-1 to -5).
- Use the home PC's 32 threads first, and rent a machine only for a rare large run under a hard cap (REQ-LEAD-RENT-1 to -4).

**How we prove it**

| Measure | QuantConnect | Stonks target |
|---|---|---|
| Live against test | Two curves and a list of causes | Unexplained part at most 10 basis points a month or 20% of the gap, and three planted causes each found |
| Orders sent twice | We saw no figure, which is not a win for us | 0 among real orders, counted each quarter (REQ-LEAD-BRK-13) |
| Monthly cost to trade live | From USD 84 in its cloud, with minute data for US stocks in every plan | About 100 for the data plan. Not cheaper |

Before any real order exists, each adapter also runs 1,000 generated fault runs. They use fake brokers, and 0 in 1,000 only shows a rate below about 0.3%.

**On price we do not win.** The full comparison:

| Product | The software | Data | Together per month |
|---|---|---|---|
| QuantConnect cloud | USD 84 | Minute data for US stocks included | From USD 84 |
| LEAN on your own PC | Free, Apache 2.0. Its README documents live trading on your own PC through its command line tool, which needs a paid plan. Without that tool you set it up yourself | Bring your own | Your data cost |
| NautilusTrader, Freqtrade | Free | Bring your own. Exchange data is mostly free | Near zero for crypto |
| Portfolio123 | USD 300 to 2,400 a year | Included, one region | USD 25 to 200 |
| Stonks | No fee | EODHD All-in-one at 99.99, about 1,200 a year. Daily prices from a free source also work, with less data | About 100, or near zero with daily prices only |

Broker fees come on top everywhere. One Stonks data plan serves one install, not one person. Live prices are the exception: only the holder of the data key sees them until the vendor agrees in writing (LEAD7).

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

- A library where an entry climbs by evidence: idea only, tested, passed the robustness tests, held up in its lockbox, held up on paper. Failed ideas stay visible (REQ-LEAD-LIB-1 to -4, REQ-LEAD-IDEA-2). It stays inside this install and never ranks people (LEAD5).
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
| Monthly investing | A deposit that repeats, and a queued buy that runs by itself once the cash arrives and expires after 30 days. We found no page saying the buy repeats | One plan that repeats. 12 taps on a phone, 99% of dates explained, every cent accounted for |

**For monthly investing the real rivals are the brokers.**

| | Interactive Brokers | eToro | Stonks plan |
|---|---|---|---|
| Who can use it | Clients of its Irish company too | Its own clients | Anyone, with no broker as reminders |
| Smallest amount | 10 euro | USD 25 | None on paper. At a broker, one whole share or its smallest order |
| Schedule | Weekly, monthly, quarterly and more | Monthly | Weekly, monthly, quarterly |
| Fractions | Yes, European funds included | Yes | eToro where allowed. Not by API at Interactive Brokers |
| Several funds to a target mix | One plan per fund | One plan per fund | Buys what is furthest below target, carries the rest |
| Test on past years, cost limit per date | Not seen | Not seen | Yes |

**Use the broker's own plan** for one or two funds and a small amount. It is simpler, buys fractions and runs while the home PC is off. Stonks writes the steps for it and follows the fills (REQ-LEAD-BUY-9). The Stonks plan is worth it for a mix, for a person with no broker, or to see cost and history first.

**Where we will not compete:** the number of people and strategies, being its own broker, a native phone app, and a large cloud model behind its AI.

## 5. NautilusTrader

**What it leads on**

- A compiled core written for events, with tick, quote and order book data at three depths.
- About 22 integrations, Interactive Brokers and large crypto venues among them.
- The same strategy code in test and live.

Its own benchmark file (baseline of 2026-08-10, on a 64-core Threadripper 9980X) runs 20,000 events in 23.3 ms for a plain replay and 37.3 ms for a moving average cross on bars. By our arithmetic that is about 860,000 and 540,000 events a second. Later entries in the same file report a faster replay. "Nanosecond" on its site is the precision of its timestamps. It calls itself beta and warns of breaking changes.

**What we will do**

- Publish one benchmark that runs the same cases in Stonks, NautilusTrader and LEAN, counts only cases with equal trades, and shows where we lose (REQ-LEAD-SPEED-1 to -3).
- Score whole blocks of tickers and days in one call, which the code suggests is the slow part today. The time split proves that first (REQ-LEAD-SPEED-5 and -6).
- Replay each intraday day, on paper or with real money, through the backtest and alert on any different decision (REQ-LEAD-INTRA-5).

**How we prove it:** a normal daily test of 500 stocks over 20 years in under 10 seconds on one core, and in at most twice NautilusTrader's time on the same PC (REQ-LEAD-SPEED-4). 10 seconds is about 250,000 bars a second, under half its published event rate, so we would still lose. The target is to be fast enough that nobody waits. It has no baseline, and it is set again after the first measurement.

**Where we will not compete:** raw event speed, order book replay, queue position and reaction time. Expect to lose both the daily and the minute-bar case and publish the loss. We will not claim to be faster overall.

**Why not use its engine.** One order pipeline serves the trading run, the backtest and the intraday engine. Halts, reconcile and go-live evidence rest on that. A second engine would decide and fill in its own way. It would cost 2 to 4 months and steady upkeep, by our estimate. As a yardstick it costs days.

## 6. Freqtrade

**What it leads on**

- 12 spot exchanges and 7 futures exchanges named on its page, with more that its users tested.
- Stops that rest at the exchange on most of them, placed right after the fill.
- Years of real orders by many users.

**What we will do**

- One adapter family on the free CCXT library, the same library Freqtrade uses, with each exchange as one small profile (REQ-LEAD-COIN-5 and -6).
- Only exchanges in the EU register of authorised crypto firms. Kraken first, then Bitvavo if it agrees in writing (REQ-LEAD-COIN-7, -19 and -20). Coins at Interactive Brokers come after them (LEAD6).
- Refuse a key that can withdraw money. Kraken's API reports what a key may do, so there it is automatic and has no way round it (REQ-LEAD-COIN-8 and -9).
- A stop at the exchange within 60 seconds, or a written acceptance (REQ-LEAD-COIN-14 and -16).
- Honest costs. Our crypto tests charged a 0.10% fee until REQ-LEAD-COIN-1 was built, while the first taker tier is 0.80% at Kraken, 0.25% on Bitvavo's euro markets and 0.18% at Interactive Brokers with a minimum of USD 1.75, capped at 1% of the trade. With no exchange chosen we use the highest, 0.80% (REQ-LEAD-COIN-1).

**How we prove it**

| Measure | Freqtrade | Stonks target |
|---|---|---|
| Keys that can withdraw | Its configuration page names no check. That is not proof that none exists | Refused by asking the exchange, with a daily recheck. Kraken first |
| What one view holds | Crypto only | Stocks, coins and options, one kill switch, one set of tax files |
| Orders sent twice | We saw no figure, which is not a win for us | 0 among real orders, counted each quarter |

**Where we will not compete:** the number of exchanges, and crypto futures. The EU regulator said in February 2026 that perpetual futures are likely to fall under its retail limits for contracts for difference. Stonks will not offer them.

## 7. Portfolio123

**What it leads on**

- US, Canadian and European stocks, with Asia and emerging markets since 2026-12-02.
- Up to 20 years of statements from FactSet with delisted names, in its USD 2,400 a year plan. A second region adds 40%.
- Ranking trees, rank tests with up to 20 buckets, estimates from about 2002, and machine learning billed by the hour.

**What its own help page says:** its statement feed does not strictly follow a point-in-time approach, later figures are filled back, and the same system can give different results on different days. The same page also says that its own testing found this "did not significantly impact the accuracy" of its data, that it tracks the changes its supplier makes, and that a setting named "PIT Method - Prelims" leaves out preliminary figures. The page was last updated about 3 years ago, so this may have improved.

So the fair edge is small and clear: Stonks shows a grade on each value. How much that matters is measured, not assumed (REQ-LEAD-HIST-16).

**What we will do**

- Grade every statement value: as filed, seen live, loaded later or date assumed. Show the mix beside each result (REQ-LEAD-HIST-1 to -4).
- Read US figures as first filed from the SEC's free data (REQ-LEAD-HIST-8 to -12).
- Build ranking trees, rank tests after costs, and separate buy and sell ranks, with every look counted and the last year locked (REQ-LEAD-RANK-1 to -12).

**How we prove it**

| Measure | Portfolio123 | Stonks target |
|---|---|---|
| Old statement values | Filled back and tracked, said on a help page about 3 years old | A grade on each value, beside the result |
| Same test, later date | Can differ | The same numbers, or the changed tickers named |
| Times a system was tried | No count found on its pages | Counted and shown |
| US as-filed values | Not stated | 148 of 150 figures match when a person reads 30 filings, and the share the data vendor has changed is published. A 99% match with the SEC's data sets on 200 companies only proves the loading |
| Price | USD 300 to 2,400 a year, one region, data included | About 1,200 a year for the data plan, which also serves everything else. Not cheaper than its small plans |

**Where we will not compete:** statement history before about 2009, estimates from before we start storing them, deep European and Canadian statements, and 4,300 ready factors. A paid source could fill part of the first. Sharadar lists USD 399 a year, and its personal licence is for one person. Do not buy it before the free data is measured (REQ-LEAD-HIST-15).

## 8. The delivery plan

Effort uses one rate for every stage: one lane finishes 3 to 4 rows a week, with tests, docs, both languages and the phone. The rate is a guess, nothing was measured, and weeks are rounded up. All 225 rows together are about 56 to 75 weeks for one lane. Waiting for trading days comes on top where the table says so. Stages whose files do not overlap can run side by side.

| Stage | What a person gets | Effort | Needs first | New running cost | Waits for |
|---|---|---|---|---|---|
| 0 Right numbers, clocks started | Dates on the path to real money, European starters, true crypto costs, fractions at eToro, graded history, estimates stored from now on | 16 rows, 4 to 6 weeks | Nothing | None. Up to 30,000 of the vendor's calls a week, spread out | Nothing |
| 1 Ready for the first real order | A declared record with daily seals, a frozen expectation, real result, model and test on one chart | 16 rows, 4 to 6 weeks | Stage 0 for the gate | None | The amount and the broker account, both the trader's own choice. No row waits for them |
| 2a A monthly plan, first slice | 200 euro a month on paper or as reminders, with its cost shown, set up on a phone | 19 rows, 5 to 7 weeks | Nothing | None | Nothing |
| 2b A monthly plan, the rest | A replay over past years, drift and delisting handled, tax lots proved, the API, the CLI and MCP | 14 rows, 4 to 5 weeks | Stage 2a | None | Nothing |
| 3 Easy building and a library | Switch and Fixed mix, ideas with their results, the library, AI with a pass mark | 24 rows, 6 to 8 weeks | FLOW stages 0 to 4, part by part | None. One night of computing for the first results | Nothing |
| 4 More brokers | Every route through one suite, plans on real accounts, maybe Saxo | 22 rows, 6 to 8 weeks, Saxo may need more | Stages 1 and 2b for real plans | None known. Saxo's fees are not confirmed | Saxo's fees, custody cost and terms, for Saxo only |
| 5 Live prices and intraday | Prices with age and source, European feeds, an intraday paper portfolio from the phone | 14 rows, 4 to 5 weeks, then 20 trading days | Stage 0 stream fixes | None on the current data plan | The vendor's written agreement, only for showing its live prices to others than the key holder |
| 6 Live crypto and options | Kraken, then Bitvavo if allowed, coins at Interactive Brokers, options strategies with a known worst loss | 31 rows, 8 to 11 weeks, then 30 days on one exchange and one options expiry | Stage 4 suite | Trading fees. Options quotes USD 1.50 a month, waived at USD 20 of commissions | An account at Kraken, and Bitvavo's written answer for Bitvavo |
| 7 Deep stock data and ranking | As-filed US figures, ranking trees, rank tests, a trained model as one factor | 29 rows, 8 to 10 weeks | Stage 0 grades | None | Nothing |
| 8 Speed, fine data and futures | The public benchmark, faster tests, ticks for fills, futures on paper | 21 rows, 6 to 7 weeks | Stage 5 for ticks | Optional, see below | Nothing. Live futures stay out of scope (LEAD6) |
| 9 The proof, in public | The gap by cause, months checked against the broker, a public page, outside testers | 19 rows, 5 to 7 weeks of work and 252 sessions of waiting | The first real order | None on a free static host. A legal opinion, price not known | A legal check before anything is published, the vendor's written agreement for an index line, a licence before outside testers |

**What can run at once**

- Stages 0, 1 and 2a can start together. Each owns its own files.
- Stage 3 follows the Studio's own stages.
- Stage 7 needs nobody and no broker, so it can fill any waiting time.
- Stage 9 begins by itself with the first real order.

**Earliest dates for gap 1**

How long the paper period lasts depends on how good the strategy looks in its test. The go-live check asks for the longer of 63 days and the minimum track record at the strategy's own yearly Sharpe ratio, and stops at 252 days (`[golive]` in `config/default.toml`, `_min_days_check` in `src/stonks/production/golive.py`). After that come 5 read-only days and 20 clean broker-paper days.

| Yearly Sharpe ratio in the test | Paper days needed | First real order, paper starts 2026-12-15 | A year of record | First real order, paper starts after the build (2027-04-06) | A year of record |
|---|---:|---|---|---|---|
| 1 (and 1.5) | 252 | 24 January 2028 | 23 January 2029 | 10 May 2028 | 10 May 2029 |
| 2 | 173 | 30 September 2027 | 28 September 2028 | 18 January 2028 | 17 January 2029 |
| 3.3 | 65 | 27 April 2027 | 25 April 2028 | 13 August 2027 | 11 August 2028 |

- **Plan with the first line.** A tested Sharpe ratio above 2 is rare and often a sign of luck, so about January 2028 is the honest date.
- **Build time.** Stages 0 and 1 are 32 rows, and 14 existing rows below must be done too. At 3 to 4 rows a week that is 12 to 16 weeks for one lane, so from early March to early April 2027. The paper days can run while this is built, which is the left pair of dates. The right pair waits for the slow end of the build.
- **A strategy that is already promoted** skips the paper wait, but not the build. Its first real order is then about March or April 2027 at the earliest. We did not look at how many paper days the installed app has.
- **All dates are best cases** from the New York calendar, with normal returns, an approved and funded account and no bad session. One bad session restarts the clean count.
- **The shortcut.** A trader can promote a strategy before its check passes, with a written reason of at least 20 characters. That would save most of the paper wait. The first real-money portfolio does not use it (LEAD1), because the record would start with a strategy that has not shown it works on paper. It stays available to every trader as today.

**Existing rows that must also be done before the first real order.** They are not repeated in LEAD: REQ-EXEC-STAGE-7 (rehearsals), REQ-EXEC-DOWN-2, -3, -4, -5 and -8 (stops and the PC-off drill), REQ-EXEC-SAFE-14 and -15, REQ-OPS-ABS-1 to -4, REQ-ACCT-REG-7 and REQ-QUAL-THR-5.

### Only the owner can do

- Open, fund and get approval for the broker account, and answer the retail or professional question truthfully.
- Set up the second username and phone approval, and approve the login each week.
- Choose the amount and the first strategy, and promote each stage. The first portfolio trades single US stocks (LEAD1). Stonks advises a separate account and a yearly cost under 1% of the amount.
- Ask the data vendor in writing who may see live prices, and whether an index line may be public.
- Open an exchange account if crypto is wanted, and ask Bitvavo about its terms.
- Get legal and tax advice before anything is published, and record that the check was done.
- Decide on a licence before anyone outside the family tries Stonks. The LICENSE stays all rights reserved until then (LEAD3).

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
| Proof that a record was not edited | A public hash chain that anyone can check, a private layer behind it, and an outside timestamp | Database triggers alone, which the PC's owner can drop. A paid notary, which adds cost and little more |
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
- **Public results.** A leaflet of the EU regulator (published in a January 2026 folder, the file itself is marked 2025) says that promoting a strategy in public can count as an investment recommendation, and that a line saying "not advice" does not protect you.
- **Crypto.** The change-over period for crypto firms ended on 2026-07-01. Only firms in the EU register are on our list.
- **Fractions.** A derivative on part of a share is not a fractional share and must not be called one.
- **Data.** The vendor's terms for a personal plan bar sharing access and showing the data to others. They do not mention family.

## 11. What was checked and what was not

**Checked:** code on main at c602c881b, by reading. The parts a later change touched were read again at 40c02eaa7. Competitor prices, features and terms on their own pages, with a few re-read while this document was written.

**Not confirmed**

- Whether the same-day gap filling fails in a real session. It follows from the vendor's page and needs a live check.
- Which European funds eToro offers in fractions as the real fund, and whether Interactive Brokers converts currency by itself for an API order.
- Whether Bitvavo or any exchange other than Kraken reports a key's permissions by API.
- Whether a day trading count applies to an account at Interactive Brokers Ireland. Its help page says no, read as an excerpt only.
- Whether the vendor's address for closed minute bars costs calls and how far back it goes.
- Bitvavo's fees and developer agreement refused a second read on the same day.
- Saxo's fees, custody cost and fractions.
- Whether the data plan includes US ticks or futures.
- What share of delisted US companies can be matched to the SEC's numbers.
- Every speed and effort number in this plan.
- Interactive Brokers refused some direct reads, so a few of its prices come from search excerpts.

## 12. Main risks

1. **Too much at once.** 225 rows are more than a year of work. Stages 0, 1 and 2a bring the most for the least, so the rest can wait without harm.
2. **A first year that loses money.** It may happen. The record must show it, or the whole idea of an honest record is worth nothing.
3. **One year proves little.** At a yearly Sharpe ratio of 1 it takes about 2.7 years to be 95% sure that a result is above zero. So 252 sessions are a year of record, not a year of proof, and the page says Not proof yet (REQ-LEAD-GAP-4).
4. **Upkeep per route.** Each exchange changes its API. Add one only when the last one has run clean.
5. **The vendor's answer.** Until the vendor agrees in writing, only the holder of the data key sees its live prices, and everyone else needs their own broker's prices.
6. **Memory.** The PC has 31 GB. Ranking runs and data loads wait in the queue and never push out a trading run.
