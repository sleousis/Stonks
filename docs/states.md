# State inventory

Every page of the console and what it shows in each state (REQ-UX-STATE-1).
A quoted sentence is the name of the test that proves the state, in the
page's own spec file (`web/src/app/pages/<page>.spec.ts`). A file name
alone means the tests are there. Words without
quotes say why the state cannot happen there. **No test yet** marks a gap.

`tests/unit/test_state_inventory.py` fails when a page has no row, when a row
names a test that is gone, or when the number of gaps grows.

## States every page shares

These five are the same on every page, so one test runs them against every
address in the table: `web/src/app/page-states.spec.ts`.

| State | What a page shows |
| --- | --- |
| Loading | Its title at once, and the board rows waiting for their figures (`app-loading-state`) |
| Slow | After 15 seconds, one line saying it takes longer than usual, and after 60 seconds the error state (`shared/ui/states.spec.ts`) |
| Error | What could not be loaded, in words, with Try again. The title stays |
| No access | The server's refusal in words. A page a role may not open leads to the no access page (`app.routes.spec.ts`, `tests/e2e/test_journeys_roles.py`) |
| Offline | The same place says Stonks cannot be reached, and the shell keeps its offline bar (`tests/e2e/test_journeys_resilience.py`) |

## States of each page

| Address | Page | First use, empty | Partial, stale | Success |
| --- | --- | --- | --- | --- |
| `/admin/audit` | `admin-audit/admin-audit.page` | **No test yet** | The log is read whole or not at all | "lists recorded actions with the person and the object" |
| `/admin/users` | `admin-users/admin-users.page` | "REQ-ACCT-UX-11: people load, fail with a retry, and say what to do when empty" | "still lists people when the checks cannot be read" | "flags locked codes and unused tokens in the Status column (MFA-10, TOK-9)" |
| `/admin/users/:id` | `admin-users/person.page` | "says so when there is nothing to fix" | "never says all is fine when a check could not run (REQ-ACCT-PPL-4)" | "opens with each problem as a sentence and its fix next to it (REQ-ACCT-PPL-3)" |
| `/assistant/admin` | `assistant/admin/metrics.page` | "shows each section its own error, and empty states" | "shows each section its own error, and empty states" | "CHAT-OBS-5: shows usage next to thumbs-down rate and unverified share, by model and prompt" |
| `/assistant` | `assistant/assistant.page` | "CHAT-CONV-7 and CHAT-STATE-3: an empty chat on the first visit shows the card with the notice once" | "CHAT-PHONE-17: back online it asks again at once and keeps the chats, with no error in between" | "CHAT-STATE-1: with no model set up it shows the brand mark and no composer" |
| `/assistant/shared/:token` | `assistant/shared/shared-chat.page` | "CHAT-LIST-9: a dead link opened after a working one leaves nothing of the first chat" | One read, whole or not at all | "CHAT-LIST-9: shows the shared chat read only, with its tool details when included" |
| `/assistant/tasks` | `assistant/tasks/tasks.page` | "starts a task from an example and saves it in the person time zone" | "still lists the tasks when the portfolios cannot be read" | "shows when a task runs, its condition and how the last run ended" |
| `/calendar` | `calendar/calendar.page` | "says why filings are empty: they are past events" | **No test yet** | "shows the earnings of your holdings for the next 30 days" |
| `/charts`, `/charts/:ticker` | `charts/chart.page` | "says how to load prices when there are none" | **No test yet** | "draws candles, averages, your fills and signals for the ticker" |
| `/connections/callback` | `connections/connection-callback.page` | "explains a return link with missing details without calling the API" | "still says connected when only the accounts read fails" | "completes the connection with the returned parameters and lists its accounts" |
| `/connections/:id` | `connections/connection-detail.page` | "never says no portfolio is linked when the accounts could not be read" | "never says no portfolio is linked when the accounts could not be read" | "shows the connection, its accounts and the portfolio each feeds" |
| `/connections` | `connections/connections.page` | "explains the empty state and points at the brokers right below it (F95)" | **No test yet** | "shows each provider with what it gives and how you connect" |
| `/connections/import` | `connections/import-gate.page` | The form itself, no data to load | The form itself, no data to load | "opens the import for someone who may import" |
| `/data/backfill` | `data/backfill.page` | "says a phase not listed yet has nothing counted" | "keeps the failed parts and their errors for admins" | "says what the backfill is doing in one sentence" |
| `/data` | `data/data.page` | `test_journeys_empty_install.py` | "keeps the last good data on screen with its age when a refresh fails (REQ-DATA-SURF-12)" | "shows when each scheduled data job last worked (REQ-DATA-FRESH-9)" |
| `/data/filing-review` | `data/filing-review.page` | "offers the first draw when there is none" | The draw is read whole or not at all | "opens on the first filing with a figure to read and never shows the stored one" |
| `/demo` | `demo/demo.page` | "offers to open a demo, then shows it labelled as sample data" | Sample data, never stale | "offers to open a demo, then shows it labelled as sample data" |
| `/deputy` | `deputy/deputy.page` | One button, always the same | One button, always the same | "stops every portfolio after one yes, and says so" |
| `/going-live` | `going-live/going-live.page` | **No test yet** | "says so when a step cannot be checked, and checks again on Try again" | "says so when a step cannot be checked, and checks again on Try again" |
| `/health` | `health/health.page` | "shows \"no data yet\" with the next step on a fresh install, never red (REQ-OPS-HLT-17)" | "marks a report older than 10 minutes as out of date, with a refresh (REQ-OPS-HLT-18)" | "leads with the verdict sentence and keeps the counts in muted meta (F96)" |
| `/health/platform` | `health/platform.page` | **No test yet** | "says why the monitor cannot be read and what to do" | "puts problems first and names states in words" |
| `/health/service-levels` | `health/service-levels.page` | **No test yet** | **No test yet** | "rounds a result down, so a missed target never reads as met" |
| `/help/glossary` | `help/glossary.page` | "says so when nothing matches" | Built in, no request | "opens with the product in five sentences (F21)" |
| `/help/tasks/:id` | `help/help-task.page` | An unknown task lists the others | Built in, no request | "has a page for each task the row names" |
| `/help/runbooks` | `help/runbooks.page` | "opens nothing extra when the alert names no item" | Built in, no request | "gives every alert section its steps and the page to act on" |
| `/` | `home/home.page` | "shows a new trader one next step with one action, and no empty cards (BUG-3)" | "states the holdings' price date in one sentence and warns when it is old (TODAY-8)" | "shows a trader their portfolio, signals and strategies" |
| `/insights/behaviour` | `insights/behaviour.page` | **No test yet** | "marks the report partial when broker trades have no ticker (REQ-BOOKS-ST-2)" | "shows the summary, the habits and what going against the strategies cost" |
| `/insights/history` | `insights/books-history.page` | **No test yet** | The log is read whole or not at all | "lists each change with who, when and the values before and after" |
| `/insights/cash-flows` | `insights/cash-flows.page` | **No test yet** | "says when no rate is stored, and records nothing" | "is a ledger of every deposit and withdrawal, newest first (F20)" |
| `/insights` | `insights/insights.page` | "says No P&L yet with the first run and no figures before a snapshot (REQ-PORT-PNL-17)" | "names a holding with no exchange rate, once (REQ-BOOKS-ST-2)" | "shows the value, exposure, allocation and returns of the book" |
| `/insights/report` | `insights/period-report.page` | **No test yet** | "marks a partial report and an old rate, each said once (REQ-BOOKS-ST-2, ST-3)" | "names the periods of each length, the running one first" |
| `/insights/risk` | `insights/risk.page` | "shows no empty list when no limit is set, only the one line (PB-02)" | "dates old readings and retries one failed panel (REQ-BOOKS-ST-3, REQ-BOOKS-X-5)" | "leaves \"why did a ticker trade\" to trading runs and orders (F68)" |
| `/insights/tax` | `insights/tax.page` | **No test yet** | "marks partial and stale tax figures (REQ-BOOKS-ST-2, REQ-BOOKS-ST-3)" | "shows the settings and saves only what changed" |
| `/insights/together` | `insights/together/together.page` | "explains an empty portfolio and still offers a basket" | "gives no figure when too much is unmeasured, and says so" | "reads the picked portfolio over a year and opens with the verdict" |
| `/journal/trades/:tradeId` | `journal/journal-trade.page` | "treats a link with no trade number as not found, without asking the API" | "says why the moves are empty and where an outside trade came from" | "shows the screenshots kept with the review" |
| `/journal` | `journal/journal.page` | **No test yet** | **No test yet** | "names the P&L calendar apart from the market calendar, and has a Costs tab (F29, F16)" |
| `/lab/factors/bench` | `lab/factors/bench/factor-bench.page` | "warns when the tries were not counted and says when there is too little data" | "keeps the form when only the earlier comparisons could not be read" | "shows each factor by look-ahead, by year and after costs" |
| `/lab/factors/:factorId` | `lab/factors/factor-detail.page` | **No test yet** | **No test yet** | "shows what the factor measures and links its formula to the editor" |
| `/lab/factors` | `lab/factors/factors.page` | The library is built in, never empty | "shows an error with retry when the library fails to load" | "lists every factor by its name, the id in its detail, with its family and direction (F59)" |
| `/lab/forecasters` | `lab/forecasters.page` | The list is built in, never empty | "says plainly whether a model can run here and what it reads" | "says plainly whether a model can run here and what it reads" |
| `/lab/ledger/compare` | `lab/lab-compare.page` | **No test yet** | "says why an old run has no results, and when the dates differ" | "puts settings, trial counts and test results of two runs side by side" |
| `/lab` | `lab/lab.page` | "an empty history says what a lab run is and starts a first test in one tap (REQ-LAB-UI-9)" | "blocks an incomplete backtest and says what to fix" | "lists strategies grouped by idea with plain descriptions and the recent lab jobs" |
| `/lab/ledger/:runId` | `lab/ledger-run.page` | `ledger.page.spec.ts` | `ledger.page.spec.ts` | "says who or what started a run in words" |
| `/lab/ledger` | `lab/ledger.page` | "offers no first test to a filtered empty list or to someone who cannot run one" | The ledger is read whole or not at all | "names classes, scores and parameters in plain words" |
| `/lab/rankings/:rankingId` | `lab/rankings/ranking.page` | "starts a new ranking from an idea and saves it" | "keeps the ranking open when only its versions could not be read" | "ranks the names and says why one has its score" |
| `/lab/rankings` | `lab/rankings/rankings.page` | "says what a ranking is when there is none yet" | The list is read whole or not at all | "lists your rankings and offers a new one" |
| `/lab/research/:sessionId` | `lab/research/research-session.page` | "says a missing session is gone and links back, with no retry" | One read, whole or not at all | "reads survival test lines and ignores odd outcomes" |
| `/lab/research` | `lab/research/research.page` | "explains how sessions start when there are none" | "says what is missing when the research loop is off" | "formats budgets and data in plain words" |
| `/lab/signal-ic` | `lab/signal-ic.page` | "has a designed empty, loading and success state (REQ-LAB-STATE-1)" | One result, whole or not at all | "posts the strategy and tickers, then shows the IC per horizon" |
| `/lab/sweeps` | `lab/sweeps.page` | "has a designed loading, empty and success state (REQ-LAB-STATE-1)" | "a running sweep can be cancelled and keeps its finished rows (REQ-LAB-SWEEP-7)" | "posts the sweep, follows it and ranks the rows best first" |
| `/lab/verify` | `lab/verify/verify.page` | "says when nothing was checked yet (REQ-LAB-STATE-1)" | "shows a result loading, failed, empty and in part (REQ-LAB-STATE-1)" | "reads a check in plain words" |
| `/landing` | `landing/landing.page` | A fixed page | "keeps the regular hours when the calendar cannot be read" | "renders the thesis, the sign-in ticket and the labelled sample tape" |
| `/legal/contact` | `legal/contact.page` | **No test yet** | One line, whole or not at all | "shows the address the server names, as a mail link" |
| `/legal/:kind` | `legal/legal.page` | A fixed document | A fixed document | **No test yet** |
| `/recovery/confirm`, `/alert-email/confirm` | `link-confirm/link-confirm.page` | "without a token, the link is expired" | One answer, whole or not at all | "spends the lost second factor link only on the tap" |
| `/live` | `live/live.page` | "says when a portfolio has no intraday rows yet" | "says when the stream sends only delayed prices" | "shows a running engine with its stream and speed" |
| `/login` | `login/login.page` | The form itself | "says a closed passkey prompt plainly and keeps the code form" | "signs in with a password and a code, then goes where it was heading" |
| `/notifications/settings` | `notifications/alert-settings.page` | The switches always have a value | **No test yet** | "puts every alert setting on one page, in two plain groups (F39)" |
| `/notifications` | `notifications/notifications.page` | "explains what lands here when the feed is empty" | "drops an older page that arrives after the filter changed (UX-33)" | "keeps a 44px touch target on Mark read and Open (old .text-btn and .open)" |
| `/notifications/price-alerts` | `notifications/price-alerts.page` | "says how alerts start when there are none" | **No test yet** | "lists each alert in plain words with the firings below" |
| `/ops/data-quality` | `ops/data-quality.page` | "explains an empty list in plain words" | "never shows the rows of one filter under another when a read fails" | "lists flags with the ticker linked to the data page" |
| `/ops/deploys` | `ops/deploys.page` | **No test yet** | "never claims no real money when the broker could not be read" | "names phases and results in words, with a tone that is never colour alone" |
| `/ops/halts`, `/ops/halts/all` | `ops/halts.page` | "says not halted once: no empty past section, no Refresh (F87)" | "says \"Halt state unknown\" in a warning when halts cannot be read, never clear (REQ-PORT-UX-12)" | "lists active halts with their way out, and past halts below" |
| `/ops/jobs` | `ops/jobs.page` | "reads again every 2 s while anything runs, and stops when nothing does" | "marks a stalled job with its step and drops its stale ETA" | "lists running jobs first, each with a thin bar, percent, deepest step and ETA" |
| `/ops/logs` | `ops/logs.page` | **No test yet** | "says so when the log cannot be read" | "lists the last 500 lines with their fields and the error trace" |
| `/ops/schedule` | `ops/schedule.page` | "lists a trading run started by hand, so the page never says No runs yet after one" | "says the scheduler could not be checked when the heartbeat is unknown" | "adds the latest run status to each job" |
| `/options` | `options/options.page` | "explains an empty lake without sending anyone to a terminal" | "marks a stale chain and a flat interest rate" | "says that a run here is on paper and opens the first stored chain" |
| `/orders/fills` | `orders/fills.page` | **No test yet** | The list is read whole or not at all | "Next twice loads offset 50 then 100 and the range reads 101–150" |
| `/orders/new` | `orders/manual-ticket.page` | "says what is missing and sends nothing" | "shows a stale price next to the ticker, with the date of the last close (REQ-EXEC-MAN-16)" | "shows the picked side clearly: a solid choice and a line in words (M13)" |
| `/orders` | `orders/orders-list.page` | **No test yet** | "keeps the orders on screen when the sync read fails" | "names the strategy by its title or a readable name, never the raw id" |
| `/orders` | `orders/orders.page` | The tabs, no data of their own | The tabs, no data of their own | "has four view tabs, Approvals among them, and no Drafts tab (F36, F9)" |
| `/orders/rebalance` | `orders/rebalance.page` | **No test yet** | **No test yet** | "reads the target rows as fractions (F71)" |
| `/orders/ticks/:id` | `orders/tick-detail.page` | "heads the run with its trading day and leaves out an empty reason" | **No test yet** | "shows the decision, risk adjustments, orders with reasons and shadow outcomes" |
| `/orders/ticks` | `orders/ticks.page` | "suggests a dry run when nothing has run" | The list is read whole or not at all | "Next twice loads offset 25 then 50 and the range reads 51–75" |
| `/password/forgot` | `password/forgot.page` | The form itself | The form itself | `password.pages.spec.ts` |
| `/password/reset`, `/password/invite` | `password/reset.page` | **No test yet** | The form itself | `password.pages.spec.ts` |
| `/plans/new` | `plans/plan-setup.page` | "walks through four screens and saves an equal mix" | "keeps every answer and says why when the save fails" | "walks through four screens and saves an equal mix" |
| `/plans/:id` | `plans/plan.page` | **No test yet** | **No test yet** | "says when, what it buys, what it costs, what is carried and whose money it is" |
| `/plans` | `plans/plans.page` | "shows the empty state and asks for a portfolio before saving" | **No test yet** | "shows the empty state and asks for a portfolio before saving" |
| `/portfolios` | `portfolios/portfolios.page` | **No test yet** | **No test yet** | "holds your portfolios in the Portfolio workspace (F3)" |
| `/profile` | `profile/profile.page` | "says what to do next when there is none" | **No test yet** | "leaves the portfolios to the Portfolio workspace (F3)" |
| `/screener` | `screener/screener.page` | "offers the preset screens first to someone with none saved, and opens one to edit" | "says how fresh the data is and warns when it is old (REQ-UNIV-SCR-14)" | "builds a filter, runs the screen and shows the matches" |
| `/settings`, `/ops/settings` | `settings/settings.page` | Every setting has a value | **No test yet** | "splits Settings into sections, one on screen at a time (M14)" |
| `/signup/sent` | `signup/sent.page` | One message, no request | One message, no request | **No test yet** |
| `/signup` | `signup/signup.page` | "shows the whole form with the deck words and 44px-ready controls" | "keeps what was typed when sign-up closes while the form is open (REQ-UX-STATE-5)" | "shows the whole form with the deck words and 44px-ready controls" |
| `/signup/verify` | `signup/verify.page` | "treats a link without a token as expired" | One answer, whole or not at all | "spends nothing on open: a mail scanner sees only a button" |
| `/signup/waiting` | `signup/waiting.page` | One message, no request | One message, no request | **No test yet** |
| `/strategies/models` | `strategies/models.page` | "says when nothing waits" | The list is read whole or not at all | "lists each candidate with a link to its versions tab" |
| `/strategies` | `strategies/strategies.page` | "says what a strategy is and offers Studio on an empty registry (REQ-STRAT-STATE-2)" | "tags old figures with the reason (REQ-STRAT-STATE-5)" | "reads ?view= and keeps To review for those who may approve" |
| `/strategies/:id` | `strategies/strategy-detail.page` | "says No limits recorded when nothing is on record (REQ-STRAT-INV-5)" | "labels its figures with source, period and why they are old (REQ-STRAT-STATE-5)" | "says You for your own change (REQ-UX-AUDIT-1)" |
| `/strategies/:id/tearsheet` | `strategies/tearsheet.page` | **No test yet** | **No test yet** | "lays monthly returns out by year, newest first, with the year compounded" |
| `/studio/:id` | `studio/draft.page` | "opens a rule draft on its map, with nothing to save (REQ-FLOW-MAP-1)" | "keeps the edits, saves nothing more and offers both choices" | "says a chat created the draft, with a link back to it (CHAT-TOOL-10)" |
| `/studio/copy/:token` | `studio/copy.page` | "says a used link does not work any more" | One read, whole or not at all | "says who built it and what it carries, and copies only on a tap" |
| `/studio/suggestion/:id` | `studio/suggestion.page` | "says so when the suggestion is gone" | "cannot accept on a strategy that changed since" | "accepts as one change and hands its undo to the draft page" |
| `/studio` | `studio/studio.page` | "shows an empty state that explains drafts" | The list is read whole or not at all | "lists drafts with their status" |
| `/orders/approvals` | `tickets/tickets.page` | "says so when nothing waits" | "answers a stale approve with \"This was not done\" and reads the list again (REQ-UX-MONEY-11)" | "shows each waiting order as a live ticket, grouped by run" |
| `/orders/:clientId` | `trades/trade-order.page` | **No test yet** | "keeps the typed note and says why it was not added (REQ-BOOKS-ST-5)" | "renders the order as a ticket with the shortfall broken down" |
| `/universes/:id` | `universes/universe-detail.page` | "says when the count fails, with a retry, and when there is nothing to count" | "marks members out of date, and names the zone of the refresh time (SET-26, XC-12)" | "counts the members per year and warns when the history thins (REQ-UNIV-SET-20)" |
| `/universes` | `universes/universes.page` | "has loading, error with retry, and a first-time empty state (REQ-UNIV-SET-27)" | "marks a universe whose members are out of date (REQ-UNIV-SET-26)" | "lists universes with kind, members and last refresh" |
| `/watchlists` | `watchlists/watchlists.page` | **No test yet** | **No test yet** | "says a chat created the list, with a link back to it (CHAT-TOOL-10)" |
| `/welcome` | `welcome/welcome.page` | "says there is no data yet and who loads it, by role (REQ-DATA-SURF-11)" | "skips a step and keeps the choice on the server" | "takes which steps may wait from the server" |
| `/whats-new` | `whats-new/whats-new.page` | "shows loading, then a plain empty state" | Built in notes, never stale | "groups the notes by day, with a version only where one came out" |
