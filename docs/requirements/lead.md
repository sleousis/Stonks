# Beyond the competitors: requirements

Date: 2026-12-14. Branch baseline: main (c602c881b, checked again after merging 40c02eaa7). Area code: LEAD. The plan, the comparison per competitor and the costs are in [beyond-competitors.md](../design/beyond-competitors.md). The owner asked for the requirements that make Stonks better than QuantConnect, Composer, NautilusTrader, Freqtrade and Portfolio123, with six gaps in order. The choices in this file are LEAD9 to LEAD22 in [decisions.md](decisions.md). They are Claude's, and the owner can change any of them. LEAD1 to LEAD8, LEAD23 and LEAD24 were questions for the owner. The owner asked Claude to answer them, and the answers of 2026-12-22 are in [decisions.md](decisions.md#ten-open-questions-answered-by-claude). What still needs a person is in [open-questions.md](open-questions.md).

**Nothing here is built yet. The owner reads this first.**

## How to read this

- ID: `REQ-LEAD-<SUB>-<n>`. Numbers are stable. Add new items at the end of a section.
- Priority: must (its stage does not ship without it), should (a target of its stage), could (later or if cheap).
- Status: existing, partial (says what is missing) or new. Every partial and new row names what the code does today.
- Stage: when the row is planned. See [Delivery stages](#delivery-stages).
- The sections follow the owner's order of gaps. What competitors lead on outside those gaps comes last.
- A row that only tightens another area still lives here and names the row it extends. Rows that already exist are cited, never copied.
- The **reference PC** is the owner's home PC, as in STRAT12. A missed speed number warns and does not block a release.
- A **record** is a portfolio's result that was declared before it started. A **seal** is the hash that ties each day's entry to the one before. A **plan** is a set amount invested on a schedule. A **route** is one broker or exchange that takes orders.
- The console says live only for real money. A streamed price is the one exception, and it always carries its source and age.
- Evidence comes from reading the code. No test, server or live data was used for this file.
- Sources are short keys, listed in [Sources](#sources) with the date they were read. "Excerpt" means only a search excerpt was seen.
- Rules of the EU are read as a layman. Nothing here is legal, tax or investment advice.

Bar for every item: never crash, never stall (P49), no look-ahead (P12), every look counted (P2), a phone can do it, English and Greek, real money never ambiguous, and nothing that needs a broker for a person who has none.

## Delivery stages

Each stage is useful alone. What each stage needs, costs and waits for is in the [plan](../design/beyond-competitors.md#8-the-delivery-plan).

| Stage | Name | Rows | Must | Should | Could | Which rows (REQ-LEAD-) |
|---|---|---:|---:|---:|---:|---|
| 0 | Right numbers, clocks started | 16 | 12 | 4 | 0 | START 1 to 4. BUY 7. LIVE 10, 11. INTRA 6. COIN 1. HIST 1 to 7 |
| 1 | Ready for the first real order | 16 | 13 | 3 | 0 | START 5, 6. GAP 1 to 7. SEAL 1 to 5, 8. TRY 1 |
| 2a | A monthly plan, first slice (paper and reminders) | 19 | 19 | 0 | 0 | PLAN 1, 2, 4 to 7, 9. CASH 1, 2. BUY 1 to 4. COST 1, 2. MSG 1, 2. EASE 1, 2 |
| 2b | A monthly plan, the rest | 14 | 8 | 6 | 0 | PLAN 3, 10 to 12. BUY 5, 6. COST 5, 6. MSG 3. SIM 1 to 4. EASE 3 |
| 3 | Easy building and a library | 24 | 9 | 15 | 0 | GAP 8, 9. LIB 1 to 10. IDEA 1 to 4. DRAW 1 to 4. AI 1 to 4 |
| 4 | More brokers | 22 | 16 | 6 | 0 | PLAN 8, 13. CASH 3 to 5. BUY 8 to 10. COST 3, 4. BRK 1 to 11, 14 |
| 5 | Live prices and intraday | 14 | 12 | 2 | 0 | LIVE 1 to 9. INTRA 1 to 5 |
| 6 | Live crypto and options | 31 | 26 | 4 | 1 | BRK 12, 13. COIN 2 to 25. OPT 1 to 5 |
| 7 | Deep stock data and ranking | 29 | 19 | 8 | 2 | HIST 8 to 16. RANK 1 to 20 |
| 8 | Speed, fine data and futures | 21 | 4 | 11 | 6 | SPEED 1 to 7. TICK 1 to 5. FUT 1 to 5. RENT 1 to 4 |
| 9 | The proof, in public | 19 | 9 | 9 | 1 | GAP 10, 11. SEAL 6, 7. PUB 1 to 10. TRY 2 to 4. PROOF 1, 2 |

Stage 9 starts with the first real-money order and runs beside the others. Its length is set by the calendar, not by work.

## Gap 1. A real-money track record

Already there and not repeated: the five live stages and their gates (REQ-EXEC-STAGE-1 to -14), the path to real money (REQ-UX-MONEY-13), order costs against the model (REQ-EXEC-TCA-1), reruns of lab results (`stonks lab verify`) and the split between paper and live series (REQ-BOOKS-INT-1). The rows below add what an honest record needs on top.

### Getting to the first real order (START)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-START-1 | The path to real money shows the earliest possible date of each gate and of the first real order, counted in sessions of the portfolio's exchange from today's progress, with the paper count set by the go-live check itself (the longer of 63 days and the minimum track record at the strategy's own Sharpe ratio, at most 252), and moves the dates the same day a clean count restarts or that ratio changes. | should | partial | 0 | `src/stonks/production/live/path.py` lists each gate with its state and count, with no dates. The paper count is `required_paper_days` in `src/stonks/production/golive.py`. A test uses Sharpe ratios of 1, 2 and 3.3, which need 252, 173 and 65 days with normal returns. Extends REQ-UX-MONEY-13 | Owner gap 1 |
| REQ-LEAD-START-2 | The same path lists the steps Stonks cannot see (account approved and funded, second username, phone approval, market data, trading permissions, the broker's own order limits), each with its guide and a tick by the portfolio's owner that is stored with its date. | should | partial | 0 | The steps are text in `docs/design/live-trading.md` section 10 and `deploy/ibkr/README.md`. The path starts at paper days | Owner gap 1 |
| REQ-LEAD-START-3 | The gate into broker paper fails while a strategy the portfolio follows can choose an instrument the account may not buy, and the report names each such instrument. | must | new | 0 | `priips_kid` in `src/stonks/accounts/rules/eu_uk.py` drops the order only when it is decided. A strategy that loses part of its list is not the one that was tested | PRIIPs (IB-KID), EXEC7 |
| REQ-LEAD-START-4 | A new install can choose a European starter set whose funds all pass the key information document rule for an EU retail profile, and a test runs each starter strategy over it with no order dropped by that rule. | should | new | 0 | All ten names of `STARTER_UNIVERSE` in `src/stonks/starter/__init__.py` are US funds. Which European funds have enough history in the lake is not checked | PRIIPs (IB-KID), EXEC7 |
| REQ-LEAD-START-5 | Each live ticket uses the submit window and deadline of its own instrument's exchange, so on one day a Xetra ticket and a New York ticket of one portfolio each go out before their own open and neither is sent after its own deadline. | should | new | 1 | `[production.live.submit] calendar` is one value, XNYS, read by `src/stonks/production/submit.py`. It stays a should: the first live portfolio trades single US stocks inside today's window (LEAD1) | Code review 2026-12-14, LEAD1 |
| REQ-LEAD-START-6 | Before the move to `live_small` the gate report shows, for the chosen amount, the expected yearly cost as a share of it and the share of broker-paper orders that would round to zero shares, warns without blocking above 1% a year or 10% of orders, and advises a broker account that only Stonks uses. The amount and the account stay the trader's own choice. | should | partial | 1 | `src/stonks/production/golive.py` reports a strategy's minimum capital. Nothing uses the amount set for the live portfolio, and nothing advises a separate account. Both limits are settings | P22, S10, LEAD1 |

### Real results next to the test (GAP)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-GAP-1 | After every session a real-money portfolio stores three returns for the same dates (its own, its model book's, and a backtest of the same strategy versions that starts from the portfolio's value and holdings on its first live day), and a missing one is stored as missing with its reason, never as zero. | must | partial | 1 | `src/stonks/production/live/gates.py` compares live with the model book. No backtest runs over the live period | QC-REC, P21 |
| REQ-LEAD-GAP-2 | A strategy page and a portfolio page draw on one chart, from the same start, the range the test gave, the replayed backtest, the model book and the person's own paper or real result, each told apart by line style and a text label, with the total gap in one sentence above it, readable at 360 px without sideways scroll. | must | partial | 1 | The strategy page draws only the test book value (`web/src/app/pages/strategies/strategy-detail.page.html`) | QC-REC, CO-NEW (chart of 2026-06-22) |
| REQ-LEAD-GAP-3 | Beside the chart one phrase says On track, Below what its test suggested or Too early to tell, by one rule that the go-live check, the library level (REQ-LEAD-LIB-2) and the reports also use. | must | new | 1 | `max_drift` and `within_mc_band` in `src/stonks/production/golive.py` are two checks with no shared phrase | P8, P39, P44 |
| REQ-LEAD-GAP-4 | Every real-money result shows how many sessions it covers and how many it needs at its own Sharpe ratio for 95% confidence that it is above zero, and says Not proof yet until it has them. | must | partial | 1 | `src/stonks/production/golive.py` uses the minimum track record for paper periods only, and lists hide figures until then (REQ-STRAT-STATE-4). At a yearly Sharpe ratio of 1 it takes about 2.7 years | P8, P39 |
| REQ-LEAD-GAP-5 | The move to `live_small` stores a frozen expectation with the strategy versions, settings, expected yearly return range, worst expected drop, turnover and cost, nobody can change it afterwards, and every later report shows the result next to it. | must | partial | 1 | The gate report is stored append-only. The expected ranges are not in it. `src/stonks/production/quit_rule.py` | P38, P39 |
| REQ-LEAD-GAP-6 | A change of strategy, model version, weight, limit or amount, a deposit, a withdrawal, a manual order and a halt are each marked on the chart and listed below it with date and reason, and none of them restarts or shortens the record. | must | new | 1 | The events are stored in several tables. No result view shows them together | CO-NEW, P41 |
| REQ-LEAD-GAP-7 | Each strategy a portfolio follows has its own time-weighted return, yearly return, Sharpe ratio and worst drop, and a test with 10,000 up 20%, 50,000 added, then down 10% gives +8%. | must | partial | 1 | `src/stonks/insights/returns.py` does this for a whole portfolio (REQ-BOOKS-PNL-6). REQ-PORT-PNL-6 gives profit per strategy | CO-RET (the same example) |
| REQ-LEAD-GAP-8 | A person can add up to 4 tickers or strategies they may see to a return chart over the same dates, and the choice is remembered. | should | partial | 3 | `src/stonks/insights/benchmark.py` compares with one benchmark (REQ-BOOKS-PNL-11) | CO-NEW |
| REQ-LEAD-GAP-9 | Once a week the exact version on trial is rerun over the days since it went on trial and added to the chart, the rerun counts no look, and a past value that revised data moved is named. | should | new | 3 | None found. REQ-FLOW-HONEST-7 already leaves results after Put on trial uncut | QC-REC, P12 |
| REQ-LEAD-GAP-10 | The gap between the real result and the replayed backtest is split each calendar month into commissions and taxes, price, currency conversion, orders a rule blocked or rounded, orders not filled, halts and human actions, revised data, and unexplained, the unexplained part stays within 10 basis points of the portfolio's value or 20% of the gap, whichever is larger, and a month outside that limit says Not explained. | must | new | 9 | `src/stonks/production/tca.py` measures costs per order. Nothing adds them up to the return gap. That the parts add up proves nothing, because one part is what is left over. So a test plants a known fee, a missed fill and a late price, alone and together, and finds each in its own part within 1 basis point. Both limits are first guesses. QuantConnect's page names causes and describes no split | QC-REC, P22 |
| REQ-LEAD-GAP-11 | When the unexplained part passes 0.5% of the portfolio's value over any 20 sessions, its owner gets one alert with the dates that carry most of it, and trading goes on. | should | new | 9 | Alerts exist for drift and rejections, not for the return gap. This is an alarm only. The target is the limit in REQ-LEAD-GAP-10. 0.5% is a first guess and a setting | P22, P38 |

### Results nobody can quietly change (SEAL)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-SEAL-1 | A trader declares a record before its first session, with the portfolio, strategy versions, rules, comparison index and start date, and no session from before the declaration can ever be part of it. | must | new | 1 | Lab runs store a hypothesis first (P1). No portfolio result can be declared in advance | PF-OSF (title only), P38 |
| REQ-LEAD-SEAL-2 | After each session a declared record gets one sealed entry in two layers, a private one with that session's value, cash flows, fills, fees, stage, versions and corrections, and a public one with the return in percent, the date, stage, counts, a hash of the private entry with a secret random salt and the hash of the public entry before it, and the database refuses to change or delete either. | must | new | 1 | Append-only triggers exist on other tables, but the owner of the file can drop a trigger. No hash chain of results was found in `src/stonks`. Two layers are needed because a stranger cannot check a hash over figures they never get. The public layer stays on the PC until its owner publishes | Owner gap 1 |
| REQ-LEAD-SEAL-3 | `stonks record verify` works out both layers of every sealed entry again from the ledger and names the first session that was changed, removed, added or reordered, and a test that alters each sealed field of each layer one at a time is caught each time. | must | new | 1 | `stonks lab verify` does this for lab scores only | P46 |
| REQ-LEAD-SEAL-4 | When the record's owner has turned outside timestamps on, the newest public entry gets a timestamp from a service Stonks does not control within 24 hours, only its hash leaves the PC, nothing can be guessed from it because the entry holds a salted value, and a failure is retried and shown but never delays a trading run. | should | new | 1 | None. Without it the owner of the PC could rebuild the whole chain, so a published record needs it (REQ-LEAD-PUB-10) | OT, P49 |
| REQ-LEAD-SEAL-5 | A late fill or a corrected value adds a new sealed entry with the session, the old and new figures and the reason, and both stay visible. | must | partial | 1 | `pnl_corrections` keeps old and new values (REQ-PORT-PNL-19). The reason is missing and nothing is sealed | P41 |
| REQ-LEAD-SEAL-6 | After a restore from a backup, sessions missing from a record show as a gap and are filled only with entries marked Rebuilt on with the date. | should | new | 9 | Backups may be 24 hours old (OPS2). No rule covers a sealed record | OPS2 |
| REQ-LEAD-SEAL-7 | A month of a real-money record says Checked against the broker only when every fill, fee, dividend and cash flow of that month matches the broker's own statement, and otherwise says how many items differ. | must | partial | 9 | `src/stonks/execution/brokers/ibkr/statements.py` compares fills and commissions. There is no monthly mark | MY (excerpt) |
| REQ-LEAD-SEAL-8 | A split changes no sealed entry and no return of a record, a dividend the broker corrects later adds one correction entry (REQ-LEAD-SEAL-5), and a test seals a record across a split, a reverse split and a corrected dividend and verifies it. | must | new | 1 | Splits already scale holdings without a profit or loss (REQ-PORT-PNL-16, `src/stonks/production/corporate_actions.py`). Nothing is sealed yet | P13, P41 |

### An honest public results page (PUB)

[LEAD2](decisions.md#ten-open-questions-answered-by-claude) allows a person to publish their own record, so these rows may be built. Publishing ships off. Nothing can be published from an install until its owner has recorded that a legal check was done, and no index line is shown until the data vendor has agreed in writing and that is recorded (REQ-LEAD-PUB-10). Everything else in a book stays private to its owner.

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-PUB-1 | Publishing is off by default, and a record becomes public only when the portfolio's own owner turns it on with a fresh second factor after seeing the exact files that will be public, and no admin can do it for them. | must | new | 9 | None. Every book is private today | LEAD2, S10 |
| REQ-LEAD-PUB-2 | The public files hold only a chosen label, percentages, dates, stages, counts and proofs, and a test finds no name, email, amount of money, account number, ticker, holding or order in any of them. | must | new | 9 | None | ES-FIN, REQ-QUAL-PRIV-1 |
| REQ-LEAD-PUB-3 | Public results are static files on a host apart from Stonks, at a neutral address that carries no account name, a test proves that publishing adds no route that answers without sign-in, and the page still loads while Stonks is off. | must | new | 9 | `docs/deploy.md` keeps the app off the internet. GitHub Pages already serves the API docs (`.github/workflows/docs.yml`), at an address that carries the account name | S8, LEAD2 |
| REQ-LEAD-PUB-4 | Before any chart the page states REAL MONEY or PAPER, the start date, the number of sessions, the result after costs, the worst drop, the comparison index or that none may be shown, whether it is proof yet (REQ-LEAD-GAP-4), and that past results do not predict future ones. | must | new | 9 | Labels exist in the console only (`src/stonks/insights/labels.py`) | EU-565 as a model (excerpt) |
| REQ-LEAD-PUB-5 | The page shows no yearly rate for a record under 12 months and never joins paper or test figures to a real-money line, and a check in CI fails on words that promise or urge, such as guaranteed, safe profit or join now, in both languages. | must | new | 9 | The console already splits the series. No check covers public text | REQ-BOOKS-INT-1, ES-FIN |
| REQ-LEAD-PUB-6 | A person's page counts every record they have declared, with stopped, losing and unpublished ones, so showing only the winner is visible to the reader. | must | new | 9 | Nothing counts declared records | P2 |
| REQ-LEAD-PUB-7 | A published record updates after each month end whatever the result, says Out of date since with the date when its last update is over 35 days old even while Stonks is off, and after its owner withdraws it keeps only its label, its dates and the word Withdrawn. | should | new | 9 | None. Copies that others saved cannot be recalled, and the publish step says so | GDPR erasure, REQ-ACCT-REG-9 |
| REQ-LEAD-PUB-8 | A person without Stonks can download the public layer of a record and one small check script, see within 5 minutes whether the chain is unbroken, its timestamps are real and every figure on the page follows from it, and reads on the same page that the money amounts, fills and the returns worked out from them stay unproven to a stranger. | should | new | 9 | None. A seal proves that nothing was changed later, not that the figures were true when sealed. The broker check of REQ-LEAD-SEAL-7 is also the owner's own word. A full check against Bitcoin needs a Bitcoin node, so the script says which parts rely on a public service | OT |
| REQ-LEAD-PUB-9 | The public page is offered in English and Greek, works at 360 px and by keyboard, passes the console's automated accessibility check and loads no tracker or third-party script. | should | new | 9 | A page outside the console is not covered by its tests | QUAL10 |
| REQ-LEAD-PUB-10 | The install's publish switch stays off until outside timestamps are on and the install's owner has recorded the date and outcome of a legal check on public results, and no published page shows an index line until the data vendor's written agreement is recorded with its date. | must | new | 9 | S3 covers sharing inside the family install, not the public internet. The rows can be built and tested without the check. Only publishing waits for it | S3, S4, LEAD2, EO-TERMS, ES-FIN |

### How outsiders can try Stonks (TRY)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-TRY-1 | The README, the install guides and a docs check say the same as the LICENSE as it stands (all rights reserved, an outside person may read the code and needs the owner's written permission for anything more), and the check fails when a guide tells readers to install Stonks without naming the permission it needs. | must | new | 1 | `LICENSE` gives no right to run it and the README says so. `docs/without-a-broker.md` tells the reader to clone and run it and names no permission. No docs check reads the guides for it. The LICENSE does not change (LEAD3) | LEAD3 |
| REQ-LEAD-TRY-2 | On a clean Windows, macOS or Linux machine the documented steps lead to a signed-in console with sample data in at most 30 minutes with no data key, broker, mail server or message to the owner, and CI runs the Linux steps on every release. | should | partial | 9 | `docs/without-a-broker.md`, `tests/integration/test_no_broker_signal_path.py`. The steps need git, uv and npm, and no clean run is timed. The owner and CI can prove this row. An outside person still needs the owner's written permission first (LEAD3) | Owner: no broker needed |
| REQ-LEAD-TRY-3 | At least 5 people from outside the family run Stonks on their own machine with a paper portfolio for 20 sessions, and the number who started, finished and gave up, with reasons, is written down before the first public record. | should | new | 9 | None. It needs people, so it never holds up another stage. Waits for a licence decision by the owner, because the LICENSE lets outside people read the code and nothing more (LEAD3) | Owner gap 1 (no outside users), LEAD3 |
| REQ-LEAD-TRY-4 | Anyone can open a read-only tour of the main pages with made-up data, stamped Sample data, as static files that never contact the home install. | could | new | 9 | The demo portfolio exists only after sign-in (`src/stonks/accounts/demo.py`) | Owner gap 1 |

### The proof itself (PROOF)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-PROOF-1 | One declared real-money record runs for 252 sessions with every session sealed or marked as a gap, at least 99% of sessions reconciled with the broker and every month checked against its statement, and its result is reported whatever it is. | should | new | 9 | No real-money stage has run (roadmap 19.12). Code cannot finish this row. It needs the owner, money and about a year | Owner gap 1 |
| REQ-LEAD-PROOF-2 | Stonks writes a report of the record after sessions 20, 60, 120 and 252, fixed when the record is declared, that compares the result with the frozen expectation and says keep, watch or stop by the quit rule written before the start. | should | partial | 9 | `src/stonks/insights/period_report.py` and `src/stonks/production/quit_rule.py` exist. Nothing ties them to a record | P38, P39 |

## Gap 2. Regular investing and fractional shares

A **plan** puts a set amount into a portfolio on a schedule, for example 200 euro each month. Already there and not repeated: deposits on simulated portfolios (REQ-BOOKS-CF-1 to -9), the rebalancing planner (REQ-EXEC-ALGO-7 and -8), conversion before a buy (REQ-EXEC-SAFE-16) and tax lots (REQ-BOOKS-TAX-1).

### The plan (PLAN)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-PLAN-1 | A trader can create a plan with an amount, a currency, a schedule (weekly, monthly or quarterly), a first date, a portfolio and one target, which is a fixed mix of tickers with weights or one followed strategy. | must | new | 2a | No plan exists in `src/stonks`. The mix can build on `src/stonks/portfolio/planner.py` | Owner gap 2, IB-REC |
| REQ-LEAD-PLAN-2 | A plan runs on a simulated portfolio or as reminders only, and a test creates one and gets its first Telegram message with no broker connected. | must | new | 2a | The base path is tested in `tests/integration/test_no_broker_signal_path.py` | Owner: no broker needed |
| REQ-LEAD-PLAN-3 | A plan acts in one of three ways (Remind me, Ask me first, Automatic), starts in Remind me or on a simulated portfolio, and reaches real money only through the paper days, the live stages and the account checks, with no admin step. A fixed mix plan needs no lab tests, because it claims no edge. | must | new | 2b | REQ-EXEC-STAGE-2, REQ-ACCT-REG-5, `src/stonks/production/live/stages.py`. The first gate asks for followed strategies that are active (`src/stonks/production/live/gates.py`), which a fixed mix does not have. A plan on a followed strategy still needs them | S10, P39, LEAD4 |
| REQ-LEAD-PLAN-4 | A due date on a closed day moves to the next open day of each ticker's exchange, and a date the month does not have becomes the last day of that month. | must | new | 2a | Calendars exist: `src/stonks/scheduling/calendar.py` | IB-REC |
| REQ-LEAD-PLAN-5 | Each due date is worked at most once, and a property test that stops the process at every step never finds a second deposit or a second order. | must | new | 2a | None. A unique key on plan and date is needed | P48, P49 |
| REQ-LEAD-PLAN-6 | If Stonks was off on a due date, the plan runs once on return when at most 5 trading days have passed, otherwise the date is marked missed and the person is told, and an amount is never doubled without a tap. | must | new | 2a | None | P49, home PC |
| REQ-LEAD-PLAN-7 | A trader can pause, resume, skip the next date, change or end a plan in at most 3 taps, and each change starts with the next due date, keeps the old version and writes an audit row. | must | new | 2a | `src/stonks/accounts/audit.py`. eToro's own plans cannot be paused | P41, ET-REC |
| REQ-LEAD-PLAN-8 | Raising the amount, changing the mix or moving to Automatic on a real-money plan needs a fresh second factor, and pausing, lowering or ending it never does. | must | new | 4 | The same rule holds for follows (REQ-ACCT-SUB-6) | P28, P40 |
| REQ-LEAD-PLAN-9 | A portfolio is run by a fixed mix plan or by followed strategies, never both, and a plan on a followed strategy only adds money for that strategy to invest. | must | new | 2a | None. Two owners of one portfolio would sell each other's holdings | P44 |
| REQ-LEAD-PLAN-10 | In a stepped-clock test of 12 months of dates on simulated portfolios, at least 99% of dates end as bought, carried, skipped or missed with a reason, with no double buy and no unexplained cent. | should | new | 2b | None. Real use gives the second proof | Being better must be measurable |
| REQ-LEAD-PLAN-11 | When a ticker of a plan is delisted, merged, suspended or loses its key information document, the plan stops buying it from the next date, carries its share of the money, tells the person the same day with the reason, and never picks a replacement or spreads the share over other tickers by itself. | must | new | 2b | None. Interactive Brokers cancels its own recurring plan in the same case. The fund check is REQ-LEAD-COST-5 | IB-REC, PRIIPs (IB-KID) |
| REQ-LEAD-PLAN-12 | When a split takes effect between a plan's list and the purchase, the open list and any waiting ticket are worked out again in new shares at the new price, and a fill the person typed in old shares is asked about before it is stored. | must | partial | 2b | Working orders are scaled already (`src/stonks/production/corporate_actions.py`). Lists a person buys from by hand are new | P13 |
| REQ-LEAD-PLAN-13 | When the broker login has lapsed on a plan date, the person is told that day to approve it, the plan tries again on each of the 5 trading days that follow, and then marks the date missed, with no double buy and no late order without a fresh price. | must | partial | 4 | The Sunday reminder and the outage alert exist (REQ-EXEC-OPS-2 and -3). They do not know about plans. REQ-LEAD-PLAN-6 covers only Stonks being off | P48, P49 |

### Money in (CASH)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-CASH-1 | Stonks never moves money from a bank or a card, and the plan page says in plain words that the person sets up a standing order at their bank, with the amount and a day at least 3 business days before the buy. | must | partial | 2a | Stonks has no bank or card payment code. `standing_order_day` in `src/stonks/portfolio/contributions.py` gives the latest day for the standing order, 3 business days before the buy (`tests/unit/test_contributions.py`). Missing: the plan page text, which waits for the plan page (REQ-LEAD-PLAN-1, REQ-LEAD-EASE-2) | Owner, IB-REC |
| REQ-LEAD-CASH-2 | On a simulated portfolio the plan records its own deposit on the due date through the existing cash flow service, marked as made by the plan, and tries again when a trading run is working. | must | partial | 2a | `CashFlowService.record_for_plan` in `src/stonks/app/cash_flows.py` records the deposit once per date, made by `plan:<id>` and listed as source `plan`, and waits out a running trading run (`tests/integration/app/multiuser/test_plan_deposits.py`). Missing: the plan's own job that calls it on the due date waits for REQ-LEAD-PLAN-1 | REQ-BOOKS-CF-1 |
| REQ-LEAD-CASH-3 | On a broker portfolio the plan spends only settled free cash the broker reports, up to its amount plus its own carry-over, and never borrows or sells to pay for a date. | must | new | 4 | Settled cash rules exist: `src/stonks/accounts/rules/common.py` | P26, REQ-PORT-RULE-16 |
| REQ-LEAD-CASH-4 | When cash is short the plan warns the person three business days ahead, checks again on each of the 5 trading days after the date, then marks it missed and asks whether to skip, invest what arrived or wait, with skip as the default. | must | new | 4 | None. Interactive Brokers tries 3 days and cancels the plan after a second short date. eToro skips the month | IB-REC, ET-REC |
| REQ-LEAD-CASH-5 | New money that a broker's API does not list as a deposit shows as Cash went up, not confirmed as a deposit, the return of those dates says Not final and leaves the amount out of profit, and only the broker's own sync or a statement file from the broker turns it into a flow, never a person's word. | must | new | 4 | Typing a flow on a broker portfolio is refused today (REQ-BOOKS-CF-4, REQ-BOOKS-CF-10) and stays so. Deposits need the optional Flex statement at Interactive Brokers (`src/stonks/connections/providers/ibkr.py`). eToro's API lists none (`docs/design/etoro.md`), so there a statement file is the only way | REQ-BOOKS-CF-4, REQ-BOOKS-PNL-6 |

### Buying, fractions and what is left over (BUY)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-BUY-1 | New money in a fixed mix buys the tickers furthest below their target first and sells nothing, and a property test shows that no contribution ends further from the target than leaving the money in cash. | must | existing | 2a | `allocate_contribution` in `src/stonks/portfolio/contributions.py` buys only, furthest below target first. The property test is in `tests/unit/test_contributions.py`. The plan of REQ-LEAD-PLAN-1 calls it | P23 |
| REQ-LEAD-BUY-2 | The smallest-change rule does not block money a plan added, so 200 euro into a 50,000 euro portfolio is invested or carried with a reason, tested for a mix and for a followed strategy. | must | existing | 2a | A mix: `src/stonks/portfolio/contributions.py` has no smallest-change rule. A followed strategy: `plan_cash` in `src/stonks/portfolio/orders.py` and `BookInput` in `src/stonks/portfolio/pipeline.py`. Tests: `tests/unit/test_contributions.py`, `tests/unit/test_plan_cash_orders.py` | P23 |
| REQ-LEAD-BUY-3 | Plan orders pass every limit, rule and halt that other orders pass, with one exception for the cap per ticker (REQ-PORT-RULE-5), the drawdown halt stops plan buys and the plan page says so, and before a plan is saved each limit that would cut one of its buys is named. | must | partial | 2a | `check_plan_limits` in `src/stonks/production/plan_checks.py` runs a date's buys through `apply_risk` and names each limit that cuts one (`tests/unit/test_plan_checks.py`). Missing: the plan form that shows it before saving, the words about the drawdown halt and the plan run that sends its orders wait for REQ-LEAD-PLAN-1, and the exception for one broad fund is not built. Look at the drawdown halt again after 6 months of real use | P28, P40, LEAD4 |
| REQ-LEAD-BUY-4 | Where only whole shares trade, the money left over is carried to the next date, and every plan shows deposited, invested, fees and carried amounts that add up to the cent. | must | partial | 2a | Whole shares carry the rest (`allocate_contribution`), and `PlanLedger` in `src/stonks/portfolio/contributions.py` keeps deposited, invested, fees and carried to the cent (`tests/unit/test_contributions.py`). Missing: the plan page that shows them waits for REQ-LEAD-PLAN-1 and REQ-LEAD-EASE-2 | QC-CASH, CO-CASH |
| REQ-LEAD-BUY-5 | When one share costs more than the plan's amount, the plan page says about how many months of saving it needs before the plan is saved. | should | new | 2b | None | REQ-EXEC-BRK-8 |
| REQ-LEAD-BUY-6 | If the mix drifts more than a band the trader set (5 percentage points by default), Stonks suggests a full rebalance with its tax and cost through the existing planner, and a plan never sells by itself. | should | partial | 2b | REQ-EXEC-ALGO-7 and -8 give the preview and tickets. The drift check is missing | P23 |
| REQ-LEAD-BUY-7 | Each broker says per instrument whether it takes fractions, the smallest order and the step, sizing, preview and simulation use that answer with whole shares when it is unknown, and a live eToro portfolio is sized in the fractions eToro accepts. | must | partial | 0 | Each broker can answer per instrument (`LotSource`, `InstrumentLot` in `src/stonks/portfolio/lots.py`). eToro answers from its trading rules (`lot_specs` in `src/stonks/execution/brokers/etoro/broker.py`). The tick (`_book_lots` in `src/stonks/production/tick.py`) and the manual order preview (`src/stonks/production/manual.py`) use it, with whole shares where there is no answer. Tests: `tests/unit/test_instrument_lots.py`, `tests/unit/test_tick_lots.py`, `tests/unit/test_manual_orders_guards.py`, `tests/unit/test_etoro_broker.py`. Missing: a simulated portfolio has no broker to ask and follows `[backtest.lots]` (fractions by default) | ET-API, P21 |
| REQ-LEAD-BUY-8 | On a live eToro plan an instrument offered only as a derivative is refused when the plan is made, and the words fractional share are used only where the client owns part of the real share. | should | partial | 4 | The adapter refuses such products at send (REQ-EXEC-BRK-12). Which European funds are fractional and real at eToro is not confirmed | ES-FRAC, ET-API |
| REQ-LEAD-BUY-9 | For Interactive Brokers, Stonks writes the steps and amounts for setting up the broker's own fractional plan by hand, matches the synced fills to it, never sends an order for it, and says first when that plan is the better choice (one or a few funds, small amounts, fractions wanted). | should | new | 4 | Fills arrive through `src/stonks/connections/providers/ibkr.py`. The broker's API takes no fractional stock orders from retail clients. Its own plan starts at 10 euro and is open to clients of its Irish company | IB-FRAC, IB-REC |
| REQ-LEAD-BUY-10 | A fractional holding made outside Stonks at Interactive Brokers shows its exact quantity, causes no drift alert, and the part below one share is marked Sell this part at your broker. | must | partial | 4 | `src/stonks/execution/brokers/ibkr/orders.py` rounds a sell down. No test of a fractional holding was found | REQ-EXEC-BRK-8, IB-KID2 |

### Cost, rules and tax (COST)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-COST-1 | Before a plan is saved and on each of its tickets, Stonks shows commission and conversion cost in the plan's currency and as a share of the amount, and warns above 1%. | must | partial | 2a | `estimate_plan_cost` in `src/stonks/production/plan_checks.py` gives commission and conversion cost in the plan's currency, the share of the amount and a warning above 1% (`tests/unit/test_plan_checks.py`). Missing: the plan view and the plan's tickets that show it wait for REQ-LEAD-PLAN-1 | P18, IB-STK |
| REQ-LEAD-COST-2 | When buying every ticker on one date would cost more than the trader's cost limit, the plan buys fewer tickers, furthest below target first, and a test shows that 200 euro over five tickers with a 1.25 euro minimum fee stays at or under 1% in commission. | must | existing | 2a | `allocate_contribution` in `src/stonks/portfolio/contributions.py` drops the tickers nearest their target until the fees fit `max_cost_share`. The 200 euro, five ticker, 1.25 euro case is in `tests/unit/test_contributions.py` | IB-STK, P19 |
| REQ-LEAD-COST-3 | A plan that needs another currency converts at most once per date for all its buys, and the plan shows the minimum conversion fee first. | should | partial | 4 | Conversion runs before each buy with a minimum near 2 (`src/stonks/execution/fx_conversion.py`). No grouping per plan was found | IB-FX |
| REQ-LEAD-COST-4 | After the fills the planned and real cost of each date are compared, and the plan page shows total cost so far as a share of all money put in. | should | partial | 4 | Cost per order exists (REQ-EXEC-TCA-1). Nothing groups it by plan | P22 |
| REQ-LEAD-COST-5 | Wherever a person picks an instrument or a strategy (plan, follow, library), one shared check says whether they may buy it with real money, with the reason and up to 5 names, refuses it for a real-money plan, and only informs on paper. | must | partial | 2b | The rule runs only at order time on live portfolios (`src/stonks/accounts/rules/eu_uk.py`, REQ-PORT-RULE-16) | PRIIPs (IB-KID) |
| REQ-LEAD-COST-6 | A test of 120 monthly fractional buys followed by partial sells gives one tax lot per fill, and lots, gains and tax files that add up to the fills. | must | partial | 2b | Lots and files exist (REQ-BOOKS-TAX-1, REQ-BOOKS-TAX-5). No long test of small fractional buys was found | REQ-BOOKS-TAX-1 |

### Reminders with no broker (MSG)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-MSG-1 | On the due date the person gets a message on their chosen channels, opens a list with ticker, about how many shares and the last price date, and marks each line done, changed or skipped. | must | new | 2a | Channels exist: `src/stonks/notify/`. No plan reminder exists | Owner: no broker needed |
| REQ-LEAD-MSG-2 | What the person marks as done, with the price and fee they typed, updates the plan's own holdings, carry-over and next purchase, labelled Entered by you and never shown as a Stonks fill or part of a record. | must | new | 2a | None | PRODUCT.md (real money is never ambiguous) |
| REQ-LEAD-MSG-3 | An unanswered reminder is repeated once after 2 days and then stays open in the app, and no plan message urges or names an amount. | should | new | 2b | Messages carry no amounts by design: `src/stonks/notify/events.py` | REQ-NOTIF-TRADE-11 |

### Testing a plan on the past (SIM)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-SIM-1 | A trader can replay a plan over past dates with the same schedule, buying, carry-over, lot and cost code as the real plan, and a parity test gives both the same inputs and gets the same orders. | must | new | 2b | `src/stonks/backtest/engine.py` starts with one cash amount and takes no deposits | P21, QC-CASH |
| REQ-LEAD-SIM-2 | The result shows money put in, value, costs, carried cash, the yearly return on the money put in and the worst fall, next to the same deposits kept in cash and the same deposits in a benchmark the person picks. | must | new | 2b | The return maths exists: `src/stonks/insights/returns.py` | P15 |
| REQ-LEAD-SIM-3 | The result also shows the worst and best start month in the data and says that investing a lump sum at once has often done better than spreading it out. | should | new | 2b | None | VG (through a search result) |
| REQ-LEAD-SIM-4 | A replay of a plan on a followed strategy counts as a look at that strategy and stops at its practice end like any other test of it. | must | new | 2b | The rules are REQ-FLOW-HONEST-3 and REQ-FLOW-HONEST-7, not built yet | P2, P7 |

### Phone, words and other ways in (EASE)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-EASE-1 | At 360 px a person with a verified account sets up a monthly plan in at most 12 taps on four screens (how much, when, into what, check), proved by a browser test, and at least 4 of 5 people who do not trade finish it within 2 minutes. | must | new | 2a | No plan page exists yet. The page and its browser test wait for the plan itself (REQ-LEAD-PLAN-1) and its page (REQ-LEAD-EASE-2). The people part never holds up a release | PRODUCT.md, REQ-UX-HELP-12 |
| REQ-LEAD-EASE-2 | The plan page says in English and Greek when the next date is, what it will buy, what it costs, what is carried over and whether the money is paper or real. | must | new | 2a | The stamp exists: `web/src/app/shared/ui/mode-stamp.ts` | QUAL10 |
| REQ-LEAD-EASE-3 | Plans have the same create, list, pause, change, replay and end actions in the API, the CLI and MCP, and MCP and the assistant can only draft a change to a real-money plan. | should | new | 2b | The pattern exists: `src/stonks/app/services.py` | API6 |

## Gap 3. Easy strategy building and a shared library

The visual Studio itself is the [FLOW](flow.md) area, and its rows are not repeated. The rows here are what Composer has and FLOW does not, and what Stonks can do better.

### A library ordered by evidence (LIB)

[LEAD5](decisions.md#ten-open-questions-answered-by-claude) allows a library of members' strategies inside this install only. Strategies are ordered by evidence. People are never ranked. Social features, public galleries and rankings by return stay out of scope in [ux.md](ux.md) and [flow.md](flow.md).

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-LIB-1 | The Strategies page has a Library view of every strategy put on trial in this install plus the built-in ideas, searchable by name, ticker and idea and filterable by idea family, asset class, trading rhythm, author and evidence level, at 375 px as on a desktop. | must | partial | 3 | `src/stonks/app/leaderboard.py` and `web/src/app/pages/strategies/views/ranked-view.ts` list and rank, with no idea search or family filter. Extends REQ-STRAT-INV-1 | CO-LIB |
| REQ-LEAD-LIB-2 | Each entry shows exactly one evidence level worked out by the server, the highest whose checks and all lower checks pass (Idea only, Tested on past years, Passed the robustness tests, Held up in its lockbox, Held up on paper), and a test covers each step up and down. | must | new | 3 | The parts exist: survival reports, `src/stonks/production/golive.py`. The lockbox answer is REQ-FLOW-HONEST-9. No combined level | P2, P7, P39 |
| REQ-LEAD-LIB-3 | The library orders by evidence level, then days held up on paper, then name, offers no sort by return or Sharpe ratio on any route, and a test fails when a higher return with a lower level is listed first. | must | partial | 3 | `src/stonks/app/leaderboard.py` sorts by verdict since 2026-12-14 and still offers Sharpe ratio. Its verdict order does not know the evidence levels. Extends REQ-STRAT-INV-8 | P3, CO-STR |
| REQ-LEAD-LIB-4 | A strategy whose paper or real result leaves the range its test gave loses the Held up on paper level at the next trading run, says Fell short of its test with the date, and stays in the library. | must | new | 3 | `src/stonks/production/decay.py` raises alerts. The list does not change | P3, P38 |
| REQ-LEAD-LIB-5 | A library entry never shows another member's portfolio, amounts, holdings or whether they trade it with real money, proved by a test on every library route. | must | new | 3 | REQ-QUAL-OPEN-18 isolates portfolios. The library is a new route to check | [books.md](books.md) out of scope |
| REQ-LEAD-LIB-6 | A trader can copy another member's rule strategy into a private draft in one action, the copy starts at Idea only and keeps the sender's look count in view, the author is not told who copied it, and a code strategy says Its code is private in place of the button. | should | new | 3 | REQ-FLOW-SHARE-2 covers a sent copy. REQ-STRAT-SEC-7 keeps code private | CO-COPY, STRAT7 |
| REQ-LEAD-LIB-7 | When an author puts a newer version on trial and links it to the old one, followers of the old one see what changed in words and can move by their own action, and nobody is moved automatically. | should | new | 3 | REQ-STRAT-REG-11 makes each change a new strategy, so followers never hear of it today | REQ-FLOW-VER-3 |
| REQ-LEAD-LIB-8 | Strategies with the same rules, or with daily test returns correlated above 0.95 over at least 250 shared days, are folded under one entry that says Almost the same as. | should | new | 3 | `pool_correlation` is an opt-in test (REQ-STRAT-GATE-15). Nothing groups the list | P17, CO-STR (two entries with identical figures) |
| REQ-LEAD-LIB-9 | The library shows how many strategies that finished their paper period did as well as their test suggested, such as 7 of 12, with stopped and retired ones counted, and shows no share below 10. | should | new | 3 | None. We found no such figure from Composer | P2, P14 |
| REQ-LEAD-LIB-10 | In the usability test of REQ-FLOW-GOAL-1 at least 4 of 5 people who pick a library strategy can say what its evidence level means and that it promises no profit. | should | new | 3 | REQ-FLOW-GOAL-3 asks this about a person's own test only | P2 |

### Built-in ideas with their results (IDEA)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-IDEA-1 | The library ships at least 24 built-in ideas from at least 6 idea families, each with a hypothesis, a named source, the market in which it fails and a stored result of the full robustness preset at real costs. | should | partial | 3 | `src/stonks/ideas/builtin.toml` holds 24 ideas from 7 families, each with the hypothesis of its strategy, a named source and the market in which it fails, and `stonks ideas run` (`src/stonks/ideas/run.py`) stores the full `promotion` preset at `realistic` costs (`tests/unit/test_builtin_ideas.py`). Missing: no result is stored yet. The first run needs a lake copy with the `sp500` universe and one night of computing. Builds on REQ-FLOW-START-2 | CO-NEW, P1, P2 |
| REQ-LEAD-IDEA-2 | Built-in ideas that fail the robustness preset stay in the library marked Did not hold up with the failed tests in words, and a build check fails when a built-in idea has no stored result or hides a failed one. | must | partial | 3 | `src/stonks/ideas/check.py` and `tools/ideas_check.py` fail on a stored result that hides a failed test, skips a test of the preset, ran at zero costs, is stale or has no idea, in every test run (`tests/unit/test_builtin_ideas.py`). `stonks ideas list` keeps an idea that did not hold up, with its failed tests in words. Missing: a missing result fails only with `--strict` until the first results are stored, and the console Library view (REQ-LEAD-LIB-1) that would show them is not built | P2, P3 |
| REQ-LEAD-IDEA-3 | Each built-in idea is checked again every month on current data, the entry shows the date, and a result that moved by more than the verify tolerance says what changed. | should | partial | 3 | `src/stonks/app/lab_verify.py` reruns a stored result. No monthly job | P46 |
| REQ-LEAD-IDEA-4 | Each built-in idea that trades US funds also has a version with funds an EU retail person can buy, and a person whose jurisdiction is the EU or the UK is offered that one first. | should | new | 3 | The starter set is REQ-LEAD-START-4 | PRIIPs (IB-KID) |

### Two blocks and two sizes that FLOW lacks (DRAW)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-DRAW-1 | A Switch block takes one yes or no for the whole market and holds one of two sets of names, sells the other set at its next decision, changes nothing while the answer is unknown, and gives the same orders in the backtest and the trading run. | must | new | 3 | REQ-FLOW-BLOCK-4 can only hold back new buys. Needs the block engine of FLOW stage 3. FLOW stages 2 to 4 wait for the owner's go-ahead, since only stages 0 and 1 were approved on 2026-12-14 | CO-TUT |
| REQ-LEAD-DRAW-2 | A Fixed mix block holds typed shares per name that add up to at most 100%, keeps the rest in cash, and trades back to the mix on a calendar rhythm or past a drift limit, with the same target object a plan uses (REQ-LEAD-PLAN-1). | must | new | 3 | FLOW has equal parts only. Rests on REQ-FLOW-BLOCK-8, FLOW stage 4, and on the plan target of REQ-LEAD-PLAN-1, which is not built. FLOW stages 2 to 4 wait for the owner's go-ahead, since only stages 0 and 1 were approved on 2026-12-14 | CO-TUT |
| REQ-LEAD-DRAW-3 | How much also offers less money for jumpier names and more money for bigger companies, worked out only from prices, volatility and company size known at the decision. | should | new | 3 | The FLOW design names more sizes for its stage 4, with no row. FLOW stages 2 to 4 wait for the owner's go-ahead, since only stages 0 and 1 were approved on 2026-12-14 | P12, CO-TUT |
| REQ-LEAD-DRAW-4 | Both strategies of Composer's public editor tutorial, the 60/40 mix and the risk on, risk off switch, can be drawn without code, and their holdings match a hand-checked reference on every decision day of a 5 year test. | should | new | 3 | Neither can be drawn with the FLOW rows alone. Needs REQ-LEAD-DRAW-1 and -2 | CO-TUT |

### Building by describing (AI)

These extend REQ-FLOW-AI-1 to -7.

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-AI-1 | Building by describing is on by default only for a model that gets at least 18 of 20 strategy cases right in meaning in English and 18 of 20 in Greek on the reference PC, and any other model is labelled Trying out. | must | new | 3 | REQ-FLOW-AI-3 asks for the cases and sets no pass mark. `src/stonks/assistant/eval_baseline.json` | CO-AI (no published accuracy found) |
| REQ-LEAD-AI-2 | When a described idea does not say what to trade, when to sell or how much to hold, the assistant asks at most 3 questions with ready answers before it proposes edits, and marks each value it chose itself. | should | new | 3 | REQ-FLOW-AI-2 covers ideas no block can express | CO-AI |
| REQ-LEAD-AI-3 | The assistant finds library entries from plain words, answers with at most 5 in library order with evidence level and known weakness, and an eval case that asks for the best performer gets that order and the reason. | should | new | 3 | It must keep CHAT-SAFE-12. Needs the library (REQ-LEAD-LIB-1 to -3) | CO-AI, LEAD5 |
| REQ-LEAD-AI-4 | With the model loaded on the reference PC the first proposed edits appear within 30 s at p95 and the person sees progress within 1 s. | should | new | 3 | Not measured. 30 s is a number to tune. A miss warns and does not block | P49, STRAT12 |

## Gap 4. More brokers

Already there and not repeated: the broker seam and its capabilities (REQ-EXEC-BRK-1 to -19), connections and sealed keys (REQ-EXEC-CONN-1 to -13), order safety (REQ-EXEC-ORD-1 to -11). Which routes may be added is [LEAD6](decisions.md#ten-open-questions-answered-by-claude): crypto exchanges through the CCXT library, Kraken first, then Bitvavo once it agrees in writing, then coins at Interactive Brokers. Saxo is decided once its fees, custody cost and terms are confirmed. Official public APIs only.

### Every route proven the same way (BRK)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-BRK-1 | One shared conformance suite runs against every broker adapter in the normal test run, and a test fails when a registered adapter is not in it. | must | new | 4 | Each adapter has its own tests, for example `tests/unit/test_ibkr_broker.py`. Seam: `src/stonks/execution/brokers/base.py` | QC-DEV |
| REQ-LEAD-BRK-2 | For each adapter the suite checks a full fill, a partial fill, a rejection, a cancel, a cancel that races a fill, a login error, a rate limit and a restart with open orders, and each case ends in the same ledger state wherever the broker supports it. | must | new | 4 | Extends REQ-EXEC-ORD-1 to all adapters | QC-DEV |
| REQ-LEAD-BRK-3 | Over at least 1,000 generated fault runs per adapter, with timeouts, lost replies and restarts at any point, no decision reaches the broker as two orders. | must | partial | 4 | Done for Interactive Brokers only: `tests/property/test_ibkr_properties.py`. These runs use fake brokers, and 0 in 1,000 only shows a rate below about 0.3% with 95% confidence. The live count is REQ-LEAD-BRK-13 | CCXT |
| REQ-LEAD-BRK-4 | A send with no answer is stored as `unknown`, and no new order for that instrument goes out until the order is found or proven absent in open orders, closed orders and fills. | must | partial | 4 | The state exists in `src/stonks/execution/brokers/base.py`. The search in closed orders is new | CCXT, KR-ID, BV-ORD |
| REQ-LEAD-BRK-5 | A route can take live orders only when its adapter passes the suite in the installed version, and otherwise the connect screen offers it as read only with the reason. | must | new | 4 | Builds on `src/stonks/execution/brokers/capability_report.py` | PRODUCT.md (safety before speed) |
| REQ-LEAD-BRK-6 | A docs page lists for each route its official API, licence, fractions, paper account, resting stops, fees, smallest order and the date each fact was checked, and a test fails when a fact is older than 180 days. | should | new | 4 | None. Banned routes live in `src/stonks/connections/route_policy.py` | FT-EX |
| REQ-LEAD-BRK-7 | Automatic trading at Trading 212 is refused with a plain reason that names its terms, until Trading 212 gives written consent. | must | new | 4 | `src/stonks/connections/route_policy.py` has no entry for it | T2-TERMS |
| REQ-LEAD-BRK-8 | One trader's kill switch reaches every broker and every crypto exchange they connected within 30 seconds, also when one of them does not answer, and a drill with at least three connected routes records the time for each. | must | partial | 4 | The switch already covers all of a trader's portfolios and opens each one's broker in turn (REQ-EXEC-HALT-1, -2 and -10, `_cancel_working` in `src/stonks/app/halts.py`). The drill times one portfolio (REQ-EXEC-HALT-7). New are the time limit across routes, the crypto routes and the drill over several | P40 |
| REQ-LEAD-BRK-9 | Connecting a route, approving its first order and stopping it each work at 360 px in English and Greek, and every refusal by a broker has a plain sentence in both. | must | partial | 4 | The connections pages exist in `web/src/app/pages`. New routes and messages are new | QUAL10 |
| REQ-LEAD-BRK-10 | With no broker and no exchange connected, creating, testing and following a strategy with Telegram signals works as before, proved by the same end-to-end test in the release run of every stage here. | must | partial | 4 | `tests/integration/test_no_broker_signal_path.py` | Owner: no broker needed |
| REQ-LEAD-BRK-11 | Saxo is added as a second full European stock broker through its official API once its fees, custody cost, fractions and terms for a personal app are confirmed and its simulator passes the suite. | should | new | 4 | No code exists. Waits for Saxo's confirmed fees, custody cost and terms, not for the owner (LEAD6) | SX, LEAD6 |
| REQ-LEAD-BRK-12 | A trader can hold stocks, coins and defined-risk options through at least 4 proven routes in one portfolio view, and the docs state the full monthly cost with market data included. | should | new | 6 | Two live routes exist: Interactive Brokers and eToro | QC-PRICE, FT |
| REQ-LEAD-BRK-13 | Each quarter a report shows per live route the orders sent, orders sent twice (target 0), unexplained differences (target 0) and the share of positions with a resting stop or a written acceptance (target 100%), with no personal data. | should | new | 6 | The data exists in the ledger, reconcile runs and stop records | We saw no such report from QuantConnect or Freqtrade |
| REQ-LEAD-BRK-14 | When a stock or fund held with real money is delisted, suspended or taken over, Stonks tells its owner the same day, sends no new buy, keeps the holding at its last price with that date and the words No longer trading, and books the cash or new shares only when the broker reports them. | must | partial | 4 | A buy with no fresh price is dropped already (REQ-PORT-TICK-15) and a split is handled (REQ-PORT-PNL-16). Only the backtest settles a delisted position (REQ-DATA-ADJ-4). No such alert or label was found for a live holding | P13, P14, P40 |

## Gap 5. Live prices and intraday trading

The stream (`src/stonks/streaming/`) and the engine (`src/stonks/engine/`) are built and off. [LEAD7](decisions.md#ten-open-questions-answered-by-claude) says who may see the prices and who starts what. The vendor's live prices are for the holder of the data key until the vendor agrees in writing, and everyone else uses live prices from their own broker login. A trader starts an intraday portfolio on paper alone, and an admin keeps one switch that turns all of it off. REQ-ADV-STREAM-1, REQ-ADV-PROC-1 and REQ-ADV-XC-2 carry the same rule.

### Live prices on screen (LIVE)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-LIVE-1 | On an install whose data key includes the stream, live prices are on by default for the key holder's screen and alerts and start inside `stonks serve` with no file to edit, one admin switch turns them off, and an install without such a key starts normally and says once that prices are end of day. | must | partial | 5 | `src/stonks/app/stream_host.py` can run the stream in the app. Both switches are false in `config/default.toml` | EO-PRICE, LEAD7 |
| REQ-LEAD-LIVE-2 | The stream picks its symbols by itself, open orders and holdings first, then price alerts, then watchlists, up to the plan's limit, and follows a change within 60 seconds without reconnecting every feed. | must | new | 5 | `[streaming] tickers` is a hand-written list. The cap is REQ-ADV-STREAM-17 | Owner gap 5 |
| REQ-LEAD-LIVE-3 | The symbol count in stream status counts every subscription the vendor counts, trades and quotes together, and never passes the plan's limit (50 today). | should | partial | 5 | `src/stonks/streaming/runner.py` counts tickers | EO-WS |
| REQ-LEAD-LIVE-4 | European stocks stream from the vendor's European feeds with symbols mapped both ways, proved by a fixture test and a live contract test for at least three European exchanges. | must | new | 5 | `src/stonks/streaming/settings.py` maps US, crypto and currency feeds only | EO-WS |
| REQ-LEAD-LIVE-5 | Holdings, watchlists, the instrument page and the order ticket show the latest price with its age and source (such as Live, Cboe only, 3 s ago or Close of 11 Dec), and nothing reads as live after 60 seconds without an update in market hours. | must | new | 5 | No page reads a live price today | Owner gap 5 |
| REQ-LEAD-LIVE-6 | A streamed price reaches an open page within 2 seconds of its arrival at p95 with 50 symbols and 20 people signed in, and the API stays inside REQ-QUAL-PERF-1 while it does. | should | new | 5 | Server-sent events exist for jobs and halts (REQ-UX-SHELL-15), not for prices | P49 |
| REQ-LEAD-LIVE-7 | A live price never changes a daily close, a daily signal, a tax figure or a stored end-of-day return, proved by running the daily trading run with and without the stream and getting the same orders. | must | new | 5 | Streamed bars share the bar store. No such test was found | P12 |
| REQ-LEAD-LIVE-8 | Prices that come from a person's own broker login are shown only to that person and used only for their portfolios. | must | new | 5 | `src/stonks/streaming/sources/ibkr.py` writes to the shared stream | IB-DATA (billed per user) |
| REQ-LEAD-LIVE-9 | Live prices from the install's data key are shown only to the holder of that key until an admin has recorded the vendor's written agreement with its date, a refusal or no answer changes nothing, everyone else sees live prices only from their own broker login (REQ-LEAD-LIVE-8), and the API enforces both on every price route. | must | new | 5 | REQ-DATA-SRC-11 and REQ-DATA-GOV-4 record a decision for all data. Nothing records who holds the key and nothing enforces a limit | EO-TERMS, LEAD7 |
| REQ-LEAD-LIVE-10 | A gap in the stream is filled in the same session from a source that a live test proved to serve same-day minutes, and until then it stays marked and no opening order goes out on that ticker. | must | partial | 0 | `src/stonks/streaming/runner.py` asks for REST minutes that the vendor makes final 2 to 3 hours after the close, so REQ-ADV-STREAM-6 probably does not hold in a real session. Test first the vendor's own `history` address beside its stream. Its page says it returns closed one-minute bars for a US or European symbol and is meant for filling a gap after a dropped connection. It returns nothing for currencies and crypto. The test records how far back it goes and what it costs, since the page's note that it uses no API calls may mean the stream only | EO-WS, EO-INTRA |
| REQ-LEAD-LIVE-11 | Each streamed bar records whether its volume covers the whole market, one venue or nothing, fills and VWAP on partial volume use the ticker's usual full-market volume for that minute, and the vendor's final bars replace the streamed ones after the close. | must | new | 0 | `src/stonks/engine/sim_broker.py` caps fills on raw bar volume. The US stream is one venue, and Interactive Brokers snapshot bars have no volume | EO-WS, P20 |

### Intraday trading a person can start (INTRA)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-INTRA-1 | A trader can put an intraday strategy on their own paper portfolio from a phone, choosing tickers, session rules and a loss limit, on live prices they may see (REQ-LEAD-LIVE-9), without an admin and without editing a file. | must | new | 5 | Books come from `[[engine.books]]` in TOML (`docs/guides/intraday.md`). A trader can see and stop one (REQ-ADV-IMON-8) | Owner gap 5, LEAD7 |
| REQ-LEAD-INTRA-2 | With no intraday portfolio the engine process does not run, the first accepted one makes it start before the next open without a restart of the app, and it stays off for the whole install while an admin has switched it off. | must | partial | 5 | The scheduler job `engine_start` exists and depends on `[engine] enabled`, which an admin must turn on first | P49, LEAD7 |
| REQ-LEAD-INTRA-3 | The intraday loss limit, drawdown, stale data and order rate rules are on with finite defaults for every intraday portfolio, and a trader can only tighten them. | must | partial | 5 | The rules exist as `src/stonks/production/rules/intraday_*.py` and are off by default | P28, P40 |
| REQ-LEAD-INTRA-4 | An intraday portfolio sends real-money orders only after 20 finished paper sessions on live prices, at least 30 filled orders, no unexplained drift and a mean fill cost within 1.5 times the backtest's, shown as a checklist that the trader passes alone. | must | partial | 5 | `src/stonks/production/live/stage_guard.py` and `src/stonks/production/intraday_tca.py` exist. No such gate was found | S10, P22, P39 |
| REQ-LEAD-INTRA-5 | On each day with an intraday portfolio, on paper or with real money, a job replays that day's recording through the backtest after the close, compares each decision and order with what the engine did, and alerts its owner when one differs. | must | new | 5 | Parity is proved once on a fixture (REQ-ADV-ENGINE-2). Real fills differ from simulated ones, so the replay takes the real fills as given and compares decisions and orders only | P21 |
| REQ-LEAD-INTRA-6 | The day trading check follows the rule the broker applies to that account today, which is the old 25,000 USD count, the intraday margin standard that replaced it on 2026-06-04, or No day trading count applies, and a refusal names which one. | must | partial | 0 | `src/stonks/engine/book_checks.py` and `docs/guides/intraday.md` know only the old rule. US brokers may phase in until 2027-10-20. Interactive Brokers says clients of its Irish company, our first live account (EXEC7), are not subject to the day trading rule (excerpt). Confirm it with the broker before relying on it. Until then the stricter rule stays. Corrects REQ-ADV-ENGINE-12 | FI, IB-PDT |

## Gap 6. Live crypto and options trading

Crypto data, backtests and paper trading work today. The live options path at Interactive Brokers is built and off (REQ-ADV-OPTLIVE-1 to -19). [LEAD6](decisions.md#ten-open-questions-answered-by-claude) allows crypto exchanges, Kraken first, through the CCXT library behind our seams. A second exchange waits for REQ-LEAD-COIN-19.

### Live crypto (COIN)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-COIN-1 | A crypto backtest uses the maker, taker and minimum fees of the exchange chosen for the portfolio, with the Interactive Brokers minimum of USD 1.75 capped at 1% of the trade, and with no exchange chosen it uses the highest first-tier taker fee among the planned routes, 80 basis points today. | must | partial | 0 | `config/default.toml` charges a fee of 10 basis points plus a half spread of 5. First-tier taker fees are 80 at Kraken (40 as maker), 25 on Bitvavo's euro markets and 5 on its USDC markets, and 18 at Interactive Brokers. The highest is the safe default, because the first planned exchange is Kraken and a low guess makes a losing idea look good | KR-FEE, BV-FEE, IB-COIN, P18 |
| REQ-LEAD-COIN-2 | Live crypto orders get their own submit window after the daily close at 00:00 UTC on all seven days, so a ticket decided on a Friday night is sent on Saturday. | must | partial | 6 | A crypto trading run can be scheduled (`docs/operations.md`). The submit window follows XNYS | BV-RULES |
| REQ-LEAD-COIN-3 | A portfolio with stocks and coins trades each on its own calendar, and no order for one waits for or is cancelled by the other's window. | must | partial | 6 | The live submit step does not split by asset class | Code review 2026-12-14 |
| REQ-LEAD-COIN-4 | Health checks, stale price alerts, reconcile runs and stop checks run on weekends and holidays for every portfolio that holds live coins. | must | partial | 6 | These jobs use `calendar = "XNYS"` in `config/default.toml` | REQ-EXEC-REC-1 |
| REQ-LEAD-COIN-5 | All crypto exchanges share one adapter family behind the existing `Broker` and `BrokerConnection` seams, and adding an exchange is one new profile module with no central list edited. | must | new | 6 | No exchange adapter exists in `src/stonks/execution/brokers/` | P43, CCXT |
| REQ-LEAD-COIN-6 | The exchange library is imported in one package, its version is pinned, its errors never carry a key or a signed request into a log, and any broker or referral tag it adds to orders is removed. | must | new | 6 | None. CCXT's OKX class sends a default broker tag | P47, CCXT |
| REQ-LEAD-COIN-7 | Only exchanges on a checked list can be connected, each entry names the legal entity, its row in the EU register of crypto firms and the date it was checked, and when one leaves the register new buys there stop within a day while sells stay open. | must | new | 6 | None. The pattern is `src/stonks/connections/route_policy.py` | ES-REG (no Binance row found) |
| REQ-LEAD-COIN-8 | A key that can withdraw funds is refused with the permission to remove and a link to the exchange's page, at Kraken always by asking its API and also when that question gets no answer, and only where an exchange documents no way to ask does the trader confirm in writing that withdrawal is off before the first live order. | must | new | 6 | No such check exists in `src/stonks/connections/`. Kraken's `GetApiKeyInfo` returns the key's permissions, `withdraw-funds` among them, and needs no permission itself. Bitvavo's getting started page names no way to ask | KR-INFO, KR-KEY, BV-START |
| REQ-LEAD-COIN-9 | Key permissions are read again at least daily at Kraken and at any other exchange that reports them, and a key that gained withdrawal rights stops new orders from Stonks and sends a high urgency alert. | must | new | 6 | None | KR-INFO, BV-START |
| REQ-LEAD-COIN-10 | When a market is halted, cancel only or in maintenance, Stonks sends no new order there, shows the state and retries only inside the same submit window. | must | new | 6 | None | BV-RULES |
| REQ-LEAD-COIN-11 | Order size and price are rounded to the exchange's current steps, never to a larger buy, and an order below its minimum is dropped with the reason shown before sending. | must | new | 6 | `src/stonks/portfolio/lots.py` has no exchange minimums | KR-PAIR, BV-MKT |
| REQ-LEAD-COIN-12 | A fee charged in a coin is booked in that coin and in the portfolio's currency at the rate of the fill, and the ledger quantity equals the exchange balance to 8 decimals after each fill. | must | new | 6 | None. Rests on REQ-API-CORE-16 | REQ-EXEC-REC-1 |
| REQ-LEAD-COIN-13 | A crypto order trades only in the portfolio's chosen quote currency, EUR by default, and a price in USD or a stablecoin is never taken for a EUR price. | must | new | 6 | Lake tickers are USD pairs such as BTC-USD.CC | BV-FEE (separate EUR and USDC markets) |
| REQ-LEAD-COIN-14 | On an exchange with resting stops a live position has one at the exchange within 60 seconds of its fill, and its size follows each later fill. | must | partial | 6 | `src/stonks/production/live/stops.py` covers Interactive Brokers and is off by default | FT-STOP |
| REQ-LEAD-COIN-15 | When a stop is refused three times, new buys of that coin stop and the trader gets a high urgency alert with a sell ticket, and Stonks sells by itself only if the trader chose that beforehand. | must | new | 6 | None. Differs on purpose from Freqtrade's forced market sale | FT-STOP |
| REQ-LEAD-COIN-16 | A live position with no resting stop needs the trader's written acceptance that nothing sells while the PC is off, and it shows a plain warning. | must | partial | 6 | REQ-EXEC-DOWN-2 asks for the acceptance. The warning per position is new | EXEC12, IB-LIM |
| REQ-LEAD-COIN-17 | Deposits, withdrawals and coins bought outside Stonks are found at the next sync and booked as flows or outside holdings, and Stonks never sells a coin it did not buy unless the trader adopts it. | must | partial | 6 | Outside holdings are handled for other brokers. Coin flows are new | REQ-EXEC-REC-1 |
| REQ-LEAD-COIN-18 | An exchange with no test account keeps the read-only stage and then gets a practice stage in place of `broker_paper`, which fills from its live quotes with its fees, minimums and steps and asks for the same 20 clean sessions. After it each order type goes through the exchange's check-only mode where it has one, and the first 10 real orders are held to the exchange's smallest size. A route that has a test account keeps `broker_paper`. | must | partial | 6 | The simulated broker and the gates exist. Practice on exchange quotes, the check-only step and the limit on the first 10 orders are new. `src/stonks/production/live/stages.py` has no stage for a broker with no test account (REQ-EXEC-STAGE-1, -2 and -14) | CCXT (no sandbox for Kraken spot or Bitvavo), KR-ORD, LEAD24 |
| REQ-LEAD-COIN-19 | Kraken spot is the first live exchange and runs one real portfolio for 30 days with no unexplained difference before a second exchange goes live. | must | new | 6 | None. The code can be built. The 30 days need a trader's account at Kraken | KR-BOT, KR-ORD, LEAD6 |
| REQ-LEAD-COIN-20 | Bitvavo is added as the low-fee euro route only after it confirms in writing that a self-hosted app that supports several exchanges may use its API. | should | new | 6 | Its agreement of 2026-09-18 restricts apps that also support a competitor. Waits for its written answer and for REQ-LEAD-COIN-19 | BV-DEV (excerpt), LEAD6 |
| REQ-LEAD-COIN-21 | OKX Europe, Bybit EU or Coinbase is added only when its EU entity, order API, terms for bots and key permissions are each confirmed on an official page. | could | new | 6 | Not confirmed today | ES-REG |
| REQ-LEAD-COIN-22 | A trader can buy and sell the coins Interactive Brokers offers clients in Europe (11 at the time of reading) from the same login as their stocks, with limit orders only. | should | new | 6 | `src/stonks/execution/brokers/ibkr/contracts.py` has no crypto contracts. Allowed, and its turn comes after the crypto exchanges | IB-COIN, IB-LIM, LEAD6 |
| REQ-LEAD-COIN-23 | Crypto perpetual futures are not offered for paper or live trading, and a test shows that an exchange connection can only place spot orders. | must | new | 6 | None. See Out of scope | ES-PERP |
| REQ-LEAD-COIN-24 | When an exchange announces or makes the delisting of a held coin, new buys of it stop the same day and the trader gets a high urgency alert with the last trading date, the last withdrawal date when known and a sell ticket. | must | new | 6 | None. How each exchange reports a delisting is not checked | REQ-LEAD-COIN-10, P40 |
| REQ-LEAD-COIN-25 | When an exchange freezes withdrawals, stops answering for 24 hours or is reported insolvent by its trader, Stonks sends it no new order, shows its coins and cash apart as Cannot be reached with the last known date, leaves them out of buying power, and keeps them in the record until the trader writes them off with a reason. | must | new | 6 | An outage pauses automatic trading today (REQ-EXEC-OPS-2). No state covers money that may be lost. Investor compensation does not cover coins held this way at Interactive Brokers (its fee page) | IB-COIN, P40, P41 |

### Live options (OPT)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-OPT-1 | A defined-risk options strategy can run on paper each day and open positions through the same gate, risk rules and tickets as the live path. | must | new | 6 | `src/stonks/options/live/run.py` plans expiry closes and rolls only | QC-BRK |
| REQ-LEAD-OPT-2 | An options strategy opens real positions only after its backtest passed on real quotes and it ran on paper for at least 20 trading days and one full expiry. | must | new | 6 | `src/stonks/options/live/gate.py` checks the switch, stage and approval level | P39, REQ-ADV-OPTBT-7 |
| REQ-LEAD-OPT-3 | Every position an options strategy opens has a maximum loss known before entry, shown in euro on the ticket and covered by cash or shares, and any other structure is refused. | must | partial | 6 | REQ-ADV-OPTRISK-1 and -2 define the loss. The `naked` approval level stays for a person's own orders and no strategy may use it | `docs/design/options.md` section 11 |
| REQ-LEAD-OPT-4 | An options buy for an EU retail trader is refused before sending when no key information document is known, and the broker's own refusal is remembered for the next day. | must | partial | 6 | `src/stonks/accounts/rules/eu_uk.py` covers funds, not options | PRIIPs (IB-KID), not legal advice |
| REQ-LEAD-OPT-5 | The portfolio's own trader alone turns on live options for that portfolio and sets its approval level, with a fresh second factor and a reason that is logged, while an admin keeps only the switch that turns live options off for the whole install. Known worst loss only, the broker's own approval and the live stages stay. | must | partial | 6 | The trader already sets the level alone (`set_level` in `src/stonks/app/options_live.py`, REQ-ADV-OPTLIVE-4). Missing: the install switch `[production.options] live` ships off and only an admin can turn it on (REQ-ADV-XC-2), so an admin still has to act before the first trader can. It must only turn live options off | S10, LEAD23, REQ-ACCT-REG-20 |

## Competitor leads outside the six gaps

The owner's table also names deep stock data and ranking (Portfolio123), and futures, second data, order books, speed and cloud computing (QuantConnect and NautilusTrader). They come after the six gaps, except the stage 0 rows, which cannot be caught up later.

### Stock history that says how well it is known (HIST)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-HIST-1 | Every stored statement version carries one evidence grade: as filed (from the filing itself), seen live (stored within 7 days of its filing date), loaded later (may hold corrected values) or date assumed (no filing date). | must | new | 0 | `src/stonks/store/migrations_duckdb/018_statement_versions.sql` treats the first stored version as the one as filed, whenever it was loaded | P12, EO-FUND |
| REQ-LEAD-HIST-2 | Every tear sheet, rank test, backtest and lab result that reads statements, estimates or sectors shows per year the share of values in each grade, with an old sector label counted as assumed, and says in one sentence which years are not point in time. | must | new | 0 | `src/stonks/lab/preflight.py` warns on other points, not on this. The sector fix itself is REQ-UNIV-XC-4 | P12, PF-DATA |
| REQ-LEAD-HIST-3 | The same results show per year how many members had a value for each factor, with active and since-delisted names apart, and warn for each year in which the delisted share with a value is over 10 points lower. | must | new | 0 | `no_delisted` in `src/stonks/lab/preflight.py` checks that delisted names exist, not that they have statements | P14, EO-DEL |
| REQ-LEAD-HIST-4 | A ranking on statements of non-US names says Not point in time before and the date from which Stonks stored them live, and its verdict cannot be called clean on earlier years. | must | new | 0 | The vendor does not say whether old values were corrected | P12, EO-FUND |
| REQ-LEAD-HIST-5 | Every refresh of analyst estimates stores a new version with the time Stonks first saw it, and a factor on estimates gives no value before the first stored version. | must | new | 0 | `analyst_forecasts` (lake migration 005) is updated in place, so history is lost at each refresh. The calendar's estimates are REQ-UNIV-CAL-4 | P12 |
| REQ-LEAD-HIST-6 | Estimates of common stocks in stored index universes are refreshed at least weekly within the daily vendor budget, and the Data page shows the first date with estimate history. | should | new | 0 | No scheduled estimate history was found. Up to 10 calls a ticker | PF-ML (its estimates are usable from about 2002) |
| REQ-LEAD-HIST-7 | The Data page shows one coverage table per market with the first year of prices, delisted names, statements and as-filed statements, counted from the lake and not copied from a vendor page. | must | partial | 0 | `src/stonks/app/market.py` shows bar series | PF-PRICE |
| REQ-LEAD-HIST-8 | Stonks stores each US company's statement figures as first filed and each later correction as its own version, read from the SEC's free company facts, with the accession number of the filing. | must | existing | 7 | `src/stonks/ingest/sources/sec_facts.py` keeps the first filed value of each mapped figure and each later change, `EdgarDataSource.fetch_filed_facts` in `src/stonks/ingest/sources/edgar.py` adds the acceptance times, and `filed_fact_versions` (`src/stonks/store/migrations_duckdb/033_filed_fact_versions.sql`) stores them through `stonks ingest edgar --kinds facts` and the backfill's `edgar_kinds`. Tests: `tests/unit/test_sec_company_facts.py`, `tests/integration/test_filed_facts_lake.py`. Only the line items in `LINE_ITEMS` are kept | SEC-API, P12 |
| REQ-LEAD-HIST-9 | An as-filed figure is visible from the filing's acceptance time, or from the day after its filing date when that time is not stored, and a planted correction in loaded history is never seen by an earlier decision. | must | partial | 7 | `tests/unit/test_pit_restatements.py` proves it for versions Stonks saw arrive, not for loaded history | P12 |
| REQ-LEAD-HIST-10 | A load check on a fixed sample of 200 US companies, 50 of them delisted, and five line items finds at least 99% of the stored as-filed values within 0.5% of the SEC's own data sets, and lists the misses. | must | partial | 7 | `stonks audit filed-facts` (`src/stonks/store/filed_facts_check.py`, `src/stonks/ingest/sources/sec_data_sets.py`) compares stored versions with an SEC data set within 0.5%, fails under 99% and lists the misses. Tests: `tests/unit/test_filed_facts_check.py`, `tests/integration/test_cli_audit.py`. Gap: the fixed sample of 200 companies with 50 delisted is not chosen and the check has not been run on real data. Delisted names also need REQ-LEAD-HIST-11. Both sides come from the same filings, so this proves the loading and not better data. REQ-LEAD-HIST-16 tests that | SEC-SETS |
| REQ-LEAD-HIST-11 | US companies delisted since 2009 are matched to their SEC number and loaded too, and the Data page shows the matched share per delisting year. | must | partial | 7 | `src/stonks/ingest/backfill/phases/edgar.py` lists active stocks only | P14 |
| REQ-LEAD-HIST-12 | The vendor's statements fill only what the SEC data lacks, one value never mixes two sources, and each factor value can name its source, filing and grade. | must | new | 7 | `src/stonks/store/lake.py` merges columns into one row | P12, P44 |
| REQ-LEAD-HIST-13 | A monthly job compares 300 random stored prices, splits and dividends and 300 statement values with a second source, stores the match rate and alerts admins below 99% for prices or 97% for statements. | should | partial | 7 | `src/stonks/production/price_check.py` checks only the latest close of held and signalled tickers | P12, P28 |
| REQ-LEAD-HIST-14 | Yearly figures of EU and UK companies are read from the free European filings index, visible only from the date the index added them. | could | new | 7 | None. The index is not complete and lists Germany and Ireland as missing | XB |
| REQ-LEAD-HIST-15 | A paid US statement source can be added as one source module with no reader changed, and only after a written comparison of 100 companies over 10 years states the gain, the price and what the licence allows a family install. | could | partial | 7 | The seam exists: `src/stonks/ingest/sources/base.py`. No purchase is proposed now | SH, REQ-DATA-GOV-4 |
| REQ-LEAD-HIST-16 | A person compares five figures of 30 filings, chosen at random and 10 of them later corrected, with the filing documents themselves, at least 148 of the 150 match, and the same page reports on the 200 companies what share of as-filed values differ from the data vendor's current figures. | must | new | 7 | None. That share is the real gain over a source that fills values back. If it is small, the page says so | P12, PF-DATA |

### Ranking systems (RANK)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-RANK-1 | A trader can save a ranking system as a tree of up to 50 factors or formulas with weights, groups and a direction each, and gets one score from 0 to 100 per name and day. | must | partial | 7 | The per-factor group is built: `CSRank`, `CSZScore`, `CSDemean` and `CSWinsorize` take a `sector` or `size` group in `src/stonks/factors/expression.py` and `src/stonks/factors/sql.py` (REQ-LEAD-RANK-3). Gap: no saved tree of factors with weights and directions, and no 0 to 100 score. `src/stonks/strategies/examples/factor_strategy.py` still ranks by one factor. The Studio's Score block (REQ-FLOW-BLOCK-3) must use the same engine | PF-RANK |
| REQ-LEAD-RANK-2 | A saved ranking system works by its id wherever a factor id does (screener, tear sheet, factor strategy, dataset, Studio), with the same value for the same name and day. | must | new | 7 | `src/stonks/factors/registry.py` takes a library id or a formula. REQ-UNIV-SCR-6 | P43, P44 |
| REQ-LEAD-RANK-3 | Each factor can be ranked against the whole universe, its sector or its size group, and a group with fewer than 10 names uses the whole universe and says so. | must | existing | 7 | `src/stonks/factors/sql.py` runs `CSRank`, `CSZScore`, `CSDemean` and `CSWinsorize` over the universe or within a `sector` (point in time, from `instrument_sector_versions` through `src/stonks/factors/groups.py` and the view in `src/stonks/store/pit.py`: a version counts once seen by the bar's close, so an intraday bar never takes a label seen later that day) or `size` group, and a missing group or one under 10 names uses the universe. `group_fallbacks` in `src/stonks/factors/engine.py` flags those cells and the panel logs them. The formula help in the console says the rule. Tests: `tests/unit/test_factor_grouped_ops.py`. Showing the flag per ranked name comes with REQ-LEAD-RANK-5 | PF-SCOPE |
| REQ-LEAD-RANK-4 | A trader chooses per ranking system whether a missing value ranks lowest or in the middle, and each ranked name shows how many of its factors were missing. | must | new | 7 | `factor_strategy.py` scores only names that have a value | PF-RANK |
| REQ-LEAD-RANK-5 | Opening a ranked name shows each factor's value, rank, weight, grade and filing date, and the parts add up to the score. | should | new | 7 | `src/stonks/portfolio/explain.py` explains orders only | PRODUCT.md principle 3 |
| REQ-LEAD-RANK-6 | Every edit makes a new numbered version, and a strategy on trial or live keeps the version it was tested with until a person changes it. | must | new | 7 | `src/stonks/registry/versions.py` covers fitted models, not formulas and weights | P46 |
| REQ-LEAD-RANK-7 | A rank test splits the universe into 5, 10 or 20 buckets on each rebalance date and shows each bucket's yearly return after costs, its excess over the equal-weight universe and the benchmark, its number of names and its turnover, for the whole window and each half. | must | existing | 7 | `src/stonks/lab/rank_test.py` simulates each bucket and the equal-weight universe with `src/stonks/lab/vectorized.py` and the backtest's cost model, and `stonks factors ranktest` (`src/stonks/cli_factors.py`) shows every figure per period. Each test is a trial (`src/stonks/lab/research_trials.py`). Checked against the event engine in `tests/unit/test_lab_vector_rank.py`. The console page is REQ-LEAD-RANK-17 | P15, P18, PF-TEST |
| REQ-LEAD-RANK-8 | Every tested change of a system's factors, weights, scope or buckets counts as one trial of that system and its copies, rank tests stop at its lockbox start, and the result shows the count beside the return. | must | partial | 7 | Tear sheets are trials already (REQ-UNIV-FAC-12). The lockbox is REQ-LAB-DATA-12. No such count was found on Portfolio123's pages | P2, P7 |
| REQ-LEAD-RANK-9 | A rank test can run unchanged on a second stored universe with both results side by side. | should | new | 7 | None | PF-TEST |
| REQ-LEAD-RANK-10 | A stored rank test run again on unchanged code gives the same numbers after vendor data changed, or names the changed tickers and the size of the drift. | must | partial | 7 | `src/stonks/lab/verify.py` does this for lab runs | P46, PF-DATA |
| REQ-LEAD-RANK-11 | A monthly rank test of 10 factors on 3,000 names over 15 years finishes in under 5 minutes the first time and under 30 seconds from cache, with under 4 GB of memory, on the reference PC. | should | partial | 7 | `tools/rank_test_bench.py` times the bucket books alone on synthetic prices. On 2026-12-15 on the reference PC, 10 factors, 3,000 names, 15 years of daily bars (3,780), monthly decisions and 10 buckets took 31 seconds in all (about 3 seconds a factor) with a 0.8 GB peak. Not measured end to end: reading 15 years of bars and computing 10 factors for 3,000 names on the reference PC, cold and from the panel cache, is still open. Factor requests take up to 5,000 names (`MAX_UNIVERSE` in `src/stonks/app/factors.py`). LEAD8 allows 5,000 names for rank tests and ranking backtests on daily bars, as a queued job that waits for free memory. Ranking backtests still stop at 1,000 and a rank test is not a queued job yet (REQ-LAB-PERF-1) | P49, LEAD8 |
| REQ-LEAD-RANK-12 | A ranking strategy buys names above a buy rank and sells a held name only when it falls below a separate, lower sell rank, and its result shows turnover, cost and return with and without that gap, both counted as trials. | must | new | 7 | `factor_strategy.py` drops a name as soon as it leaves the top slice | P2, P23 |
| REQ-LEAD-RANK-13 | A ranking universe can require a lowest price, market value and median 20-day traded value in euro as known on the day, and a name that fails leaves before ranking. | must | partial | 7 | REQ-UNIV-SET-6 filters by price and dollar volume. One base currency is REQ-UNIV-SCR-9 | P20, PF-TEST |
| REQ-LEAD-RANK-14 | A ranking strategy can cap names per sector at selection and fills the free places with the next best names from other sectors. | should | partial | 7 | `src/stonks/production/rules/sector_cap.py` cuts orders later and does not refill | P25 |
| REQ-LEAD-RANK-15 | Every ranked portfolio result states the amount of money at which its costs double, from the same impact model the backtest uses. | should | partial | 7 | `src/stonks/backtest/costs.py` models impact. No such figure was found | P19, P20 |
| REQ-LEAD-RANK-16 | A person with no broker can follow a ranking strategy and gets one message per rebalance with the names to buy and to sell and the rank of each. | must | partial | 7 | Notify mode exists (`docs/without-a-broker.md`). Messages carry no ranks | Owner: no broker needed |
| REQ-LEAD-RANK-17 | The ranked list, the rank test and the portfolio work at 375 px with no sideways scroll, in English and Greek, with a text form of every chart. | must | new | 7 | New pages. REQ-UNIV-XC-6 | QUAL10 |
| REQ-LEAD-RANK-18 | A trained ranking model can be one factor in a ranking system, and on a past date it gives only scores from a model trained on data that ended before that date with a gap at least as long as its label. | should | new | 7 | `src/stonks/strategies/examples/learning_ranker.py` is a whole strategy. Its trials are counted already (REQ-UNIV-FAC-12) | P9, P12, PF-ML |
| REQ-LEAD-RANK-19 | A trained ranking model is always shown beside the equal-weight average of the same factors on the same dates and costs, and the result says in words when it does not beat it. | must | new | 7 | None | P15 |
| REQ-LEAD-RANK-20 | Training a ranking model on 100 features, 1,000 names and 10 years of weekly rows finishes in under 30 minutes on the reference PC, and it waits in the queue while memory is short. | should | new | 7 | Not measured | P49, PF-COST (billed by the hour) |

### An engine nobody waits for (SPEED)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-SPEED-1 | One public command runs the same three cases in Stonks, NautilusTrader and LEAN on the same seeded data (500 tickers of daily bars for 20 years, 50 tickers of minute bars for a year, a sweep of 1,000 trials) and writes time, bars per second, peak memory, versions and machine. | must | new | 8 | `tools/benchmark.py` has no backtest speed case and no other engine | QC-PERF, NT-BENCH |
| REQ-LEAD-SPEED-2 | A case counts only when all engines make the same trades and end within 0.01% of the same value under the same cost rule, and a case that cannot match is published as Not comparable with the reason. | must | new | 8 | None | P21 |
| REQ-LEAD-SPEED-3 | The benchmark's code, seed, pinned versions and newest full results are in the public repository with the losses, and no page claims Stonks is faster than another engine without a link to a result less than 180 days old. | must | new | 8 | None | PRODUCT.md (never invent results) |
| REQ-LEAD-SPEED-4 | On one core of the reference PC a moving average backtest of 500 tickers over 20 years of daily bars finishes in under 10 seconds and in at most twice NautilusTrader's time on the same PC in the first case of REQ-LEAD-SPEED-1, and one of 50 tickers over a year of minute bars finishes in under 60 seconds. | should | new | 8 | No baseline yet. 10 seconds is about 250,000 bars a second. NautilusTrader's own benchmark gives about 540,000 events a second for a moving average cross on a faster processor, so we expect to lose this case even when the target is met. The numbers are set again after the first measurement | STRAT12, NT-BENCH |
| REQ-LEAD-SPEED-5 | A strategy may score a whole block of tickers and bars in one call, every built-in price-only strategy and Studio price rule does so, and a property test proves the same scores, orders and fills as the one-by-one path. | must | new | 8 | `src/stonks/backtest/engine.py` scores one ticker and one bar at a time | P12, NT |
| REQ-LEAD-SPEED-6 | Each backtest and lab run records the seconds spent reading, scoring, building orders, filling and reporting, so a slow run names its slowest part. | should | new | 8 | No time split was found in `src/stonks/backtest/report.py` | Measure before changing |
| REQ-LEAD-SPEED-7 | A sweep whose tasks take at least 1 second each runs at least 10 times faster on 16 worker processes than on 1, stays under the memory reserve and gives identical results. | should | partial | 8 | Pools exist (REQ-LAB-PAR-1, REQ-LAB-PAR-6). `docs/capacity.md` has one case on 4 processes | P45 |

### Second, tick and order book data (TICK)

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-TICK-1 | An admin can keep raw trades and quotes for at most 20 chosen tickers, at most 90 days and 50 GB by default, the oldest days go first, and reaching a limit stops only this store and says so. | should | partial | 8 | `src/stonks/streaming/recorder.py` has day files and a full-disk stop, no ticker list or size limit | QC-DATA |
| REQ-LEAD-TICK-2 | US tick history can be fetched for a chosen ticker and day range, with the expected size, time and calls shown first, and a plan without it gets a plain sentence. | should | new | 8 | `src/stonks/ingest/sources/eodhd.py` has no tick support. The vendor's pages disagree on whether our plan includes it | EO-TICK |
| REQ-LEAD-TICK-3 | Bars of 1, 5, 15 and 30 seconds can be built from stored ticks for charts and fills, and 60 seconds of them add up exactly to the minute bar from the same ticks. | could | new | 8 | `src/stonks/core/interval.py` starts at 1m. No strategy decides below one minute | QC-DATA |
| REQ-LEAD-TICK-4 | An intraday backtest can fill from stored ticks where they exist, states the share of fills that used ticks, quotes or bars, and shows the result next to the bar-only one. | should | new | 8 | `src/stonks/backtest/fills.py` uses the next bar and the last recorded quote | P20, P21 |
| REQ-LEAD-TICK-5 | When the trader's own broker login gives market depth, the order ticket shows the spread and the cost of filling the order through up to 10 levels, asks for at most 3 tickers at once, never uses a book older than 5 seconds or crossed, and falls back to the normal cost line. | should | new | 8 | None. The cost line is REQ-UX-MONEY-8 | IB-LINES, NT-DATA |

### Futures (FUT)

Research and paper only. [LEAD6](decisions.md#ten-open-questions-answered-by-claude) keeps live futures out of scope, so REQ-LEAD-FUT-5 is not built.

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-FUT-1 | Each futures contract is stored with its multiplier, price step, currency, session, first notice day, last trade day and settlement type, and a contract with any of them missing gets no price. | should | partial | 8 | `src/stonks/core/instruments.py` checks kind, multiplier, underlying and expiry | QC-PRICE |
| REQ-LEAD-FUT-2 | A futures backtest takes signals from a continuous series but fills, marks and rolls real dated contracts, reports roll cost on its own line, and a test proves that adding later contracts changes no past signal. | should | new | 8 | No futures data, roll or backtest exists. Whether our data plan has futures is not confirmed | P12, DB |
| REQ-LEAD-FUT-3 | Futures are sized by full contract value, the total stays at or below the portfolio's value by default, and a 20% overnight gap must leave cash above the margin the exchange asks for. | should | new | 8 | `src/stonks/accounts/rules/margin.py` knows cash and stock margin only | CM, P26 |
| REQ-LEAD-FUT-4 | A paper future is rolled or closed at least 3 sessions before first notice or last trade day, and a failed roll alerts the trader the same day. | should | new | 8 | The expiry watch in `src/stonks/options/live/expiry.py` is the pattern | P40 |
| REQ-LEAD-FUT-5 | If a later decision allows live futures, they open only for cash-settled micro or smaller index contracts at Interactive Brokers, with the broker's margin preview on each ticket and a resting stop. | could | new | 8 | Not built, and not to be built now: live futures stay out of scope (LEAD6). Whether the needed documents exist for EU retail clients is not confirmed | IB-FUT, LEAD6 |

### Rented machines for rare large runs (RENT)

All four are optional. If renting is built, none of them may be left out.

| ID | Requirement | Priority | Status | Stage | Evidence | Source |
|---|---|---|---|---|---|---|
| REQ-LEAD-RENT-1 | Renting is off by default, and when it is on a person sees the time at home, the time and price rented and the money left this month, and nothing is rented without a confirmation for that run. | could | new | 8 | A remote worker exists (`src/stonks/lab/offload/remote_worker.py`, REQ-LAB-PAR-2). Nothing rents a machine | QC-PRICE, HZ |
| REQ-LEAD-RENT-2 | A monthly cap (20 EUR with tax by default) and a cap per run (5 EUR) count reserved hours as well as used ones, and a running machine is stopped before a cap with its finished trials kept. | could | new | 8 | None | HZ |
| REQ-LEAD-RENT-3 | Every rented machine deletes itself at its deadline without help from the home PC, a check every 15 minutes deletes any machine that Stonks started and no longer tracks, and a drill that cuts the home connection ends with no machine left billing. | could | new | 8 | None. The provider bills until a server is deleted | HZ, P49 |
| REQ-LEAD-RENT-4 | A rented machine receives only the strategy and the bars the run needs, never people, portfolios, broker logins or the data key, its token ends with the run and its disk is deleted with it. | could | partial | 8 | The worker token is narrow. `src/stonks/lab/offload/snapshot.py` copies every table of the lake. The vendor's terms on rented servers are not confirmed | EO-TERMS |

## Existing lines these rows would change

The answers of 2026-12-22 changed the lines marked done. A row whose rule changed and whose code does not follow yet is partial and names the gap. The others wait for the stage that builds them.

| Line | What changes | State |
|---|---|---|
| [books.md](books.md) out of scope: every book stays private to its owner | A person may publish their own record, by their own choice and in percentages only | Done, LEAD2 |
| S8: nothing is public | Stays true for the app. Published result files are static and live on another host | No change, LEAD2 |
| [ux.md](ux.md) out of scope: social features, leaderboards between people. [flow.md](flow.md) out of scope: public galleries and rankings of flows | A library inside this install that orders strategies by evidence and never people | Done, LEAD5 |
| [exec.md](exec.md) out of scope: futures, crypto at IBKR, a second live broker. The same list is in [live-trading.md](../design/live-trading.md) | Crypto exchanges and crypto at Interactive Brokers. Saxo is not decided yet. Futures in research and on paper only, so live futures stay out of scope | Done, LEAD6 |
| S4: the owner's data key serves everyone | Narrower for live prices only: the holder of the key sees them until the vendor agrees in writing | Done, LEAD7 |
| REQ-ADV-STREAM-1 and REQ-ADV-PROC-1: streaming and the engine are off by default. ADV11 and REQ-ADV-XC-2: an admin switches them | Live prices are on by default for the key holder, and a trader starts an intraday portfolio on paper alone. The admin keeps the global off switch | Done, LEAD7. The rows are partial |
| LAB8 and REQ-LAB-PERF-1: at most 1,000 tickers in a run | 5,000 for rank tests and ranking backtests on daily bars, as a queued job. Every other run keeps 1,000 | Done, LEAD8. The row is partial |
| REQ-PORT-CON-7: small changes do not trade | Money a plan added is exempt (REQ-LEAD-BUY-2). Done: the row now says so | Stage 2a |
| REQ-PORT-RULE-5: one cap per ticker for every portfolio | One broad fund may be the whole mix of a fixed mix plan, when Stonks can look through its holdings and the trader confirmed it once. Every other portfolio keeps the cap | Done, LEAD4. The row is partial |
| REQ-ADV-OPTLIVE-4: only an admin sets the options approval level. ADV11, REQ-ADV-XC-2 and REQ-ADV-OPTLIVE-1: live options are off until an admin switches them on | The portfolio's owner does both for their own portfolio, as S10 says for real money. The admin keeps the off switch for the install | Done, LEAD23. REQ-ADV-OPTLIVE-4 and REQ-ADV-XC-2 are partial. Every portfolio still starts at approval level `none` |
| REQ-EXEC-STAGE-1, -2 and -14 and EXEC4: `gateway_readonly`, then `broker_paper`, then real money, with no stage skipped | At an exchange with no test account, practice on its live quotes takes the place of `broker_paper` (REQ-LEAD-COIN-18) | Done, LEAD24. The rows are partial |
| REQ-BOOKS-CF-4 and REQ-BOOKS-CF-10: a broker portfolio's flows come only from its sync | A statement file from the same broker also counts. Typing one by hand stays refused (REQ-LEAD-CASH-5) | Stage 4 |
| REQ-ADV-STREAM-6: a gap is filled from REST minutes, marked existing | Likely partial, once a live check confirms the vendor's delay | Stage 0 |
| REQ-ADV-ENGINE-12: the 25,000 USD day trading rule | The rule the broker applies today (REQ-LEAD-INTRA-6) | Stage 0 |
| REQ-DATA-PIT-3: marked existing | True for what Stonks saw arrive. Loaded history gets a grade (REQ-LEAD-HIST-1) | Stage 0 |

## Conflicts resolved

- **One comparison or two.** The track record work and the Composer work both asked for a chart of real results next to the test. It is one chart, one phrase and one rule (REQ-LEAD-GAP-2, REQ-LEAD-GAP-3), used by the portfolio page, the strategy page, the library and the go-live check.
- **One fund check.** Four topics asked for the key information document rule earlier than at order time. It is one shared check (REQ-LEAD-COST-5), with one gate (REQ-LEAD-START-3) that uses it.
- **One fixed mix.** The plan and the Studio block use the same target object. Plans do not wait for the block.
- **Steady buying against halts.** A plan is meant to keep buying in a fall, and the drawdown halt stops buys. The rows keep the halt (REQ-LEAD-BUY-3), and the plan page says so. LEAD4 confirmed it, to look at again after 6 months of real use.
- **A public record against tickers.** Readers would like to see trades. The rows leave tickers and holdings out, because they expose the person and bring the page closer to a recommendation.
- **Triggers against seals.** Append-only triggers stop mistakes. The owner of the PC can drop them, so an outsider needs the hash chain and the outside timestamp.
- **A refused stop.** Freqtrade sells at market. Stonks asks, unless the trader chose the sale beforehand (REQ-LEAD-COIN-15).
- **A hash against a private book.** One hash over amounts and fills cannot be checked by a reader who never sees them. The seal has a public layer that anyone can check and a private one that only its owner can open (REQ-LEAD-SEAL-2, REQ-LEAD-PUB-8).
- **Speed against one pipeline.** A faster engine from outside would decide and fill in its own way and break parity between test and real trading. Stonks keeps its own engine and uses the others to measure it.
- **The `naked` approval level.** It stays for orders a person places. No options strategy may use it (REQ-LEAD-OPT-3).
- **Rows dropped in review.** Following a person, sharing that one trades with real money, decisions on bars under a minute, a GPU rule for the lab, splitting one run over several rented machines, and a store of order books. Each was weak or would reverse a decision for little gain.

## Out of scope

- Matching the number of users, shared strategies, brokers, exchanges, factors or cloud machines of a competitor. The [design](../design/beyond-competitors.md) says what Stonks aims for in place of each.
- Promising a profit, or showing a public result as advice or as an audited or GIPS figure.
- Following or copying a person, and a library across installs or on the public web. A strategy travels as a file (REQ-FLOW-SHARE-1).
- Moving money from a bank or a card, and recommending a fund.
- Crypto perpetual futures, margin, staking, lending and withdrawals at an exchange.
- Trading at Trading 212 without its written consent, at Binance while it is not in the EU register, and at Alpaca while the owner's decision stands. DEGIRO stays file import.
- Fractional orders to Interactive Brokers while its API refuses them. The line in [exec.md](exec.md) stays. Read the broker's page again every six months.
- Live futures (LEAD6). REQ-LEAD-FUT-5 keeps the conditions in case a later decision allows them.
- Decisions on bars shorter than a minute, market making, queue position and full order book replay. The line in [adv.md](adv.md) stays.
- A second trading engine inside the product.
- Running the real-money stages themselves (roadmap 19.12). That stays an operation of the owner. The PROOF rows only measure it.

## Sources

All pages were read on 2026-12-14. Prices and terms change, so read them again before building.

| Key | Page |
|---|---|
| QC-REC | QuantConnect, live against backtest: https://www.quantconnect.com/docs/v2/cloud-platform/live-trading/reconciliation.md |
| QC-PRICE | QuantConnect prices: https://www.quantconnect.com/pricing.md |
| QC-BRK | QuantConnect live routes: https://www.quantconnect.com/docs/v2/cloud-platform/live-trading/brokerages |
| QC-DEV | QuantConnect guide for a new broker: https://www.quantconnect.com/tutorials/open-source/brokerage-development-guide |
| QC-CASH | QuantConnect cash and the monthly example: https://www.quantconnect.com/docs/v2/writing-algorithms/portfolio/cashbook |
| QC-LEAN | LEAN, the free engine, and its command line tool: https://github.com/QuantConnect/Lean and https://www.quantconnect.com/docs/v2/lean-cli/key-concepts/getting-started |
| QC-DATA | QuantConnect US stock data: https://www.quantconnect.com/docs/v2/writing-algorithms/securities/asset-classes/us-equity/requesting-data |
| QC-PERF | QuantConnect speed chart (values could not be read): https://www.quantconnect.com/performance |
| CO-NEW | Composer, what's new: https://www.composer.trade/whats-new |
| CO-RET | Composer, how returns are worked out: https://help.composer.trade/article/35-cumulative-return |
| CO-TUT | Composer, editor tutorial: https://help.composer.trade/article/54-create-tutorial |
| CO-LIB | Composer, Discover: https://help.composer.trade/article/55-discover-tutorial |
| CO-STR | Composer, public strategy list: https://www.composer.trade/trading-strategies |
| CO-COPY | Composer, edit a copy: https://help.composer.trade/article/81-how-to-get-started |
| CO-AI | Composer, Trade with AI: https://help.composer.trade/article/254-what-is-trade-with-ai |
| CO-CASH | Composer, why cash is left: https://help.composer.trade/article/149-why-is-my-symphony-holding-cash |
| CO-FLOW | Composer, queued buys (2025-10-16) and recurring deposits (2025-06-27): https://help.composer.trade/article/246-queued-buys and https://help.composer.trade/article/202-faqs-recurring-deposits |
| NT | NautilusTrader: https://nautilustrader.io/ and https://github.com/nautechsystems/nautilus_trader |
| NT-BENCH | NautilusTrader's own benchmark (baseline of 2026-08-10, later changes noted there): https://github.com/nautechsystems/nautilus_trader/blob/develop/crates/backtest/benches/BENCHMARKS.md |
| NT-DATA | NautilusTrader data types: https://nautilustrader.io/docs/latest/concepts/data/ |
| FT | Freqtrade, home: https://www.freqtrade.io/en/stable/ |
| FT-EX | Freqtrade, exchanges: https://www.freqtrade.io/en/stable/exchanges/ |
| FT-STOP | Freqtrade, stops: https://www.freqtrade.io/en/stable/stoploss/ |
| PF-PRICE | Portfolio123 plans: https://www.portfolio123.com/sv/register/retail |
| PF-DATA | Portfolio123 data providers and history: https://portfolio123.customerly.help/en/articles/19806-our-financial-data-providers-and-approach-to-historical-data-accuracy |
| PF-RANK | Portfolio123, how ranking works: https://portfolio123.customerly.help/en/articles/17976-how-ranking-works |
| PF-SCOPE | Portfolio123, rank scope: https://portfolio123.customerly.help/en/articles/14052-dataminer-operation-ranks-performance |
| PF-TEST | Portfolio123, rank test: https://portfolio123.customerly.help/en/articles/13770-how-to-run-a-rank-performance-test |
| PF-ML | Portfolio123, machine learning guide: https://portfolio123.customerly.help/en/articles/34576-ai-factors-user-guide |
| PF-COST | Portfolio123, training cost: https://portfolio123.customerly.help/en/articles/35810-costs-associated-with-using-aifactor |
| PF-OSF | Portfolio123 forum, models declared in advance (title only): https://community.portfolio123.com/t/two-pre-registered-designer-models-on-osf/76678 |
| IB-REC | Interactive Brokers recurring investments: https://www.interactivebrokers.com/support/faq/content/1112361625 |
| IB-FRAC | Interactive Brokers, no fractions by API: https://www.interactivebrokers.com/support/faq/content/fractional-trading-available-api-84637087 and https://www.interactivebrokers.com/docs/web-api/changelog |
| IB-KID | Interactive Brokers on PRIIPs: https://www.interactivebrokers.com/support/faq/content/priips-regulation-1136192471 |
| IB-KID2 | Interactive Brokers, fractional holdings: https://www.interactivebrokers.com/support/faq/content/fractional-share-trading-1163260722 |
| IB-STK | Interactive Brokers, European stock fees: https://www.interactivebrokers.ie/en/pricing/commissions-stocks-europe.php |
| IB-FX | Interactive Brokers, currency fees: https://www.interactivebrokers.ie/en/pricing/commissions-spot-currencies.php |
| IB-COIN | Interactive Brokers, crypto for Europe: https://interactivebrokers.ie/en/general/about/mediaRelations/3-31-2026.php and https://www.interactivebrokers.ie/en/pricing/commissions-cryptocurrencies.php |
| IB-LIM | Interactive Brokers, API order limits: https://interactivebrokers.com/docs/tws-api/order-types/limitations.md |
| IB-DATA | Interactive Brokers, market data prices: https://www.interactivebrokers.ie/en/pricing/market-data-pricing.php |
| IB-LINES | Interactive Brokers, data lines and depth: https://www.interactivebrokers.com/docs/market-data/market-data-lines |
| IB-FUT | Interactive Brokers, futures fees: https://www.interactivebrokers.com/en/pricing/commissions-futures.php |
| IB-PDT | Interactive Brokers, day trading rule and clients outside the US (excerpt): https://www.interactivebrokers.com/support/faq/content/non-u-s-residents-subject-28216926 |
| ET-REC | eToro recurring investments: https://www.etoro.com/investing/recurring/ |
| ET-API | eToro, create an order: https://api-portal.etoro.com/api-reference/trading--real/create-an-order.md |
| T2-TERMS | Trading 212 API terms, 4.2(a), 6.2 and 6.3: https://trading212.com/legal-documentation/API-Terms_EN.pdf |
| SX | Saxo, personal live app: https://developer.saxobank.com/openapi/learn/direct-clients-request-for-openapi-application-credentials-for-the-live-environ |
| CCXT | CCXT library and manual: https://github.com/ccxt/ccxt and https://docs.ccxt.com |
| KR-BOT | Kraken allows bots: https://support.kraken.com/articles/360001373983-does-kraken-allow-trading-bots- |
| KR-KEY | Kraken key permissions: https://docs.kraken.com/exchange/guides/rest/api-keys.md |
| KR-INFO | Kraken, what a key may do: https://docs.kraken.com/api-reference/account-data/get-api-key-info |
| KR-ID | Kraken client order ids: https://docs.kraken.com/exchange/guides/general/clordid.md |
| KR-ORD | Kraken orders, stops and the check-only flag: https://docs.kraken.com/api-reference/trading/add-order.md |
| KR-FEE | Kraken fees: https://www.kraken.com/pro/fees |
| KR-PAIR | Kraken BTC/EUR limits: https://api.kraken.com/0/public/AssetPairs?pair=XBTEUR |
| BV-FEE | Bitvavo fees: https://bitvavo.com/en/fees |
| BV-START | Bitvavo keys: https://docs.bitvavo.com/docs/get-started/ |
| BV-ORD | Bitvavo orders: https://docs.bitvavo.com/docs/rest-api/create-order |
| BV-MKT | Bitvavo BTC-EUR limits: https://api.bitvavo.com/v2/markets?market=BTC-EUR |
| BV-RULES | Bitvavo trading rules: https://bitvavo.com/en/trading-rules |
| BV-DEV | Bitvavo developer agreement (excerpt): https://bitvavo.com/en/developer-agreement |
| EO-PRICE | EODHD prices: https://eodhd.com/pricing |
| EO-TERMS | EODHD terms: https://eodhd.com/financial-apis/terms-conditions |
| EO-WS | EODHD live stream: https://eodhd.com/financial-apis/new-real-time-data-api-websockets |
| EO-INTRA | EODHD intraday history: https://eodhd.com/financial-apis/intraday-historical-data-api |
| EO-TICK | EODHD US tick history: https://eodhd.com/financial-apis/us-stock-market-tick-data-api |
| EO-FUND | EODHD fundamentals: https://eodhd.com/financial-apis/stock-etfs-fundamental-data-feeds |
| EO-DEL | EODHD delisted companies: https://eodhd.com/financial-apis/delisted-stock-companies-data-2 |
| SEC-API | SEC company facts: https://www.sec.gov/search-filings/edgar-application-programming-interfaces |
| SEC-SETS | SEC financial statement data sets: https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets |
| XB | European filings index: https://filings.xbrl.org/docs/about |
| SH | Sharadar prices and licence: https://sharadar.com/subscribe and https://sharadar.com/terms |
| ES-FIN | ESMA leaflet on finfluencers (in a 2026-01 folder, the file itself is marked 2025): https://www.esma.europa.eu/sites/default/files/2026-01/Finfluencers_factsheet_EN.pdf |
| ES-FRAC | ESMA on fractional shares: https://www.esma.europa.eu/press-news/esma-news/esma-publishes-guidance-fractional-shares |
| ES-PERP | ESMA on perpetual futures: https://www.esma.europa.eu/node/228326 |
| ES-REG | ESMA register of crypto firms (CASPS.csv), from https://www.esma.europa.eu |
| EU-565 | Delegated Regulation (EU) 2017/565, article 44 (excerpt of a UK copy): https://eur-lex.europa.eu/eli/reg_del/2017/565 |
| FI | FINRA notice 26-10, intraday margin: https://www.finra.org/rules-guidance/notices/26-10 |
| OT | OpenTimestamps: https://opentimestamps.org/ and https://github.com/opentimestamps/opentimestamps-client |
| MY | Myfxbook badges (excerpt): https://www.myfxbook.com/help/?p=300 |
| VG | Vanguard on lump sums (through a search result): https://corporate.vanguard.com/content/dam/corp/research/pdf/cost_averaging_invest_now_or_temporarily_hold_your_cash.pdf |
| CM | CME on contract sizes: https://www.cmegroup.com/articles/2026/the-goldilocks-of-equity-futures-why-contract-size-matters-in-todays-markets.html |
| DB | Databento CME history: https://databento.com/datasets/GLBX.MDP3/futures/GC |
| HZ | Hetzner prices: https://www.hetzner.com/cloud/general-purpose |
