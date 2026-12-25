# Fewer steps for the daily moments

## Problem frame

Stonks is used by traders who run it or signed up to it, often on a phone in the minutes before the open, when tickets expire and every tap counts [PRODUCT.md, Users; ember-brief, Opportunity]. Four moments take more steps or more reading than they need:

- **Approving.** On a phone the Orders tab carries the waiting badge but opens the Orders list, so Approvals is one more tab away. Today approves one ticket at a time; Approve all exists only on Approvals [shell/bottom-nav.ts `BOTTOM_TABS`; pages/home/waiting-block.ts; pages/tickets/tickets.page.ts `approveAll`].
- **The pre-open check.** On a phone, the setup band and the portfolio figure fill the first screen and "Waiting for you" starts on screen two of a 2,772 px page [vigil-evaluation, Waiting tickets sit below the fold].
- **Halts.** One halted side portfolio turns every page red, and a halt on a phone takes about 630 of 844 px before the page title [core/halts/halt-view.ts `haltSummary`; vigil-evaluation, Major].
- **Words.** Error toasts are titled "Conflict", "Forbidden" and "Invalid request" and join raw field names ("tickers field required"); the lab form shows "Shuffles", "Max p-value" and "Default (PSR)"; suite chips explain each test only in a hover `title` [core/http/api-error.ts; pages/lab/lab-run-form.html].

Stopping trading used to cancel orders waiting for approval without saying so, and Resume did not bring them back [vigil-evaluation, Critical]. This change named them in the Stop trading sheet. The later server change (REQ-UX-SAFE-4) holds them instead: they cannot be approved and do not expire while trading is stopped, and resume gives them back the time they had left.

Out of scope for this change: API, schema and migration changes; new pages; moving Lab and Journal; the Watch button; the Data status block; invite links. Each is a later step in the change list.

## Principles

1. When a step can be removed only on paper, remove it on paper and keep it on live.
2. Default to the choice most traders make, and state the default as text on screen.
3. Put the action where attention already is: the badge, Today's waiting block, the first phone screen.
4. One word per thing, from `docs/design/vocabulary.md`, which changes first.
5. Stop trading stays two taps from every page, with the PAPER or LIVE stamp beside its button.

## Targets

Counts start signed in on Today, use menus only and count a code entry as one tap. Phone is Chromium at 390 x 844 with touch on the seeded e2e stack; the baseline is `main`.

| Job | Measure | Today | Target |
|---|---|---|---|
| Check today | Of halt state, next trading run, waiting orders and last trading run result, the count inside the first 844 px of Today on a phone, with and without a seeded halt | 2 of 4 | 4 of 4 |
| Approve one order | Taps from Today | 3 | 2 |
| Approve a paper run of 3 | Taps from Today to all 3 approved | 5, plus a code | 3, code included |
| Approve a live run | LIVE stamp, brass button and code shown | 100% | 100% |
| Stop trading | Routes at 390 px where Stop is in the first viewport and the sheet submits in 2 taps | 100% | 100% |
| Test an idea | Fields changed to start a lab run on a starter strategy with 2 tickers | 4 | 2 (strategy, tickers) |
| Test an idea | Phone taps from Today to a started run, form remembered | 7 | 4 |
| Approve a strategy and follow it | Desktop clicks / fields, and whether it ends in an error | 8 / 2, ends in "Conflict" | 6 / 2, no error |
| Reach Data's backfill on a phone | Taps from Today | 4 | 3 |
| Plain words | Rendered matches of the vocabulary's old words, "PSR", "MCPT", "p-value" outside Advanced, HTTP status names and raw field names in errors | not measured | 0 |
| Nothing behind hover | Interactive elements whose only explanation is a `title` | not measured | 0 |
| Phone fit | Routes wider than the viewport at 360 px; elements under 44 x 44 px (axe `target-size`) | 0; not measured | 0 and 0 |
| Speed of Today | Largest contentful paint, Fast 4G and 4x CPU, median of 5 loads | not measured | 2.5 s or less, no regression over `main` |

## Navigation

The workspace switcher and the five workspaces stay. Three changes remove taps without moving pages:

- **The phone Orders tab goes where the badge points.** While orders wait for approval, the tab opens `/orders/approvals`; otherwise `/orders`. The badge count and the target come from the same count, so the tab never opens Approvals with nothing in it.
- **The More sheet shows every group open.** One scrolling list with group headings and every link visible, so any page outside the bottom nav is 2 taps. System comes first for admins, Markets first for everyone else.
- **One name per page.** In `shell/nav-items.ts`:

| Today | After | Rests on |
|---|---|---|
| Overview (System, `/health`) | Dashboard | vocabulary.md, Renamed words |
| Lists (`/watchlists`) | Watchlists | One name for Lists, My lists and watchlists [vigil-evaluation, One thing goes by several names] |
| Users (`/admin/users`) | People | "Add person" on the page; palette keyword |
| System settings | Settings | The System workspace names the scope |

Portfolio's Overview keeps its name: it is the only Overview left. Old palette keywords stay so old words still find the page.

**Halt scope in the rail.** The rail turns red and the halt banner shows only for a halt that covers the portfolio picked in the rail: that portfolio, its owner's portfolios, or every portfolio. A halt on any other portfolio shows as one neutral chip in the rail, "1 other portfolio stopped" ("2 other portfolios stopped"), linking to Stop and resume (`/ops/halts/all` for admins, `/ops/halts` for others). The "Scheduler stopped" chip shows to admins only.

## Flows

### 1. Check today (phone first)

Today exists to answer "is it safe, and does anything wait for me" before the open. The order of blocks on Today changes; no block is added.

```
Phone, 390 x 844, first screen
+--------------------------------------------+
| Stonks   Today              (?) (bell) (TT) |
| PAPER  Trader paper book         [ Stop ]  |
| Market closed. Opens Mon 15:30             |
+--------------------------------------------+
| Today                                      |
| On Friday 4 Dec your paper portfolio rose  |
| 0.04%. Last trading run Fri 22:15: Done.   |
| Next trading run Mon 22:15.                |
|                                            |
| Waiting for you                       3    |
| Trader paper book  PAPER  [ Approve all 3 ]|
|  B  Buy 5 CCC.US   Momentum   [ Approve ]  |
|  B  Buy 2 AAA.US   Momentum   [ Approve ]  |
|  S  Sell 3 BBB.US  Momentum   [ Approve ]  |
|                                            |
| US$4,322.73                  +0.04% Fri    |
| Get set up: 2 of 3 done  >                 |
+--------------------------------------------+
| Today   Orders (3)   Strategies   Portfolio   More |
+--------------------------------------------+
```

- "Waiting for you" sits directly under the page header whenever it has items, on every viewport. Empty, it sits in its current place below the portfolio card.
- The page header line names the last session by day ("On Friday 4 Dec") on a day with no session, so it never switches between "Friday" and "today". It also states the last trading run's time and status word, and the next trading run.
- While `TradingDayService.schedulerStopped()` is true, the next-run sentence reads "Next trading run Mon 22:15 does not start until an admin restarts the scheduler." for everyone, so a trader who cannot see the admin-only chip never reads a run time that will not happen.
- The setup card collapses to one line, "Get set up: 2 of 3 done", once the person has a portfolio and follows a strategy; a tap opens `/welcome`. It leaves Today when the required steps are done.
- Viewers see no setup card, no "Open a paper portfolio", no "Follow a strategy" and no Approve buttons.
- Halted, the red rail is the first block, folded to at most 2 lines on a phone (status line and Resume); the separate banner does not show below 640 px, and the success toast after Stop is skipped because the rail already turned red.

Target: 0 taps and 0 scrolls to read all four answers.

### 2. Approve orders

```
Today, waiting block on a live portfolio
| Main book  LIVE        [ Approve all 3 ]  (brass) |

Ticket after "Approve all 3" (sheet on phone)
+--------------------------------------------+
| PAPER   Approve a trading run              |
| Portfolio   Trader paper book              |
| Orders      3                              |
| About       US$612.40                      |
| Send by     Mon 15:00                      |
| [ Not now ]             [ Approve 3 ]      |
+--------------------------------------------+
```

- Each run in "Waiting for you" with more than one ticket gets "Approve all N", which opens the same run ticket Approvals uses (`approveAll` in tickets.page.ts) and then the same approval call. One ticket gets "Approve" only.
- A paper run: Approve all, Approve 3, and the code only when the step-up window has expired. A live run keeps the brass button, the LIVE stamp and the code every time it asks today.
- After approval the run leaves the block and the Orders badge drops by the count, on the API response.
- Approvals states the code step only when it will happen: with `mfa_fresh` false, "Approving asks for a code from your authenticator app."; with it true, nothing.
- Each suggested-order card names its real source in the line under the order, matching its Why line: "Suggested by the assistant" for assistant ideas, "Suggested by <strategy>" for strategy runs, "Added by you" for manual drafts.

Target: one order 2 taps from Today; a paper run of 3 at most 3 taps.

### 3. Stop trading

The count stays at 2 taps. What changes is what the sheet says.

```
Stop trading sheet
+--------------------------------------------+
| Stop trading                        PAPER  |
| New orders stop at once. No position is    |
| closed. Approved orders not yet sent are   |
| held, and orders working at your broker    |
| are cancelled.                             |
| 3 orders waiting for your approval are     |
| held and come back when you resume.        |
| Stop for  (o) Trader paper book            |
|           ( ) All your portfolios          |
| Reason [ Stopped by me.                 ]  |
| [ Cancel ]              [ Stop trading ]   |
+--------------------------------------------+
```

- The waiting-orders line shows only when the chosen scope holds waiting orders, and its count follows the scope choice.
- For the every-portfolio scope (admins), the line shows whenever any order waits, and reads "Orders waiting for approval on every portfolio are held and come back when you resume." when the sheet cannot count other people's waiting orders.
- Live portfolios keep the typed phrase on resume.

### 4. Test an idea

The form opens on what a first test needs; everything else is one disclosure away.

```
Lab, phone
+--------------------------------------------+
| Test a strategy                            |
| Strategy  [ search: momentum           ]   |
|   Momentum                                 |
|   Momentum with stop                       |
| Test on   [ Tickers I type          v ]    |
| Tickers   [ AAA.US, BBB.US             ]   |
| Quick tests on 2023-12-08 to 2025-12-08,   |
| daily.                                     |
| [ Test it ]                                |
| > Advanced: tests, window, hypothesis,     |
|   search settings                          |
+--------------------------------------------+
```

- Visible: the strategy search box (inline, no "Change" button), the universe or tickers choice, the tickers field, one sentence stating the defaults, and Test it.
- Defaults: the Quick suite, the two years that end the day before the lockbox (REQ-LAB-DATA-12), daily bars; on a later visit, the person's last strategy, universe or tickers, suite and window, stored in this browser. With the lockbox off, the last 12 months.
- A window that reaches into the lockbox is said under the defaults, with an "End on" button that names the day before it, before anything is sent. See [the lockbox in the lab forms](../ui.md#the-lockbox-in-the-lab-forms).
- Advanced holds every other field of today's form, unchanged. Its open or closed state is remembered in this browser, so a person who runs custom suites opens it once.
- Every test name in a suite shows its hint as text: a tap on the chip opens the hint in place, the same pattern as the help tips. No `title`-only hints remain.
- Custom test fields use plain labels (see Copy rules).

Result panel:

- When the verdict fails, the verdict and the failed tests lead, then the out-of-sample figures. "Best score" moves to muted detail text labelled "Best score on past data (tuned): 3.253".
- One polite live region in the result panel announces "Test started", then the verdict sentence on finish; the percentage is not in the live region. Focus moves to the verdict heading when the run finishes.
- "Missing prices were fetched first" shows only when the data job wrote rows. "Only 1 trades" reads "Only 1 trade". The time estimate is "usually a few minutes" only for the Full suite; Quick reads "usually under a minute".

Target: 2 fields changed; 4 phone taps from Today with remembered inputs (More, Lab, pick strategy, Test it).

### 5. Approve a strategy and follow it

```
Approve dialog (override path)
+--------------------------------------------+
| Approve Bah shadow phone?                  |
| It passed 2 of 10 approval checks.         |
| Reason [ Owner test of the follow flow  ]  |
| Type override to confirm [ override ]      |
| Ticket                                     |
|  After approval  Default follows it, Paper |
| [ Cancel ]        [ Override and approve ] |
+--------------------------------------------+
```

- The approve and override dialogs add one ticket line, "After approval: Default follows it, Paper", because approval subscribes Default on paper [CLAUDE.md, Accounts].
- The Follow panel reloads when the strategy's status changes, and shows "You follow it in Default, Paper." with "Change mode".
- A 409 from Follow that says the portfolio already follows reads "Default already follows this strategy, on Paper." with the panel reloaded; no id is shown.

Target: 6 clicks and 2 fields, ending without an error.

### 6. Watch a ticker or make a list

This change renames Lists to Watchlists. The one-tap Watch button wherever a ticker appears is a later step (target: 2 taps and 1 field from the command palette).

### 7. Check data freshness and the backfill

With every More group open, Data is 2 taps on a phone and the backfill tab 3. The status block that answers freshness and backfill progress in one sentence each is a later step.

### 8. Invite a trader

In this change, the Add person form gives each role one line in the role choice, Trader is preselected, and "Close" becomes a secondary button so "Add person" is the only primary. The form offers an invite link first: the person gets a one-time link and chooses their own password. A first password the admin shares stays as the second choice, and the person replaces it at their first sign-in.

## Copy rules

- Words come from `docs/design/vocabulary.md` and the console glossary (`core/help/glossary.ts`). New words go there first, in the same change.
- Sentence case, no em dashes, no HTTP status names, no ids (`sub_`, `pf_`, `tk_` and hex strings) in anything a person reads. Say the name instead. An id is allowed only inside a closed "Technical details" or "Reference for support" part.
- A count follows its number: "1 order", "3 orders", never "order(s)".
- `web/scripts/check-copy.mjs` (the console) and `tools/copy_check.py` (everything else) fail on these.
- An error says what happened and what to do. Titles by status:

| Status | Title |
|---|---|
| 400, 422 | Check what you entered |
| 401 | Sign in again |
| 403 | You do not have access to this |
| 403 `step_up_required`, after the code prompt is closed | This needs a code from your authenticator app |
| 404 | This no longer exists |
| 409 | This was not done |
| 503 | Stonks is busy. Try again in a minute |
| other 5xx | Something went wrong on the server. Try again |

- A field error uses the field's words, never its API name: `start_date` reads "Start date". "Field required" reads "Fill in <Field>." Other messages read "<Field>: <message in sentence case>."
- Lab test words:

| On screen today | After |
|---|---|
| Shuffles | Number of reshuffles |
| Max p-value | Chance it is luck, at most |
| Default (PSR) | Default: probability the Sharpe ratio is real |

- Role lines in Add person: "Viewer: sees everything, changes nothing." "Trader: follows strategies and approves orders on their own portfolios." "Admin: everything, including people and settings."
- Plurals follow the number: "1 trade", "2 trades", "1 other portfolio stopped".

## Change list

In priority order. Each change ships with a failing unit or e2e test first; e2e checks run at 390 x 844 on the seeded stack.

| # | Change | Files |
|---|---|---|
| 1 | Today: waiting block first when it has items; Approve all per run with the run ticket; header names the last session and last and next trading run; setup card collapses to one line; viewer gating | `pages/home/*`, `pages/tickets/ticket-actions.ts` |
| 2 | Phone Orders tab opens Approvals while orders wait; More sheet with every group open | `shell/bottom-nav.ts`, `shell/nav.ts` |
| 3 | Halt scope: rail red only for halts covering the picked portfolio, neutral chip for others; folded halt on a phone; no toast after Stop; scheduler chip for admins only | `core/halts/*`, `shared/ui/session-strip.ts`, `shell/*` |
| 4 | Stop trading sheet names waiting orders it cancels | `shared/ui/kill-sheet.ts` |
| 5 | Plain error titles, field labels, ids removed | `core/http/api-error.ts` |
| 6 | Lab form: inline strategy search, defaults stated, Advanced disclosure, remembered inputs, hints on tap, plain test words | `pages/lab/lab-run-form.*`, `pages/lab/strategy-picker*`, `pages/lab/window-fields*` |
| 7 | Lab result: failed verdict leads, muted best score, one live region, plural and fetch-line fixes | `shared/lab-results/*`, `pages/lab/lab.page.*` |
| 8 | Approve dialog names who follows; Follow panel reloads; plain already-following message | `shared/governance.ts`, `pages/strategies/follow-panel.ts` |
| 9 | Approvals: code line only when a code will be asked; real source per card | `pages/tickets/tickets.page.ts`, `pages/tickets/suggested-orders.ts` |
| 10 | Nav renames: Dashboard, Watchlists, People, Settings | `shell/nav-items.ts`, `docs/design/vocabulary.md`, `core/help/glossary.ts` |
| 11 | Add person: role lines, Trader preselected, Close secondary | `pages/admin-users/*` |

Later steps, outside this change: hold waiting orders on Stop and return them on resume (server, since done: REQ-UX-SAFE-4); invite by sign-in link (server); Watch button and palette action; Data status block; local time on every screen; Lab under Strategies and Journal under Orders; split Help into topic pages.

## Decision log

### 2026-12-06 Approve all on Today, behind the run ticket
- **Decided by:** Wren.
- **Why:** A paper run of 3 drops from 5 taps plus a code to 3 with the code, and the run ticket stays the confirmation for every order in it.
- **Rejected:** Approve all on Approvals only, which keeps the extra tab on the phone.
- **Rests on:** ember-brief, Approve a paper run; tickets.page.ts `approveAll`.

### 2026-12-06 Keep the code on paper approvals
- **Decided by:** Wren, within the brief's no-API constraint.
- **Why:** Skipping it on paper needs a server-side exemption from step-up.
- **Rejected:** Asking for the code on live runs only.
- **Rests on:** ember-brief, Constraints.

### 2026-12-06 Keep the workspace switcher in this change
- **Decided by:** Wren, judgment call on effort.
- **Why:** Removing it moves every route and breaks most e2e journeys; the flat More sheet and the badge target give the phone gains now.
- **Rejected:** Five top-level sections with Admin, as drawn in the journeys.
- **Rests on:** wren-journeys, Site Map; shell/nav-items.ts.

### 2026-12-06 Hold waiting orders on Stop trading, and give them back on resume
- **Decided by:** the owner (UX6: in v1).
- **Why:** A stop is a pause. Cancelling what a person still had to decide turned a pause into a loss.
- **How:** Nothing is cancelled. A held suggested order cannot be approved and does not expire. Resume gives it the time it had left. Strategy tickets stay as they are, and the submit job never sends one while trading is stopped.
- **Rests on:** REQ-UX-SAFE-4; production/order_drafts.py.

### 2026-12-06 Name the cancelled waiting orders instead of holding them (superseded the same day)
- **Decided by:** Wren, within the no-API constraint.
- **Why:** Holding them is a change to halt behavior on the server; naming them stops the silent loss now.
- **Rejected:** Leaving the sheet as it is until the server change.
- **Rests on:** vigil-evaluation, Critical.

### 2026-12-06 Expert lab settings behind one Advanced disclosure, remembered open
- **Decided by:** Wren.
- **Why:** A first test needs a strategy and tickers; remembering the open state keeps custom suites one tap away once.
- **Rejected:** Showing every section as today.
- **Rests on:** ember-brief, Test an idea; lab-run-form.html.

### 2026-12-06 A 409 reads "This was not done"
- **Decided by:** Rune, at handoff, as a safety fix to the error titles.
- **Why:** The API answers 409 for refused manual orders, refused promotions, blocked auto mode and refused resumes, so "This is already done" would tell a trader that a refused order went through.
- **Rejected:** "This is already done", which fits only the already-following case, and that case has its own message in flow 5.
- **Rests on:** src/stonks/api/errors.py (`order_refused`, `auto_blocked`); routers/strategies.py and routers/halts.py.

### 2026-12-06 Pressure, hidden costs and safety in this change
- **Decided by:** Rune, at handoff.
- **Why:** Approve all removes taps, so each place a shortcut could weaken a check or hide a cost was checked against the design. Bulk approval opens the run ticket with the PAPER or LIVE stamp, order count, amount and send-by time, and a live run keeps brass and the code every time, so speed never replaces the confirmation. "Send by" is the ticket's real expiry, and no countdown or wording adds urgency. Stop trading names the waiting orders it cancels before the person confirms, which turns a silent loss into a stated cost. The approve and override dialogs state that Default starts following on paper, a side effect that was hidden before. Collapsing the setup card and the remembered lab inputs change no money and add no nag; the setup line leaves Today when the steps are done. A halt on another portfolio stays visible as a chip, and a global halt or a halt on the picked portfolio still turns every page red. Moving PSR and MCPT into Advanced hides no result: a failed verdict leads, and the tuned best score is muted so a fitted figure does not read as the outcome. Not Now and Cancel are plain secondary buttons with no shaming copy. Trader is preselected in Add person with each role's rights stated beside it, and the admin presses Add person to grant it.
- **Rejected:** Skipping the run ticket on paper Approve all, and a success toast after Stop that would compete with the red rail.
- **Rests on:** PRODUCT.md, Product Principles 1 and 2; flows 2, 3 and 5; Copy rules.

### 2026-12-06 Stale price warnings stay admin only in this change
- **Decided by:** Rune, at handoff, as the default for the open question.
- **Why:** The Data status block that states freshness in one sentence is a later step, and adding a trader warning now would add a block to Today, which flow 1 rules out.
- **Rejected:** A one-line stale-price warning for traders on Today in this change.
- **Rests on:** Out of scope list in Problem frame; flow 7.

## Open questions

- None.
