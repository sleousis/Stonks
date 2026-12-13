# Stonks books: requirements

Date: 2026-12-06. Baseline: branch feat/roadmap at 6edd55c6 (draft written against b1e2d520; cited lines rechecked at 6edd55c6). Revised by a completeness review on the same day. Area BOOKS covers the round-trip journal, transaction cost analysis (TCA), P&L and returns, cash flows, tax, FX, insights, fund look-through and CSV statement imports.

## How to read this

- Owner correction (2026-12-06): Stonks has open sign-up. Anyone who reaches the platform can register an account, and an admin can still create accounts. Rows here follow that. Rows marked "Intent review" come from the open sign-up and cross-area review of the same day. Sign-up itself is specified in [acct.md](acct.md) section 15 (REG).
- ID: `REQ-BOOKS-<SUB>-<n>`. Numbers are stable. Add new items at the end of a section.
- Priority: must (v1 ships without it only by an owner decision), should (v1 target), could (later or if cheap).
- Status: existing (built, evidence cited), partial (built in part, the gap is named), new (not built). "existing" needs a test or a code line that proves the exact sentence; a roadmap line alone is not evidence.
- Every requirement is one testable sentence.
- Sources: a code path with line, a test, a doc page, a principle (P-number in `docs/principles.md`), or an external URL.
- Paths are relative to `C:\Git\Stonks`. `src/` means `src/stonks/`. Tests: `tu/` is `tests/unit/`, `ti/` is `tests/integration/app/`, `tm/` is `tests/integration/app/multiuser/`, `te/` is `tests/e2e/`.
- "Note:" lines record a finding or a conflict and how it was resolved.
- Roles: viewer (read only), trader (reads and writes own portfolios), admin (trader rights plus totals; never another person's book), first-time user (no portfolio, no fills, no rates yet).
- States every page must define: empty, loading, partial (some inputs missing), stale (inputs older than their limit), error, success. Sections 11 to 18 hold the rows the review added for these.

Bar for every item: never crash, never stall, never guess a number (a missing rate or price is shown as missing), point in time, vendor-neutral tables, phone first, roles enforced on the server, paper and live never confused.

## 1. Round-trip journal (JRN)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-JRN-1 | The system builds trades from a book's fills by FIFO pairing per ticker, long and short, where a trade's id is the id of its opening fill. | must | existing: `src/journal/trips.py:135` `build_trades`; `tu/test_journal_trips.py:87` | docs/journal.md, roadmap 23.3 |
| REQ-BOOKS-JRN-2 | Each closing fill of a trade is its own leg, and the shares still held form the last, open leg. | must | existing: `tu/test_journal_trips.py:120` | docs/journal.md |
| REQ-BOOKS-JRN-3 | A trade belongs to the sleeve of the strategy whose order opened it, and a person's own orders form the `manual` sleeve. | must | existing: `src/journal/trips.py:206` `sleeve_of`; `tu/test_journal_trips.py:135` | docs/journal.md |
| REQ-BOOKS-JRN-4 | Splits and dividends applied to the book rescale open lots and their excursions. | must | existing: `tu/test_journal_trips.py:218` | P13 |
| REQ-BOOKS-JRN-5 | Each leg shows holding time, worst move (MAE), best move (MFE) from daily bars, exit efficiency from 0 to 1, and the exit trigger (stop, signal, no new pick, risk rule, by hand). | must | existing: `src/journal/trips.py:212`, `:299`; `tu/test_journal_trips.py:87`, `:109` | docs/journal.md |
| REQ-BOOKS-JRN-6 | The R multiple uses the first stop found by the stop-source registry (order plan, then protective stop), and a stop on the wrong side of the entry gives no R. | must | existing: `src/journal/stops/__init__.py`; `tu/test_journal_trips.py:151`, `:175`, `:208` | docs/journal.md, P43 |
| REQ-BOOKS-JRN-7 | Option contracts are left out of the journal until the contract multiplier is applied to their P&L. | must | existing: `tu/test_journal_trips.py:237` | docs/journal.md |
| REQ-BOOKS-JRN-8 | A trader can set on each trade tags (up to 20), mistakes (up to 20), a playbook of the portfolio owner, a followed-plan flag and a review of up to 4000 characters. | must | existing: `src/app/journal.py:89-99`; `ti/test_api_journal.py:119` | docs/journal.md |
| REQ-BOOKS-JRN-9 | Playbooks belong to one person, and another person's playbook cannot be used, read or edited. | must | existing: `ti/test_api_journal.py:170` | docs/journal.md |
| REQ-BOOKS-JRN-10 | Results split win rate, P&L, average R and efficiency by tag, mistake, playbook, sleeve and followed plan, counting closed legs only and a multi-tag trade once per group. | must | existing: `src/journal/analytics.py:75`; `tu/test_journal_analytics.py:57`, `:77` | docs/journal.md |
| REQ-BOOKS-JRN-11 | The P&L calendar books each closed leg's realised P&L on its UTC exit day and sums ISO weeks and months in the portfolio's base currency. | must | existing: `src/journal/analytics.py:143`; `tu/test_journal_analytics.py:86`; `ti/test_api_journal.py:190` | docs/journal.md |
| REQ-BOOKS-JRN-12 | A leg whose currency has no stored FX rate is left out of the calendar and counted in a visible "left out" figure. | must | existing: `src/app/journal.py:596-600` | docs/journal.md, docs/tax.md |
| REQ-BOOKS-JRN-13 | The journal is reachable from the console (`/journal` with Trades, Calendar, Results, Playbooks and Costs tabs), the CLI, the API and read-only MCP tools. | must | existing: `web/src/app/pages/journal/journal.page.ts:24-33`; `src/mcp/tools/journal.py:37-134` | docs/journal.md |
| REQ-BOOKS-JRN-14 | The journal includes trades that a broker sync or a CSV import brought in, paired with the same rules as Stonks fills and marked by source. | must | existing: `load_ledger` adds `outside_trades` (`src/journal/trips.py`, `src/connections/outside_trades.py`), sleeve `manual`, `source` broker or import. `tu/test_journal_trips.py` `test_outside_trades_pair_with_stonks_fills_under_their_own_ids`. `tm/test_journal_outside_trades_api.py` `test_a_synced_trade_pairs_with_fills_and_a_copy_of_a_fill_is_not_counted`, `test_an_import_undo_leaves_the_review_orphaned_and_on_no_other_trade` | derived, roadmap 23.17 |
| REQ-BOOKS-JRN-15 | The trade review page shows a price chart of the trade's period with each entry, exit and the initial stop marked. | should | new | https://www.tradervue.com/site/?p=190, https://www.stockbrokers.com/review/tools/tradervue |
| REQ-BOOKS-JRN-16 | A trader can download the round trips with their legs, R, excursions and review fields as CSV. | should | new: `ExportKind` lists only orders, fills, the TCA journal, snapshots, pnl and lab trials (`src/app/exports.py:31`), and the Journal page's export button shows only on the Costs tab (`web/src/app/pages/journal/journal.page.ts:79`) | roadmap 13.12, https://www.tradervue.com/site/?p=190 |
| REQ-BOOKS-JRN-17 | A trader can write one dated note per trading day (plan before, review after) that shows on the P&L calendar day. | must | existing: `src/journal/store.py` `save_day_note`; `ti/test_api_journal.py` `test_a_daily_note_shows_on_its_calendar_day` | https://play.google.com/store/apps/details?id=com.tradersync, Steenbarger via P42; Owner BOOKS7: v1 (2026-12-06) |
| REQ-BOOKS-JRN-18 | Results show expectancy per trade, profit factor and the largest win and loss per group. | should | new | https://www.stockbrokers.com/review/tools/tradervue |
| REQ-BOOKS-JRN-19 | A trader can attach up to 3 images (chart screenshots) to a trade review, each at most 5 MB, stored with the review and private to the owner. | should | existing: `src/journal/store.py` `add_review_image`; `ti/test_api_journal.py` `test_up_to_three_screenshots_per_review_private_to_the_owner` | https://play.google.com/store/apps/details?id=com.tradersync; Owner BOOKS7: v1 (2026-12-06) |
| REQ-BOOKS-JRN-20 | The journal flags a mistake tag that cost money in 3 or more trades of the last 30 days, as a plain statement with no trade suggestion. | could | new | https://www.luxalgo.com/blog/tradersync-trade-journal-review/ |
| REQ-BOOKS-JRN-21 | Journal trades and the calendar can be filtered by date range, status, ticker, sleeve, origin, side, tag, mistake, playbook, followed plan and win or loss, and the active filter is kept in the URL so a reload or a shared link shows the same list. | should | partial: the API filters by status, sleeve, origin, ticker, since, until, tag, mistake, playbook and plan (`src/api/routers/journal.py:55-80`); side and win or loss are missing, and the console keeps only `?tab=` in the URL. Note: the draft understated the built filters. | https://www.tradervue.com/site/?p=190 |
| REQ-BOOKS-JRN-22 | A trade's review and labels keep a history: each save is a new version with author and time, and the trade page can show earlier versions. | should | new: `trade_annotations` is overwritten in place (`src/journal/store.py`, `ON CONFLICT (portfolio_id, trade_id) DO UPDATE`) | P41, append-only state rule |
| REQ-BOOKS-JRN-23 | Trade ids stay stable and unique per portfolio when outside trades join (JRN-14), so an existing review never moves to another trade. | must | existing: an outside trade's id is `ACTIVITY_ID_BASE` plus its activity id (`src/connections/outside_trades.py`), reviews no longer need a fill (`src/store/migrations_sqlite/090_journal_outside_trades.sql`). `tm/test_journal_outside_trades_api.py` `test_an_imported_trade_shares_no_id_with_a_fill_and_keeps_its_own_review`. `tests/integration/test_migration_090_journal_outside_trades.py` | P44 |
| REQ-BOOKS-JRN-24 | When an import undo or a fill correction removes a trade's opening fill, its review is kept as orphaned, listed on the Journal page with its old ticker and dates, and never shown on another trade. | must | existing: `JournalService.orphaned_reviews` and `GET /api/journal/orphaned-reviews` (`src/app/journal.py`, `src/api/routers/journal.py`), the review keeps ticker and dates (`trade_annotations.ticker`, `entry_at`, `exit_at`), listed on the Trades tab (`web/src/app/pages/journal/journal-orphans.ts`). `tm/test_journal_outside_trades_api.py` `test_an_import_undo_leaves_the_review_orphaned_and_on_no_other_trade`. `web/src/app/pages/journal/journal-views.spec.ts`. Note: Stonks never deletes a fill, so an import undo (or a sync that replaces a CSV row) is the path that orphans a review. | P41, never-guess bar |
| REQ-BOOKS-JRN-25 | A leg whose daily bars are missing for part of its life shows MAE, MFE and efficiency as empty with the reason, never computed from partial bars. | must | existing: `_coverage` in `src/journal/trips.py` needs a bar on the entry and exit day and no gap over 5 days, `excursions_missing` says why. `tu/test_journal_trips.py` `test_a_leg_with_a_missing_bar_has_no_excursions_and_says_why`, `test_a_leg_without_bars_on_its_exit_day_has_no_excursions`, `test_a_weekend_is_not_a_gap`. the trade page shows the reason (`web/src/app/pages/journal/journal-trade.page.spec.ts`) | never-guess bar |
| REQ-BOOKS-JRN-26 | Open legs show unrealised P&L at the latest close with that close's date, and are left out of win rate, average R and the calendar until closed. | must | existing: `mark_date` on each open leg (`src/journal/trips.py`), shown beside the last close on the trade page. `tu/test_journal_trips.py` `test_an_open_leg_is_marked_at_the_latest_close_with_its_date`. `tm/test_journal_outside_trades_api.py` `test_an_open_leg_shows_its_mark_day_and_stays_out_of_results` (calendar and breakdown count the closed leg only). `tu/test_journal_analytics.py:57` | P12 |
| REQ-BOOKS-JRN-27 | A first-time user with no fills sees a Journal empty state that names the next step (subscribe a portfolio, place a manual order or import a CSV), on every tab. | must | partial: empty lists render; no test asserts the next-step text per tab | never-crash bar |

## 2. Transaction cost analysis (TCA)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-TCA-1 | Every order records its decision price, decision time, decision context (trigger, strategy, score, rank, constructor, target weight) and expected cost in bps. | must | existing: `src/production/tca.py:284` `annotate_orders`; `tu/test_tca.py:151` | P22, P42 |
| REQ-BOOKS-TCA-2 | The system computes implementation shortfall per order as delay, impact and fees, in currency and in bps of the decision notional, with favourable moves negative. | must | existing: `src/production/tca.py:208`; `tu/test_tca.py:24`, `:39`, `:49` | P22, Perold (in module docstring) |
| REQ-BOOKS-TCA-3 | The unfilled part of an order is costed as opportunity cost at the next session's close, and stays empty until that close exists. | must | existing: `tu/test_tca.py:81`, `:91` | P22 |
| REQ-BOOKS-TCA-4 | The convention gap measures live fills against the backtest's next-open fill, and a paper book's convention cost is zero. | must | existing: `tu/test_tca.py:97` | P21 |
| REQ-BOOKS-TCA-5 | Summaries weight by notional and group by all, strategy, ticker, portfolio, algo, day, week or month, with a base-currency view. | must | existing: `src/production/tca.py:76`, `:452`; `tu/test_tca.py:131`; docs/tax.md table | P22 |
| REQ-BOOKS-TCA-6 | Benchmark prices that arrive a session later are filled by the `tca` tick hook after every tick. | must | existing: `src/production/tca.py` `refresh_benchmarks` (docstring); `tests/integration/test_tca_tick.py` | P22 |
| REQ-BOOKS-TCA-7 | A trader can add notes to an order, only the author edits a note, and a viewer cannot write one. | must | existing: `ti/test_api_tca.py:128`, `:157`, `:163` | P41 |
| REQ-BOOKS-TCA-8 | Another person's order reads as missing (404), never as forbidden. | must | existing: `ti/test_api_tca.py:119` | docs/security.md |
| REQ-BOOKS-TCA-9 | The same shortfall math prices backtest fills, so live and backtest costs are shown side by side per strategy. | must | existing: `src/production/tca.py:498` `cost_comparison`, `:525`; `tests/integration/test_tca_backtest.py` | P21 |
| REQ-BOOKS-TCA-10 | When a strategy's live cost runs above its modelled cost by more than a set margin over 20 or more fills, the owner gets one notification. | should | partial: the gap is a live-stage gate metric (roadmap 19.9), but no standing alert outside the stage gates | P19, P22 |
| REQ-BOOKS-TCA-11 | An order with no decision price (manual order placed while prices were stale, or an imported trade) shows shortfall as empty with the reason, and is left out of weighted summaries with a count. | must | partial: The journal query in `src/production/tca.py:607` filters on a positive decision price, so these orders are dropped from rows and summaries. Gap: The order is left out with no row, reason or count. No test for a missing decision price. | never-guess bar |
| REQ-BOOKS-TCA-12 | TCA notes keep their edit history; an edit adds a version and the original stays readable. | should | partial: notes have an author check (`ti/test_api_tca.py:157`); edit history not confirmed | P41 |
| REQ-BOOKS-TCA-13 | The TCA journal export (`ExportKind` `journal`) carries the portfolio's base-currency columns and the paper or live stage of each order. | should | partial: export exists (`src/app/exports.py:31`); stage column not confirmed | paper vs live bar |

## 3. P&L and returns (PNL)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-PNL-1 | Daily P&L takes the last snapshot per trading date, and a same-day rerun replaces the earlier row. | must | existing: `src/production/pnl.py:119`; `tu/test_pnl.py:137`, `:148` | roadmap 2.5c |
| REQ-BOOKS-PNL-2 | Daily change is left empty when more than 4 calendar days (configurable) separate two rows. | must | existing: `tu/test_pnl.py:104`, `:120`; `tm/test_insights_api.py:365` | src/production/pnl.py docstring |
| REQ-BOOKS-PNL-3 | Returns and drawdown are measured from inception whatever window is shown. | must | existing: `tu/test_pnl.py:46` | src/production/pnl.py |
| REQ-BOOKS-PNL-4 | Period P&L (1d, 1w, 1m, 3m, YTD, 1y, inception) starts at the last value on or before each period start and is empty for a period longer than the history. | must | existing: `src/insights/pnl.py:55`; `tu/test_insights.py:125`, `:139` | roadmap 15.4 |
| REQ-BOOKS-PNL-5 | The dashboard and Insights show the same day change to the last digit. | must | existing: `src/app/insights.py:268-276`; `tm/test_insights_api.py:344` | P44 |
| REQ-BOOKS-PNL-6 | The time-weighted return chains daily sub-period returns with each deposit or withdrawal landing at the start of its day, so a deposit is never profit. | must | existing: `src/insights/returns.py:58`; `tu/test_returns_twr_mwr.py:14`, `:27`, `:39` | https://www.gipsstandards.org/?p=4886 |
| REQ-BOOKS-PNL-7 | The money-weighted return is the XIRR of the start value, the flows and the end value, and is empty when no root exists. | must | existing: `src/insights/returns.py:77`; `tu/test_returns_twr_mwr.py:52`, `:57` | GIPS |
| REQ-BOOKS-PNL-8 | A return for a period shorter than one year is never annualized, so the MWR over a range under 365 days is shown as a plain cumulative rate. | must | new: `src/insights/returns.py:77-104` mwr always annualises (XIRR on days/365). Callers `src/app/insights.py:355` and `src/app/operations.py:254` do not de-annualise, and the console labels it money-weighted per year (`web/src/app/pages/insights/insights.page.html:374`). Gap: Nothing returns a plain cumulative rate for ranges under 365 days. | https://www.cfainstitute.org/insights/professional-learning/refresher-readings/2026/overview-of-the-global-investment-performance-standards, https://spauldinggrp.com/why-dont-we-annualize-returns-of-less-than-one-year/ |
| REQ-BOOKS-PNL-9 | Monthly TWR runs from the last value of the previous month to the month's last value, and a month with one value is empty. | must | existing: `src/insights/returns.py:120` | GIPS |
| REQ-BOOKS-PNL-10 | Every return figure carries the label TWR or MWR, the first and last date it covers, and "annualized" only when it is annualized, on the console, in CSV headers and in MCP results. | should | partial: the API names the fields (`src/app/insights.py:305-311`); no console or export test checks the label and dates. Note: reworded from "in plain words", which was not testable. | https://www.gipsstandards.org/?p=4886 |
| REQ-BOOKS-PNL-11 | A portfolio's return is shown next to a benchmark's return over the same dates. | should | partial: beta against a benchmark exists (`src/api/routers/insights.py:31-37`), a benchmark return line does not | P15 |
| REQ-BOOKS-PNL-12 | A trader can export daily P&L and snapshots as CSV. | must | existing: `src/api/routers/exports.py:78-97` | roadmap 13.12 |
| REQ-BOOKS-PNL-13 | A trader can download a period report (month, quarter, year) for one portfolio with TWR, MWR, net flows, realised and unrealised P&L, fees, dividends and the largest drawdown, as CSV and print-ready page. | should | new | https://www.tradervue.com/site/?p=190, GIPS |
| REQ-BOOKS-PNL-14 | A book with fewer than two snapshots shows "not enough history" for every return and drawdown figure instead of 0%. | must | partial: `mwr` returns None under two points (`src/insights/returns.py:77-82`); the console wording is not tested | never-guess bar |
| REQ-BOOKS-PNL-15 | A day with a missing snapshot (tick skipped, halt, holiday) is never filled by interpolation; the chart shows a gap and the period return spans it. | must | partial: PNL-2 empties the daily change; no chart test for the gap | never-guess bar |
| REQ-BOOKS-PNL-16 | The realised P&L of a period from the journal, from tax (before wash-sale adjustments) and from P&L reports agrees to the cent in base currency for the same book and dates, and a nightly check reports any difference. | must | new | P44 one source of truth |

## 4. Cash flows (CF)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-CF-1 | A trader can record a deposit or withdrawal of more than 0 and at most 1e12 on a simulated book, with a date (default today UTC) and a note of up to 200 characters. | must | existing: `src/app/cash_flows.py:43-49`; `tm/test_cash_flows_api.py:30` | roadmap 20.5 |
| REQ-BOOKS-CF-2 | Recording a flow writes the flow row, a new ledger snapshot with the cash moved and an audit row in one transaction. | must | existing: `src/app/cash_flows.py:137-163` | P41 |
| REQ-BOOKS-CF-3 | The system refuses with a plain 409 a flow dated in the future, dated before the book's latest tick snapshot, a withdrawal larger than the cash, and any flow while a tick runs or the book changed during the check. | must | existing: `src/app/cash_flows.py:100-140`; `tm/test_cash_flows_api.py:58`, `:80` | never-stall bar |
| REQ-BOOKS-CF-4 | A broker book's flows come only from its sync, and recording one by hand is refused. | must | existing: `src/app/cash_flows.py:103-106` | docs/operations.md |
| REQ-BOOKS-CF-5 | A broker flow in another currency is converted to the account currency, and with no rate the TWR, MWR and monthly returns are left out with a note naming the currency. | must | existing: `src/insights/flows.py:115`, `src/app/insights.py:261-265`, `:277-278`; `tu/test_returns_twr_mwr.py:156` | roadmap 19.18 |
| REQ-BOOKS-CF-6 | Dividends, interest and fees stay inside the return and are never counted as external flows. | must | existing: `src/insights/returns.py:6-8`, `src/insights/flows.py:1-5` | GIPS |
| REQ-BOOKS-CF-7 | A trader can correct a mistaken manual flow by recording a reversing entry linked to it, which keeps the original row and writes an audit row. | should | new: the API has list and record only (`src/api/routers/cash_flows.py:26-44`) | P41, append-only state rule |
| REQ-BOOKS-CF-8 | A deposit or withdrawal in a currency other than the portfolio base can be recorded on a simulated book with the rate used stored on the row. | could | new: manual flows assume the base currency (docs/tax.md "Cash is taken as already in the base currency") | roadmap 20.5 |
| REQ-BOOKS-CF-9 | Recording a flow twice from a double click or a retried request (same idempotency key within 10 minutes) writes one flow. | must | partial: The global IdempotencyMiddleware (`src/api/idempotency.py`, `src/api/app.py:151`, 24 h window) replays a POST with the same key, tested generically at `tests/integration/app/test_api_hardening.py:112-118`. The cash-flow button is disabled while busy (`web/src/app/pages/insights/cash-flows.page.ts:177,326`). Gap: The console interceptor makes a fresh key per request (`web/src/app/core/http/interceptors.ts:59`), so two quick separate POSTs still write two flows. No test of a repeated cash-flow POST. | never-stall bar |
| REQ-BOOKS-CF-10 | A flow on a live portfolio (`live_small` or `live_scale`) is refused by hand and comes only from the broker sync, and the refusal names the sync page. | must | partial: broker books refuse manual flows (`src/app/cash_flows.py:103-106`); the message wording is not tested | paper vs live bar |

## 5. Tax (TAX)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-TAX-1 | Realized gains replay fills per ticker with FIFO by default, fees in the buy cost and off the sale proceeds. | must | existing: `src/tax/lots.py:173`; `tu/test_tax_lots.py:28` | docs/tax.md |
| REQ-BOOKS-TAX-2 | With `lot_method = specific`, a sale closes the picked lots first and the rest FIFO. | must | existing: `tu/test_tax_lots.py:53`; `tm/test_tax_api.py:162` | docs/tax.md |
| REQ-BOOKS-TAX-3 | A holding is long term when held more than one year, and a short cover is always short term. | must | existing: `src/tax/lots.py:148`; `tu/test_tax_lots.py:42`, `:66` | docs/tax.md |
| REQ-BOOKS-TAX-4 | US wash sales disallow a loss pro rata to replacement buys within 30 days either side, move the amount into the replacement's cost, and use each replacement share once. | must | existing: `src/tax/lots.py:368`; `tu/test_tax_lots.py:78-137`; `tm/test_tax_api.py:138` | IRS Pub. 550 (cited in docs/tax.md) |
| REQ-BOOKS-TAX-5 | The gains CSV gives one row per lot sold in the year with trade-currency and base-currency amounts, the cost at the purchase day's rate and the proceeds at the sale day's rate, and an empty cell where no rate exists. | must | existing: `src/tax/export.py:110`; `tu/test_tax_export.py:48`, `:58`, `:77` | docs/tax.md |
| REQ-BOOKS-TAX-6 | The dividends CSV gives gross, withholding and net per ex-date in trade and base currency, including dividends from CSV imports. | must | existing: `src/tax/export.py:203`, `src/app/tax.py:651`; `tu/test_tax_export.py:65`; `tm/test_tax_api.py:202` | docs/tax.md |
| REQ-BOOKS-TAX-7 | The open-lots report lists every lot held at the end of a day with cost basis, days held, holding period, the long-term date and the unrealised gain at the latest close on or before the day. | must | existing: `src/tax/lots.py:189`, `src/tax/export.py:152`; `tu/test_tax_open_lots.py:33-134`; `tm/test_tax_api.py:218` | roadmap 13.12 |
| REQ-BOOKS-TAX-8 | Fills after the report day never change the open lots of that day. | must | existing: `tu/test_tax_open_lots.py:45` | P12 |
| REQ-BOOKS-TAX-9 | Option gains count the contract multiplier. | must | existing: `src/app/tax.py:767`; `tm/test_tax_api.py:369` | docs/tax.md |
| REQ-BOOKS-TAX-10 | Before a trade, the system shows the lots a sale closes, the short and long gain, the estimated tax at the trader's rates, the after-tax proceeds and any US wash sale warning, on the ticket and on each waiting draft. | must | existing: `src/tax/preview.py:157`, `:236`; `tu/test_tax_preview.py:31-78`; `tm/test_tax_api.py:332` | roadmap 23.5 |
| REQ-BOOKS-TAX-11 | The year's tax estimate nets gains and losses within each term, then across terms, and matches the gains export in base currency. | must | existing: `src/tax/preview.py:126`; `tu/test_tax_preview.py:85`, `:109`, `:120` | docs/tax.md |
| REQ-BOOKS-TAX-12 | Every tax screen, tax CSV (first comment line or a `note` column) and MCP tax result says it is an estimate and not tax advice. | must | partial: stated in `docs/tax.md:5` and module docstrings; `src/tax/export.py` writes no such line and no console test checks the wording | ESMA guidance cited in agentic-chat requirements (W3-R37) |
| REQ-BOOKS-TAX-13 | On a paper portfolio, the tax card is titled "Tax if this were real". | must | existing: `web/src/app/pages/insights/tax-year-card.ts:20` | paper vs live bar |
| REQ-BOOKS-TAX-14 | While a portfolio trades real money (`live_small` or `live_scale`), its jurisdiction and base currency cannot change. | must | existing: `src/app/tax.py:710-735`; `tm/test_tax_api.py:90` | docs/tax.md |
| REQ-BOOKS-TAX-15 | Changing tax settings or lot picks needs `portfolio.manage`, writes an audit row, and a viewer (also the shell acting as one) cannot write. | must | existing: `src/api/routers/tax.py:74`, `:102`; `tm/test_tax_api.py:60`, `:112`, `:406` | P41 |
| REQ-BOOKS-TAX-16 | A trader can choose jurisdiction `cy` (Cyprus), its own jurisdiction, under which gains on listed securities show as exempt and are not in the tax estimate, with the exemption rule named on screen and a note that a Cypriot adviser confirms which exchanges count. | must | existing: `src/tax/regimes.py` `TaxRegime` cy; `src/core/jurisdictions.py`; `tu/test_tax_regimes.py`; `tm/test_tax_api.py` `test_cyprus_jurisdiction_exempts_gains_and_names_the_rule` | https://assets.kpmg.com/content/dam/kpmg/cy/pdf/2026/cyprus-tax-reform.pdf, owner region (Cyprus, EU); Owner BOOKS1 (2026-12-06) |
| REQ-BOOKS-TAX-17 | Under `cy`, dividends of a Cyprus tax-resident domiciled person show the Special Defence Contribution at the rate for the dividend's year (17% up to 2025, 5% from 2026), and a non-domiciled setting shows none. | must | existing: `src/tax/regimes.py` `dividend_contribution`; `src/app/tax.py` `dividend_year`; `tm/test_tax_api.py` `test_dividend_year_shows_sdc_for_a_domiciled_owner_only` | https://taxnews.ey.com/news/2026-0140-cyprus-enacts-major-tax-reform-legislation; Owner BOOKS1 (2026-12-06) |
| REQ-BOOKS-TAX-18 | Under `cy`, gains on crypto disposals from 2026 show at the flat 8% rate in a separate total. | should | new | https://www.vatupdate.com/2026/04/10/cyprus-implements-dac8-crypto-reporting-rules-first-submission-due-june-2027/ |
| REQ-BOOKS-TAX-19 | Tax rates carry the year they apply to, so a past year's estimate uses that year's rates. | should | existing: `src/tax/settings.py` `TaxRates.years`; `tu/test_tax_regimes.py` `test_rates_carry_the_year_they_apply_to` | https://taxnews.ey.com/news/2026-0140-cyprus-enacts-major-tax-reform-legislation; Owner BOOKS2: yes (2026-12-06) |
| REQ-BOOKS-TAX-20 | The dividends file shows the foreign withholding per source country, so a trader can claim a treaty credit. | should | partial: withholding per row exists, country of the payer does not | https://taxation-customs.ec.europa.eu/taxation/tax-transparency-cooperation/administrative-co-operation-and-mutual-assistance/directive-administrative-cooperation-dac/dac8_en |
| REQ-BOOKS-TAX-21 | UK share matching (same day, 30 days, section 104 pool) applies under `uk`. | could | new: out of scope today (`src/tax/lots.py` docstring, docs/tax.md "EU and UK") | https://www.gov.uk/hmrc-internal-manuals/capital-gains-manual/cg51500 |
| REQ-BOOKS-TAX-22 | A trader can download one yearly tax pack (gains, dividends, open lots at year end, fees, interest) as a ZIP. | could | new | derived from REQ-BOOKS-TAX-5 to 7 |
| REQ-BOOKS-TAX-23 | A tax year whose fills include a ticker with no price or no FX rate on a needed day still produces the file, with the affected rows marked and a count at the top, never a guessed amount. | must | partial: empty cells where no rate exists (`tu/test_tax_export.py:77`); no summary count | never-guess bar |
| REQ-BOOKS-TAX-24 | Changing the lot method or a jurisdiction mid-year shows which past sales the change re-computes before it is saved. | should | new | P41 |
| REQ-BOOKS-TAX-25 | Tax CSVs neutralise spreadsheet formulas in every text cell (leading `=`, `+`, `-`, `@`). | must | new: `src/tax/export.py:235-242` to_csv writes cells with csv.DictWriter and no guard, and `src/app/tax.py:43` imports this writer. The guard in `src/app/exports.py:36-48` is not used. Gap: Tax CSVs do not neutralise formulas. No test. | OWASP CSV injection |
| REQ-BOOKS-TAX-26 | Under `cy` each portfolio records whether its owner is domiciled or non-domiciled for the Special Defence Contribution, the owner's own portfolios are non-domiciled (dividends exempt from SDC), and a change of the setting is audited and re-computes the year's dividend view. | must | existing: `src/store/migrations_sqlite/086_cyprus_tax_and_journal_days.sql` `domicile`; `tm/test_tax_api.py` `test_dividend_year_shows_sdc_for_a_domiciled_owner_only` | Owner BOOKS1 (2026-12-06) |

## 6. FX and base currency (FX)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-FX-1 | Each portfolio has a base currency, and values, P&L, TCA and tax files show base amounts beside the trade-currency amounts. | must | existing: docs/tax.md "What is converted"; `tu/test_fx_rates.py:107` | roadmap 20.5 |
| REQ-BOOKS-FX-2 | A conversion takes the latest rate on or before the day, the inverse pair, or a cross through USD, and never a rate dated after the day. | must | existing: `tu/test_fx_rates.py:33`, `:40`, `:44`, `:48` | P12 |
| REQ-BOOKS-FX-3 | A missing rate is never guessed: the amount stays unconverted, the base total is empty and `fx_missing` names the currency. | must | existing: `tu/test_fx_rates.py:61`; `src/app/insights.py:255-260` | docs/tax.md |
| REQ-BOOKS-FX-4 | London pence (GBX), Johannesburg cents and Tel Aviv agorot are read as their major currency divided by 100. | must | existing: `src/fx/rates.py:12-16`, `:33`; `tu/test_fx_rates.py:54` | roadmap 19.18 |
| REQ-BOOKS-FX-5 | A trader can see the rate Stonks would use for a pair on a day. | must | existing: `GET /api/fx/rate`; `tm/test_tax_api.py:251`; MCP `get_fx_rate` (`src/mcp/tools/tax.py:69`) | docs/tax.md |
| REQ-BOOKS-FX-6 | The daily FX job loads the pairs every portfolio's base and holdings need, and a missing pair raises one health warning. | should | partial: `stonks ingest fx --pairs` is manual; no derived pair list or health check found | never-guess bar |
| REQ-BOOKS-FX-7 | FX rates are stored in vendor-neutral columns (base, quote, day, rate, source) so a second FX source can fill the same table. | must | existing: `src/store/migrations_duckdb/019_fx_rates.sql` | CLAUDE.md vendor-agnostic rule |
| REQ-BOOKS-FX-8 | A stored rate that changes after a vendor revision keeps its earlier value for past reads, so a past tax file or P&L never shifts silently. | should | new: `fx_rates` (DuckDB 019) has no `_versions` twin | P12 |
| REQ-BOOKS-FX-9 | A rate older than 5 business days at the day of use is shown with its date and marked stale on the figure it converts. | should | new | never-guess bar |

## 7. Insights and behaviour (INS)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-INS-1 | Insights show allocation by asset class, sector, currency and ticker, with cash as its own slice, and weights empty when the total is zero. | must | existing: `src/insights/allocation.py`; `tu/test_insights.py:58-86` | roadmap 15.4 |
| REQ-BOOKS-INS-2 | Insights show gross and net exposure, beta against a benchmark (default SPY.US), and a missing benchmark becomes a note, not an error. | must | existing: `tu/test_insights.py:94-113`; `tm/test_insights_api.py:67` | never-crash bar |
| REQ-BOOKS-INS-3 | Risk shows volatility, max and current drawdown, 95% VaR and ES from the value history, and the same from holdings' returns for a book with little history. | must | existing: `src/insights/risk.py`; `tu/test_insights.py:153` | P29 |
| REQ-BOOKS-INS-4 | A synced account's holdings with no matching ticker still count in value, are listed as not covered, and get no risk figures or signals. | must | existing: `src/app/insights.py:279-283`; `tm/test_insights_api.py:75` | never-crash bar |
| REQ-BOOKS-INS-5 | Strategy agreement shows, per holding, each active strategy's latest view and why, and a strategy never scores an asset class it does not trade. | must | existing: `src/insights/agreement.py`; `tm/test_insights_api.py:108` | P37 |
| REQ-BOOKS-INS-6 | The behaviour report on manual and synced trades shows win rate and P&L by holding time and weekday, the disposition effect, overtrading days, revenge trades and what trading against the strategies cost. | must | existing: `src/insights/behaviour.py:223`; `tu/test_insights_behaviour.py:36-102`; `tm/test_insights_api.py:242` | roadmap 23.5 |
| REQ-BOOKS-INS-7 | The behaviour report judges each entry against the strategies that were active on the entry day, not the ones active now. | must | partial: `_stance_at_entry` joins on `st.status = 'active'` today (`src/app/insights.py:533`), so a strategy retired since drops out of past stances | P12 |
| REQ-BOOKS-INS-8 | Admins see allocation and exposure summed over every active book with no tickers and no per-person numbers, and nobody else can. | must | existing: `src/app/insights.py:562-564`; `tm/test_insights_api.py:140`; `te/test_journeys_insights.py:128` | accounts policy (admin totals only) |
| REQ-BOOKS-INS-9 | Another person's insights, agreement, behaviour and look-through read as 404, admins included. | must | existing: `tm/test_insights_api.py:134` | docs/security.md |
| REQ-BOOKS-INS-10 | An empty portfolio shows an empty state with the next step, not an error. | must | existing: `tm/test_insights_api.py:119` | never-crash bar |
| REQ-BOOKS-INS-11 | A viewer sees Insights for portfolios shared with them read only, with every write button (settings, flows, lot picks) hidden, and the server refuses the write if called. | must | partial: server refuses (`tm/test_tax_api.py:60`); hidden buttons not tested per page | roles |
| REQ-BOOKS-INS-12 | Each Insights panel loads on its own, so a slow behaviour report or look-through never blocks allocation, P&L or risk. | must | partial: Separate resources in `web/src/app/pages/insights/look-through.ts:226`, `web/src/app/pages/insights/behaviour.page.ts:393`, `web/src/app/pages/insights/insights.page.ts:155-172`, `web/src/app/pages/insights/risk.page.ts:101-121`. Gap: Allocation, P&L and risk on the overview come from one insights call. No test that a slow panel leaves the others rendering. | never-stall bar |
| REQ-BOOKS-INS-13 | The behaviour report says how many trades it is based on and shows no rate for a group of fewer than 5 trades. | should | new | never-guess bar |

## 8. Fund look-through (LT)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-LT-1 | `stonks ingest funds` stores each fund's holdings list with weights as fractions and ISO country codes, and a fund with no list fails alone while the run goes on. | must | existing: docs/look-through.md; `tu/test_look_through.py:107` | CLAUDE.md soft-fail rule |
| REQ-BOOKS-LT-2 | A read on a day takes, per fund, the newest list Stonks had by the end of that day, and a revised or removed holding shows only from the time Stonks stored the change. | must | existing: `fund_holdings_versions` (DuckDB 025), `src/app/insights.py:334-346` | P12 |
| REQ-BOOKS-LT-3 | The "Inside your funds" panel shows single names, sectors and countries split into direct and through-fund parts, with list gaps shown as "Not in the fund lists". | must | existing: `src/insights/lookthrough.py:37`; `tu/test_look_through.py:49`, `:61`; `tm/test_insights_api.py:160` | docs/look-through.md |
| REQ-BOOKS-LT-4 | A fund with no list stays whole and is named, so the panel matches the plain allocation. | must | existing: `tu/test_look_through.py:80`; `tm/test_insights_api.py:208` | docs/look-through.md |
| REQ-BOOKS-LT-5 | A fund list that sums above 100% never pushes the look-through above the book's value. | must | existing: `tu/test_look_through.py:148` | never-guess bar |
| REQ-BOOKS-LT-6 | The sector cap can count fund holdings (off by default) and only ever tightens. | must | existing: `tu/test_sector_cap_look_through.py:37-90` | P28 |
| REQ-BOOKS-LT-7 | The panel shows the as-of date of each fund's list, and a list older than 120 days is marked stale. | should | partial: `LookThroughView.as_of` is the read day (`src/app/insights.py:387`), not each list's date | P12, never-guess bar |
| REQ-BOOKS-LT-8 | Fund lists refresh on a schedule for every fund held in any portfolio. | should | new: ingest is by named tickers only | derived |
| REQ-BOOKS-LT-9 | A fund held through a synced account with no matching ticker is listed as "not looked through" with its value, never dropped. | must | partial: INS-4 covers value; the look-through panel case is not tested | never-crash bar |

## 9. CSV statement imports (IMP)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-IMP-1 | A trader can preview a CSV import that writes nothing and shows each row as new, duplicate or skipped with the reason, and the mapping used. | must | existing: `src/app/statement_imports.py:258-276`; `tm/test_statement_imports_api.py:31` | roadmap 23.17 |
| REQ-BOOKS-IMP-2 | Each row gets a stable id from its meaning plus its repeat count in the file, so the same file imported twice changes nothing and two identical fills stay two. | must | existing: `src/connections/statement_csv.py:1-14`; `tu/test_statement_csv.py:58` | `src/connections/statement_csv.py` docstring |
| REQ-BOOKS-IMP-3 | Undo of an import deletes exactly the rows it added, rebuilds the holdings, writes an audit row and cannot run twice. | must | existing: `src/app/statement_imports.py:424-441`; `tm/test_statement_imports_api.py:31` | P41 |
| REQ-BOOKS-IMP-4 | A CSV over 5,000,000 characters or 20,000 rows, with unknown columns, or that cannot be read is refused with a plain message. | must | existing: `src/app/statement_imports.py:73`, `src/connections/statement_csv.py:33`; `tu/test_statement_csv.py:75`, `:89`; `tm/test_statement_imports_api.py:105` | never-crash bar |
| REQ-BOOKS-IMP-5 | DEGIRO Transactions, Account statement and Portfolio exports need no mapping in any language DEGIRO writes, and map instruments to tickers by ISIN. | must | existing: `src/connections/statement_presets/degiro.py`; `tm/test_degiro_imports_api.py:59`, `:137`; `te/test_journeys_comforts.py:116` | brokers public API only memory, PRODUCT.md |
| REQ-BOOKS-IMP-6 | Imports are private to the person, and preview, import and undo need `portfolio.manage`. | must | existing: `tm/test_statement_imports_api.py:87` | docs/security.md |
| REQ-BOOKS-IMP-7 | Imported rows land in the same vendor-neutral `broker_activities` kinds (trade, dividend, interest, fee, deposit, withdrawal, split, other) a broker sync fills. | must | existing: `src/connections/base.py:52-54` | CLAUDE.md vendor-agnostic rule |
| REQ-BOOKS-IMP-8 | An imported portfolio says plainly that it has no trading account and cannot trade. | must | existing: `tm/test_degiro_imports_api.py:211` | paper vs live bar |
| REQ-BOOKS-IMP-9 | Decimal commas and the common date formats are read without a mapping. | must | existing: `src/connections/statement_csv.py:35`; `tu/test_statement_csv.py:95` | EU users |
| REQ-BOOKS-IMP-10 | A new broker preset is one new module in `statement_presets/`, found at start. | must | existing: `src/connections/statement_presets/registry.py`; `tu/test_statement_presets.py:19` | P43 |
| REQ-BOOKS-IMP-11 | A trader can save a column mapping under a name and reuse it for the next file of the same broker. | should | new | https://www.tradervue.com/site/?p=190 |
| REQ-BOOKS-IMP-12 | Presets exist for the IBKR Activity Statement CSV and the eToro account statement, so history from before a broker connection existed can be loaded, and rows that a later sync also brings are matched, not doubled. | should | existing: `src/connections/statement_presets/ibkr_activity.py`, `src/connections/statement_presets/etoro.py`, `src/connections/activity_match.py`; `tu/test_ibkr_etoro_presets.py`; `tm/test_ibkr_etoro_imports_api.py` | PRODUCT.md (brokers); Owner BOOKS3: IBKR Activity CSV and eToro next (2026-12-06) |
| REQ-BOOKS-IMP-13 | An import whose rows overlap an existing broker sync of the same account warns before commit and imports only rows the sync does not hold. | must | existing: `src/app/statement_imports.py:270` (the preview reads synced keys), `src/app/statement_imports.py:327-331` (commit skips synced activity keys), `src/app/statement_imports.py:740` (row marked duplicate). Test: `tests/integration/app/multiuser/test_ibkr_etoro_imports_api.py:42-65` (a synced trade shows as a duplicate in the preview and rows_duplicate is 1 on commit). The warning is the preview's duplicate count. | P44, never double count |
| REQ-BOOKS-IMP-14 | An instrument whose ISIN or symbol maps to no ticker is kept as an uncovered holding with its value, listed in the preview, and can be mapped by hand later without re-importing. | must | partial: preview shows skipped rows with a reason (`src/app/statement_imports.py:258-276`); later mapping does not exist | never-guess bar |
| REQ-BOOKS-IMP-15 | The uploaded file is not kept after commit or cancel; only the parsed rows and a SHA-256 of the file are stored. | must | partial: The statement_imports table (`src/store/migrations_sqlite/051_smaller_comforts.sql:207-222`) has no content column. Content is used only in memory (`src/app/statement_imports.py:460-475`). Gap: No SHA-256 of the file is stored. No test and no doc stating retention. | privacy |
| REQ-BOOKS-IMP-16 | Undo is refused, with the reason, when a later import, a lot pick or a journal review depends on the rows, unless the trader confirms the named effects. | should | new: undo is unconditional today (`src/app/statement_imports.py:424-441`) | P41 |
| REQ-BOOKS-IMP-17 | An import of 20,000 rows previews in at most 10 s and commits in at most 30 s on the reference PC, with a progress state and no request timeout. | should | new: no timing test | never-stall bar; Owner PERF: accepted on the owner's home PC, the benchmark warns and does not block (2026-12-06) |

## 10. Cross-cutting rules applied to BOOKS (X)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-X-1 | Every books page (Journal, Insights, Risk, Cash flows, Behaviour, Tax, Import) shows the portfolio's PAPER, BROKER PAPER, LIVE or READ ONLY stamp next to its title. | must | partial: `app-mode-stamp` (`web/src/app/shared/ui/mode-stamp.ts`) is in the portfolio picker and Today, but none of `web/src/app/pages/journal/*`, `insights/*` uses it | DESIGN.md (brass means real money), console identity memory |
| REQ-BOOKS-X-2 | Every books page (Journal tabs, Insights, Risk, Behaviour, Look-through, Cash flows, Tax, Import) passes axe with no new violations at 1280x800 and at 375px phone width. | must | partial: `te/test_accessibility.py:56-97` covers `/journal`, `/journal?tab=costs`, `/insights/cash-flows` and `/insights/tax` only; Insights overview, Behaviour, Look-through and the Import flow are not in the list. Note: the draft marked this existing. | mobile-first memory, WCAG 2.2 AA |
| REQ-BOOKS-X-3 | On a 375px screen, books tables stack into cards with the money figure first and tap targets of at least 44px. | must | partial: covered by the shared table style; not asserted per page | mobile-first memory |
| REQ-BOOKS-X-4 | Every books read returns within 2 s for a book of 5,000 fills, or shows a loading state that never blocks the rest of the page. | must | partial: Each panel has its own LoadingState (`web/src/app/pages/journal/journal-calendar.ts:13`, `web/src/app/pages/journal/journal-results.ts:15`, `web/src/app/pages/insights/look-through.ts:226`). Gap: No 2 s budget test with 5,000 fills for journal, tax or behaviour reads. | never-stall bar (P49); Owner PERF: accepted on the owner's home PC, the benchmark warns and does not block (2026-12-06) |
| REQ-BOOKS-X-5 | A books read that fails shows a plain error with Retry, and other panels of the page still render. | must | partial: `app-error-state` on Tax (`web/src/app/pages/insights/tax.page.ts:102`); not checked on every panel | never-crash bar |
| REQ-BOOKS-X-6 | Reads need `data.read` and only see the caller's own portfolios; another person's portfolio, trade, order or import reads as 404. | must | existing: `ti/test_api_portfolio_scope.py`, `ti/test_api_journal.py:110`, `tm/test_tax_api.py:112` | accounts policy |
| REQ-BOOKS-X-7 | Writes (reviews, playbooks, notes, flows, tax settings, lot picks, imports) need `portfolio.manage`, so a viewer can read but never write. | must | existing: `src/api/routers/journal.py:104`, `tax.py:74`, `tca.py:91`, `cash_flows.py:44`, `statement_imports.py:63` | roles |
| REQ-BOOKS-X-8 | Every books write writes an `audit_log` row with the actor, the portfolio, the object id and the old and new values. | must | partial: cash flows, tax and imports audit (`src/app/cash_flows.py:154`); journal annotations and playbooks write none: `JournalService.annotate` (`src/app/journal.py:493-532`) only stores `updated_by` and upserts in place (`src/journal/store.py` `ON CONFLICT ... DO UPDATE`). | P41 |
| REQ-BOOKS-X-9 | MCP tools for books are read-only, except journal notes, which follow the same permission as the API. | must | existing: `src/mcp/tools/{journal,tax,insights,cash_flows}.py`; `src/mcp/tools/tca.py:79-86` | assistant never places orders |
| REQ-BOOKS-X-10 | Privacy mode hides every money amount on books pages (tables, cards, charts, tooltips, axis labels, the P&L calendar) while percentages and R stay, and the setting holds across reloads. | must | partial: the global `PrivacyService` and money formatter exist (`web/src/app/core/privacy/privacy.service.ts`, `web/src/app/core/format/format.ts:48`); no test checks the books pages, the calendar cells or chart axes. Note: the draft cited only the roadmap as evidence for "existing". | roadmap 23.17 |
| REQ-BOOKS-X-11 | Paper and live results are never summed together in one figure unless the view says so in its title; admin totals show paper and live separately, each converted to EUR. | must | existing: `src/app/portfolio.py` `split_totals`; `ti/test_api_portfolio_scope.py` `test_admin_totals_are_in_eur_with_paper_and_live_apart` | paper vs live bar; Owner BOOKS6, ACCT7 (2026-12-06) |
| REQ-BOOKS-X-12 | Every books figure that depends on a price, rate or fund list shows the date of that input (see LT-7 for fund lists). | should | partial: insights show `returns_as_of` and `taken_at` (`src/app/insights.py:286-301`); journal and tax pages do not. Note: LT-7 is the fund-list case of this rule, kept separate for its 120-day limit. | P12 |
| REQ-BOOKS-X-13 | Tables and columns in this area use domain names and never vendor names or JSON shapes. | must | existing: `portfolio_cash_flows`, `broker_activities`, `fund_holdings`, `fx_rates` | CLAUDE.md vendor-agnostic rule |
| REQ-BOOKS-X-14 | A CSV export cut by the 100,000-row cap says so in the file name and on screen, and names the date range it holds. | must | partial: the cap keeps the newest rows (`src/app/exports.py:34`, `:202`); the cut is not announced | never-guess bar |

## 11. Roles and first-time user (ROLE)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-ROLE-1 | A first-time user with no portfolio who opens any books page sees one empty state that explains the page in one sentence and links to creating a portfolio or importing a CSV. | must | partial: `tm/test_insights_api.py:119` covers an empty portfolio, not a user with none | never-crash bar |
| REQ-BOOKS-ROLE-2 | A viewer can open every books read page and export, and sees no write control (review editor, playbook editor, TCA note, flow form, tax settings, lot pick, import). | must | partial: server side by X-7; console hiding not tested per page | roles |
| REQ-BOOKS-ROLE-3 | An admin sees only their own books plus the totals of INS-8, and a direct URL to another person's journal, tax file or import returns 404. | must | existing: `tm/test_insights_api.py:134`; `ti/test_api_tca.py:119` | accounts policy |
| REQ-BOOKS-ROLE-4 | A disabled user's books stay stored and readable by that user after re-enable, and their exports and MCP tokens stop working while disabled. | must | partial: Tokens stop when the user is disabled (`tests/integration/auth/test_auth_edges.py:73`) and sessions end (`tests/integration/auth/test_auth_edges.py:64`). Gap: No test that books stay readable after re-enable, or that books exports and MCP refuse a disabled user. | docs/security.md |
| REQ-BOOKS-ROLE-5 | The assistant acting for a user sees the same books scope as that user and cannot write reviews, flows, tax settings or imports. | must | partial: MCP books tools are read only except TCA notes (X-9); a test per tool for scope is not confirmed | assistant rules |

## 12. Page states (ST)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-ST-1 | Every books panel shows a skeleton within 100 ms and its content or an error within the X-4 budget, never a blank area. | must | partial: LoadingState skeleton rows on panels (for example `web/src/app/pages/journal/journal-trade.page.ts:99`, 5 rows). Gap: No 100 ms timing test and no X-4 budget. | never-stall bar |
| REQ-BOOKS-ST-2 | A partial result (some legs, flows or holdings left out for a missing rate, price, bar or ticker) shows the figure with a "partial" marker and the count and reason of what is left out. | must | partial: journal calendar and insights count left-out items (`src/app/journal.py:596-600`, `src/app/insights.py:255-265`); tax, TCA and look-through do not use one marker | never-guess bar |
| REQ-BOOKS-ST-3 | A stale input (last tick older than one trading day, price or FX rate older than its limit, fund list older than 120 days) shows "as of <date>" in a warning tone on the figure it feeds. | must | partial: insights show dates (X-12); no stale tone anywhere in books | P12 |
| REQ-BOOKS-ST-4 | After a write (review saved, flow recorded, settings changed, import committed or undone) the page shows a success line and refreshes every figure the write affects without a reload. | must | partial: Success toast plus reload in `web/src/app/pages/insights/cash-flows.page.ts:372-381` (spec `web/src/app/pages/insights/cash-flows.page.spec.ts:123`), `web/src/app/pages/insights/tax.page.ts:569-570`, `web/src/app/pages/journal/journal-playbooks.ts:151-152`. Gap: Tax settings reload only settings, not dependent figures. Review save, import commit and undo are not checked. No end-to-end test. | never-stall bar |
| REQ-BOOKS-ST-5 | A write that fails keeps the user's typed input (review text, flow form, mapping) and shows the server's plain message beside the control. | must | partial: `web/src/app/pages/insights/cash-flows.page.ts:376-385` clears the inputs only on success. The catch relies on the error interceptor toast. Gap: The server message shows as a toast, not beside the control. The review, mapping and tax forms are not checked. No test. | never-crash bar |

## 13. Failure modes and recovery (FAIL)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-FAIL-1 | A books read while the lake is locked by another writer or a backfill returns the last good answer marked stale, or a plain "busy, retry in a moment" with Retry, never a 500. | must | new: books reads open the lake read only; behaviour under the DuckDB single-writer lock is not tested | CLAUDE.md DuckDB limits |
| REQ-BOOKS-FAIL-2 | A broker sync that fails midway leaves no half-written `broker_activities` batch, so tax, journal and insights never see half a day. | must | partial: `src/connections/service.py:637-660` (_apply writes accounts, portfolios and activities in one state transaction after the fetch completes). Gap: No test that a failure midway leaves no partial broker_activities batch. | P44 |
| REQ-BOOKS-FAIL-3 | After a restore from backup, the journal, tax files and P&L for any past date match those made before the backup, byte for byte for CSVs. | should | new | docs/operations.md backup |
| REQ-BOOKS-FAIL-4 | A cash-flow write refused for a concurrent tick (CF-3) tells the user when to retry and needs no manual clean-up. | must | partial: 409 exists (`tm/test_cash_flows_api.py:80`); retry hint not tested | never-stall bar |
| REQ-BOOKS-FAIL-5 | A crash during an import commit leaves either all rows or none, and the import shows as failed with a Retry that is safe to run. | must | partial: one transaction per commit is implied by `src/app/statement_imports.py`; no crash test | P41 |

## 14. Limits and quotas (LIM)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-LIM-1 | Each person has at most 200 playbooks and 500 distinct tags and mistakes per portfolio, and the limit is named in the refusal. | should | new: per-trade caps exist (JRN-8), totals do not | abuse guard |
| REQ-BOOKS-LIM-2 | A person can run at most 3 imports and 10 exports at a time, and a further request gets a plain 429 with a wait time. | should | new: no rate limit found on books routers | never-stall bar |
| REQ-BOOKS-LIM-3 | List endpoints page at 500 rows at most, and a request for more is clamped, not refused. | must | partial: journal and TCA take `PageDep` (`src/api/routers/journal.py:85`, `tca.py:75`); cash flows and imports not confirmed | performance |
| REQ-BOOKS-LIM-4 | A journal review image (JRN-19) over 5 MB or not PNG or JPEG is refused before upload completes. | could | new | JRN-19 |

## 15. Audit and history (AUD)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-AUD-1 | A trader can see, per portfolio, a books history page listing every flow, correction, tax setting change, lot pick, import and undo with actor, time and before and after values. | should | partial: rows exist in `audit_log` for flows, tax and imports (X-8); no per-portfolio page | P41 |
| REQ-BOOKS-AUD-2 | Audit rows of the books area are never updated or deleted, including by import undo. | must | existing: `src/store/migrations_sqlite/010_accounts.sql:136-147` (triggers audit_log_no_update and audit_log_no_delete refuse every UPDATE and DELETE, including from import undo). Test: `tests/integration/accounts/test_migration.py:273-283`. No undo-specific test, but the trigger blocks any delete. | append-only state rule |
| REQ-BOOKS-AUD-3 | Any past tax file can be rebuilt as it was first made, from the stored fills, rates and settings known at that time, and the file states the settings it used. | should | new: tax settings are current only; rates carry no versions (FX-8) | P12 |

## 16. Security and privacy (SEC)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-SEC-1 | Review text, playbook text, notes and import mappings are rendered as text only, so HTML or script in them never runs. | must | partial: Angular escapes by default; no test with a script payload in a review | OWASP XSS |
| REQ-BOOKS-SEC-2 | Logs never hold review text, flow notes, CSV contents, ISINs with amounts or tax figures, only ids and counts. | must | partial: The only books log line is `src/app/statement_imports.py:312` (import id, rows, preset). No logging in `src/app/cash_flows.py`, `src/app/journal.py` or tax. Gap: No test or check guards against content in logs. | privacy |
| REQ-BOOKS-SEC-3 | Exports and tax files are served with `Cache-Control: no-store` and only to the owner's session or token. | must | partial: Cache-Control no-store on `src/api/routers/tax.py:59`, `src/api/routers/exports.py:37` and `src/api/routers/journal.py:237` (private, no-store). Owner scope through PortfolioIdDep. Gap: No test asserts the header on export or tax responses. | docs/security.md |
| REQ-BOOKS-SEC-4 | Deleting a user (by admin with a reason) removes or anonymises their journal reviews, playbooks, notes, imports and flows, and keeps audit rows with the actor replaced by a stable pseudonym. | must | existing: the journal hook (`src/stonks/accounts/hooks/journal.py`) deletes playbooks, trade notes, labels, day plans and reviews and review images and nulls cash-flow notes. The imports hook deletes statement imports and their lines. Admin delete needs a reason (DELETE /api/auth/users/{user_id}?reason=, `src/stonks/api/routers/auth.py`, `SignupService.delete_account` in `src/stonks/signup/service.py`, `stonks users delete --reason`, the console asks for it in `web/src/app/pages/admin-users/signups-view.ts`). The reason is kept in the account.deleted audit row under the pseudonymous id. Tests: `tests/integration/signup/test_account_hooks.py::test_deletion_erases_reviews_playbooks_imports_and_flow_notes`, `tests/integration/app/test_api_signup.py::test_an_admin_deletes_an_account_only_with_a_reason`, `web/src/app/pages/admin-users/signups-view.spec.ts`. | GDPR art. 17, owner in the EU; Intent review (user deletion is must, REQ-ACCT-ID-12) (was should) |
| REQ-BOOKS-SEC-5 | A user can download all their books data (trades, reviews, flows, imports, tax settings) in one archive. | should | new | GDPR art. 20 |

## 17. Phone and performance (PERF)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-PERF-1 | On a 375px screen, the P&L calendar shows one month with tappable days of at least 44px, and a day opens its trades in a sheet. | must | partial: `web/src/app/pages/journal/journal-calendar.ts` shows one month with 44 px day cells (:224-225), and a day click opens the day note (:65-70). Gap: A day does not open its trades in a sheet. No phone-width test. | mobile-first memory |
| REQ-BOOKS-PERF-2 | The journal trade review form is usable on a phone: the review field grows, tags pick from a list, and save stays visible above the keyboard. | must | partial: The review form exists (`web/src/app/pages/journal/journal-trade.page.ts:190-258`, a textarea and free-text tags). Gap: No growing field, no tag picker list, no sticky save above the keyboard and no phone test. | mobile-first memory |
| REQ-BOOKS-PERF-3 | A journal, tax or behaviour read for a book of 50,000 fills returns within 5 s on the reference PC, and the server caches the built ledger until the next fill, flow or import for that book. | should | new: `JournalService._book` rebuilds the whole ledger per request (`src/app/journal.py:577`) | never-stall bar; Owner PERF: accepted on the owner's home PC, the benchmark warns and does not block (2026-12-06) |
| REQ-BOOKS-PERF-4 | Books reads never block the production tick or the backfill, measured as no tick taking more than 10% longer while a 50,000-fill journal read runs. | must | new | docs/operations.md |

## 18. Interactions with other areas (INT)

| ID | Requirement | Priority | Status | Source |
|---|---|---|---|---|
| REQ-BOOKS-INT-1 | A live stage change of a portfolio (paper to live) starts new P&L, TWR and journal series, and the paper history before it stays viewable, labelled paper, so paper results never read as live results. | must | existing: `src/insights/series.py`; `tu/test_return_series.py`; `tm/test_insights_api.py` `test_a_move_to_real_money_starts_a_new_return_series`; `ti/test_api_journal.py` `test_trades_carry_their_return_series` | paper vs live bar, `live_stage_changes`; Owner BOOKS8 (2026-12-06) |
| REQ-BOOKS-INT-2 | A strategy retired or shadowed after a trade keeps its name and sleeve on that trade in the journal and TCA. | must | existing: the sleeve comes from the opening order's `strategy_id`, which a status change never rewrites. `tm/test_journal_outside_trades_api.py` `test_a_retired_strategy_keeps_its_name_and_sleeve` (journal leg and TCA journal) | P12 |
| REQ-BOOKS-INT-3 | Halts, kill switch and circuit breaker exits are named as the exit trigger "risk rule" or "halt" in the journal, never "by hand". | should | partial: exit triggers exist (JRN-5); halt exits not tested | P41 |
| REQ-BOOKS-INT-4 | Corporate actions applied after a tax year closed do not change that year's file unless the trader rebuilds it, and the rebuild names the action. | should | new | P12, P13 |
| REQ-BOOKS-INT-5 | Price alerts, Telegram and web push never include money amounts from books when the user's privacy mode is on. | should | new | roadmap 23.17 privacy mode |
| REQ-BOOKS-INT-6 | Manual orders placed through the ticket (orders area) appear in the journal as sleeve `manual` within one minute of the fill. | must | existing: the journal is built from the fills on every read (`JournalService._book`, `src/app/journal.py`), so the next read after the fill has it. `tm/test_journal_outside_trades_api.py` `test_a_manual_order_from_the_ticket_is_in_the_journal_at_once` | docs/journal.md |

## Conflicts resolved

- Two "journals". `stonks tca journal` (order decisions and costs, P42) and the round-trip journal (`/journal`) share a name. Resolved: TCA owns per-order cost rows (TCA section), the round-trip journal owns trades (JRN section). The console already puts costs under Journal's Costs tab (`web/src/app/app.routes.ts:78`).
- MWR annualizing. The code annualizes every MWR (`tu/test_returns_twr_mwr.py:52` asserts it). GIPS says not to annualize under a year. Resolved in favour of GIPS (REQ-BOOKS-PNL-8); that test changes for ranges under 365 days.
- Behaviour report and P12. The stance uses strategies active now. Resolved: use strategies active at entry (REQ-BOOKS-INS-7), since a retired strategy's past view is still the view the trader went against.
- Journal versus tax sources. Tax and behaviour read imported and synced trades, the journal does not. Resolved: one source of truth (P44), the journal reads them too (REQ-BOOKS-JRN-14). The journal and the behaviour report share `connections/outside_trades.py`, and tax uses its id space.
- Admin totals versus paper and live clarity. Totals sum all books. Resolved: keep the totals, split them by paper and live (REQ-BOOKS-X-11).
- Draft status corrections from the completeness review: X-2 (a11y covers four of eight pages) and X-10 (privacy cited only the roadmap) moved from existing to partial; JRN-21 understated the built filters; PNL-10 was reworded to be testable.
- Duplicates checked: X-12 and LT-7 overlap on purpose (LT-7 sets the fund-list limit); ST-2 generalises JRN-12, CF-5 and FX-3, which stay as the area-specific cases.
- Journal history versus P41. Reviews are overwritten in place today. Resolved: keep the current row as the read model and add versions (JRN-22) plus audit rows (X-8).
- P49. "Never crash, never stall" is P49 in `docs/principles.md` (PR #101), the bar for REQ-BOOKS-X-4 and REQ-BOOKS-X-5.

## Out of scope

- Filing a tax return or giving tax advice. Files are estimates to hand to an accountant.
- Social sharing of trades or a trader community (Tradervue sharing): every book stays private to its owner.
- GIPS composites, firm-level compliance and verification: Stonks reports per portfolio, not as an asset manager.
- Trade replay at tick speed and a market simulator (TraderSync Elite).
- An AI coach that suggests trades from the journal; any flag stays a statement of fact (assistant rules).
- Scraping broker sites for statements (brokers public API only).
- DAC8 reporting itself: that duty falls on the crypto service provider, not on Stonks.


## Sources (external)

- GIPS overview, CFA Institute 2026: https://www.cfainstitute.org/insights/professional-learning/refresher-readings/2026/overview-of-the-global-investment-performance-standards
- GIPS Q&A on large cash flows: https://www.gipsstandards.org/?p=4886
- Why returns under a year are not annualized: https://spauldinggrp.com/why-dont-we-annualize-returns-of-less-than-one-year/
- Cyprus tax reform, EY 2026-01-07: https://taxnews.ey.com/news/2026-0140-cyprus-enacts-major-tax-reform-legislation
- Cyprus tax reform, KPMG: https://assets.kpmg.com/content/dam/kpmg/cy/pdf/2026/cyprus-tax-reform.pdf
- Cyprus DAC8 and 8% crypto tax: https://www.vatupdate.com/2026/04/10/cyprus-implements-dac8-crypto-reporting-rules-first-submission-due-june-2027/
- EU DAC8: https://taxation-customs.ec.europa.eu/taxation/tax-transparency-cooperation/administrative-co-operation-and-mutual-assistance/directive-administrative-cooperation-dac/dac8_en
- Tradervue, what a journal is: https://www.tradervue.com/site/?p=190
- Tradervue review: https://www.stockbrokers.com/review/tools/tradervue
- TraderSync app listing: https://play.google.com/store/apps/details?id=com.tradersync
- TraderSync review: https://www.luxalgo.com/blog/tradersync-trade-journal-review/
