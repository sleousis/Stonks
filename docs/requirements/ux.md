# Stonks console experience (UX): requirements

Date: 2026-12-06. Baseline: branch feat/roadmap at 6edd55c6. Read only pass: code, docs and tests were read, nothing was run. A completeness review added sub-areas STATE, SEC, AUDIT, PERF, DATA and XAREA, and added rows at the end of existing sub-areas.

## How to read this

- Owner correction (2026-12-06): Stonks has open sign-up. Anyone who reaches the platform can register an account, and an admin can still create accounts. Rows here follow that. Rows marked "Intent review" come from the open sign-up and cross-area review of the same day. Sign-up itself is specified in [acct.md](acct.md) section 15 (REG).
- ID: `REQ-UX-<SUB>-<n>`. Numbers are stable. New items go at the end of a sub-area.
- Priority: must (v1 ships without it only by an owner decision), should (v1 target), could (later or if cheap).
- Status: existing (the code does it today, evidence cited), partial (the gap is named), new (not built).
- Evidence paths are relative to `web/src/app/` unless they start with `tests/`, `docs/`, `config/`, `.github/` or `web/`. Line numbers are as of the baseline.
- Sources: a code path, a doc (`PRODUCT.md`, `DESIGN.md`, `docs/ui.md`, `docs/design/vocabulary.md`, `docs/design/ux-ease.md`), a principle (P-number in `docs/principles.md`), or an external URL.
- External sources used: Nielsen Norman Group heuristics (https://www.nngroup.com/articles/ten-usability-heuristics/), WCAG 2.2 (https://www.w3.org/TR/WCAG22/ and https://www.w3.org/WAI/standards-guidelines/wcag/new-in-22/), Core Web Vitals (https://web.dev/articles/vitals), Trading 212 Practice mode help (https://helpcentre.trading212.com/hc/en-us/articles/360007380937), Robinhood app help (https://robinhood.com/us/en/support/articles/new-rh-app-experience, https://robinhood.com/us/en/support/articles/updating-your-notification-settings), IBKR Mobile (https://www.interactivebrokers.com/en/trading/ibkr-mobile.php).
- "Note:" lines record a conflict and how it was resolved.
- Every requirement names an observable result. Where a number is given (seconds, pixels, taps), the test checks that number.

Bar for every item: never crash, never stall, real money never ambiguous, phone first, plain words, roles enforced, figures true as of the time they claim.

Roles used below: viewer (sees, changes nothing), trader (own portfolios, follows, orders), admin (system pages, people, totals only for others' books), first-time user (signed in, nothing set up yet).

## 1. Shell and frame (SHELL)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-SHELL-1 | Every signed-in page renders inside one shell: an ink chrome bar, the session rail, `main` and, on phones, the bottom nav. | must | existing | `shell/shell.html:8-60`, `shell/shell.ts:45-56` | DESIGN.md Navigation |
| REQ-UX-SHELL-2 | Sign-in and the landing page render without the app frame. | must | existing | `app.routes.ts:25-35` (`bare: true`), `shell/shell.ts:193-196` | docs/ui.md The shell |
| REQ-UX-SHELL-3 | A "Skip to content" link is the first focusable element and moves focus to `main`. | must | existing | `shell/shell.html:1`, `shell/shell.html:54` | WCAG 2.4.1 |
| REQ-UX-SHELL-4 | After each navigation, focus moves to the new page's H1 (or `main` when there is none). | must | existing | `shell/shell.ts:120-127`, `shell/shell.ts:182-188` | WCAG 2.4.3 |
| REQ-UX-SHELL-5 | The sticky chrome bar, rail and halt band never cover the focused element. | must | existing | `shell/shell.ts:142-180` (`--header-h`), docs/ui.md Accessibility | WCAG 2.4.11 |
| REQ-UX-SHELL-6 | The session rail shows on every page the picked portfolio with its mode stamp, the session phase, the next trading run with a live countdown and Stop trading. | must | existing | `shared/ui/session-strip.ts:149-161`, `shared/ui/session-strip.ts:666` | PRODUCT.md Brand Commitments |
| REQ-UX-SHELL-7 | For admins, when no scheduler is alive, the rail shows "Scheduler stopped: no run will fire" in orange instead of a countdown. Other roles get the sentence on Today (REQ-UX-TODAY-7). | must | existing | `shared/ui/session-strip.ts:215-224`; role split per ux-ease, not re-verified in a test for the trader case | docs/design/ux-ease.md Halt scope |
| REQ-UX-SHELL-8 | The rail turns red only for a halt that covers the picked portfolio, and a halt elsewhere shows as a neutral "N other portfolios stopped" chip. | must | existing | `shared/ui/session-strip.ts:250`, `shared/ui/session-strip.ts:642`, `tests/e2e/test_journeys_ux_shell.py:226` | docs/design/ux-ease.md Halt scope |
| REQ-UX-SHELL-9 | Pages never draw their own session or halt strip. | must | existing | DESIGN.md Don'ts; one `app-session-strip` in `shell/shell.html:50` | DESIGN.md |
| REQ-UX-SHELL-10 | The command palette, shortcut sheet and step-up prompt load on first use so the first screen ships less code. | should | existing | `shell/shell.html:63-73` (`@defer`) | docs/ui.md Lighthouse budget |
| REQ-UX-SHELL-11 | The account menu holds theme (System, Light, Dark), Hide money amounts and Sign out. | should | existing | `shell/account-menu.ts:49`, `shell/account-menu.ts:113` | DESIGN.md Navigation |
| REQ-UX-SHELL-12 | Signing out reloads `/login` so no state of the previous user survives in the tab. | must | existing | `shell/shell.ts:132-135` | docs/ui.md Security |
| REQ-UX-SHELL-13 | A halt raised anywhere (another tab, Telegram, CLI, a circuit breaker) shows in an open console's rail without a reload, pushed over server-sent events, and within 30 s by polling when the event stream is down. | must | existing | `core/halts/halt-state.service.ts` (refresh on a `halts` event, `HALT_POLL_MS` 30 s poll only while the stream is down); `core/halts/halt-state.service.spec.ts` (REQ-UX-SHELL-13/15 cases); `tests/integration/app/multiuser/test_console_events_api.py` (a halt written by another process reaches the stream) | P40; never stall bar; Owner UX9 (2026-12-06) |
| REQ-UX-SHELL-14 | Switching the picked portfolio updates the rail, mode stamp and every portfolio-scoped figure on the page together, and the choice survives a reload and is the same in every open tab after reload. | must | partial | Portfolio picker exists (`shared/ui/portfolio-picker.ts`); no test that all figures switch together | PRODUCT.md Principle 1 |
| REQ-UX-SHELL-15 | The server publishes halt, resume and approval changes on the server-sent event stream the console already uses for jobs, an open console applies them within 2 s, and the console falls back to a 30 s poll while the stream is disconnected. | must | existing | `GET /api/console/events` (`api/routers/console_events.py`, `app/console_events.py`), a sibling of the job stream: `ready`, then `change` per topic (`halts`, `tickets`, `drafts`) within the 0.5 s poll; one stream per browser shared across tabs with a Web Lock and a BroadcastChannel (`core/live/console-events.service.ts`); 30 s poll while it is down. Tests: `tests/integration/app/multiuser/test_console_events_api.py`, `core/live/console-events.service.spec.ts` | Owner UX9 (2026-12-06) |

## 2. Navigation and wayfinding (NAV)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-NAV-1 | Pages are grouped into workspaces Trade, Markets, Strategies, Portfolio, System (admins only) and Account (avatar menu), each with tabs in a fixed order. | must | existing | `shell/nav-items.ts:59-284` | DESIGN.md Workspaces |
| REQ-UX-NAV-2 | Each page has exactly one name, used in the menu, the tab and the H1. | must | existing | `shell/nav-items.ts:199` (Dashboard), `:240` (People), `:249` (Settings), `:82` (Watchlists); `tests/e2e/test_journeys_ux_shell.py:153` | docs/design/vocabulary.md Renamed words |
| REQ-UX-NAV-3 | The current tab is the longest nav path matching the URL, including old addresses a page holds (`also`). | must | existing | `shell/nav-items.ts:47`, `:66`, `:115` | DESIGN.md Workspaces |
| REQ-UX-NAV-4 | Every moved page keeps its old address working by redirect, keeping the query (filters, portfolio). | must | existing | `app.routes.ts:10-13`, `app.routes.ts:56-104` | NN/g H4 consistency |
| REQ-UX-NAV-5 | Old notification links open the page the notify layer links to now, never a 404. | must | existing | `app.routes.ts:85-97` | NN/g H9 |
| REQ-UX-NAV-6 | Ctrl+K, Cmd+K or `/` opens a search palette over pages, actions, strategies and tickers, as an ARIA combobox. | should | existing | `shared/ui/command-palette/command-palette.ts:73`, `shell/shell.html:22-27`, docs/ui.md Accessibility | NN/g H7 flexibility |
| REQ-UX-NAV-7 | Single-key shortcuts (`g` then a key) can be switched off, and Ctrl+K always works. | must | existing | `core/commands/shortcuts.service.ts:44`, `:122` | WCAG 2.1.4 |
| REQ-UX-NAV-8 | Pages and actions a user may not use are hidden from the menus, the palette and the cheat sheet. | must | existing | `shell/nav-items.ts:34-37`, docs/ui.md Accessibility | REQ-UX-ROLE-1 |
| REQ-UX-NAV-9 | An unknown address shows a "Not found" page and a forbidden one a "No access" page, both with "Go to Today". | must | existing | `app.routes.ts:143-152`, `pages/not-found.page.ts:33`, `pages/no-access.page.ts:50` | NN/g H9 |
| REQ-UX-NAV-10 | A ticker anywhere offers a one-tap Watch action that adds it to a watchlist. | should | new | No Watch button exists (only the price alert editor); listed as a later step | docs/design/ux-ease.md flow 6 |
| REQ-UX-NAV-11 | The shortcut list in docs/ui.md uses current page names (Dashboard, People, Strategies views) and no retired names. | should | partial | `docs/ui.md` Accessibility still lists `g h` Health, `g r` Users, `g w` Trial results, `g b` Leaderboard | docs/design/vocabulary.md |
| REQ-UX-NAV-12 | Filters, sort, tab and paging state live in the URL, so Back returns to the same view and a copied link opens it for another person with the same rights. | should | partial | Redirects keep the query (`app.routes.ts:10-13`); not inventoried per page | NN/g H3, H6 |
| REQ-UX-NAV-13 | A deep link that needs a sign-in (notification, Telegram, email) opens the target after sign-in and 2FA, and a link to something the person may not see shows "No access", never another person's data. | must | partial | `next` is kept (`core/auth/session.interceptor.ts:63-93`); Telegram and email link journeys not tested end to end | REQ-UX-XAREA-2 |

## 3. Today and the daily moments (TODAY)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-TODAY-1 | On a 390 x 844 phone, Today shows halt state, next trading run, waiting orders and the last trading run result in the first screen, with and without a halt. | must | existing | `tests/e2e/test_journeys_ux_today.py:164` | docs/design/ux-ease.md Targets |
| REQ-UX-TODAY-2 | "Waiting for you" sits directly under the page header whenever it has items. | must | existing | `pages/home/waiting-block.ts:44-66`, `tests/e2e/test_journeys_ux_today.py:164` | docs/design/ux-ease.md flow 1 |
| REQ-UX-TODAY-3 | One waiting order approves in 2 taps from Today. | must | existing | `tests/e2e/test_journeys_ux_today.py:185` | docs/design/ux-ease.md Targets |
| REQ-UX-TODAY-4 | A paper run of 3 orders approves in at most 3 taps from Today through the run ticket, code included. | should | existing | `pages/home/waiting-block.ts:62`, `tests/e2e/test_journeys_ux_today.py:202` | docs/design/ux-ease.md flow 2 |
| REQ-UX-TODAY-5 | The setup card folds to one line, "Get set up: N of M done", once the person has a portfolio and a follow, and leaves Today when required steps are done. | should | existing | `pages/home/setup-card.ts:25-32` | docs/design/vocabulary.md Today words |
| REQ-UX-TODAY-6 | The phone Orders tab opens Approvals while orders wait and Orders otherwise, from the same count as its badge. | must | existing | `shell/bottom-nav.ts:370`, `tests/e2e/test_journeys_ux_shell.py:132` | docs/design/ux-ease.md Navigation |
| REQ-UX-TODAY-7 | When the scheduler is stopped, the next-run sentence on Today says the run does not start until an admin restarts it, for every role. | must | partial | The admin rail chip exists (`shared/ui/session-strip.ts:215-224`); the Today sentence for traders and viewers is not covered by a test | docs/design/ux-ease.md flow 1 |
| REQ-UX-TODAY-8 | Today states data freshness in one sentence (last price date of held tickers) and warns when it is older than the last session. | should | new | Listed as the later "Data status block"; stale warnings are admin only today | docs/design/ux-ease.md flow 7, P12 |
| REQ-UX-TODAY-9 | Today largest contentful paint is 2.5 s or less on Fast 4G with 4x CPU, median of 5 loads. | should | partial | Measured once by hand at 2.1 s (docs/ui.md Lighthouse table, 2026-09-27); not in CI. See REQ-UX-PERF-1 | docs/design/ux-ease.md Targets; https://web.dev/articles/vitals |
| REQ-UX-TODAY-10 | A first-time user with no portfolio, no follow and an empty lake sees a Today that explains the next step in one sentence with one action, never empty cards, zero figures or an error. | must | partial | Setup card exists (`pages/home/setup-card.ts`); the empty-lake case on Today was not found in a test | NN/g H10; memory: no-broker path must work |
| REQ-UX-TODAY-11 | When the last trading run failed or partly failed, Today says so in the last-run line with the plain reason and a link to the run, for every role that follows that portfolio. | must | partial | Status words exist (`shared/status-words.ts`); a failed-run Today state was not found in a test | NN/g H9 |

## 4. Paper versus real money (MONEY)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-MONEY-1 | Every portfolio, broker and ticket shows a text mode stamp: dashed PAPER or BROKER PAPER, solid brass LIVE, muted READ ONLY. | must | existing | `shared/ui/mode-stamp.ts:64-79` | PRODUCT.md Principle 1 |
| REQ-UX-MONEY-2 | Brass appears only for real money: the LIVE stamp, live confirm, live frame, live figures and the live Stop ring. | must | existing | DESIGN.md The Brass Is Money Rule; `shared/ui/session-strip.ts:473` | DESIGN.md |
| REQ-UX-MONEY-3 | Every money confirmation is an order ticket with the mode stamp in its head row, and a live ticket gets the brass frame and brass button. | must | existing | `shared/ui/sheet.ts:15-35`, DESIGN.md Order Ticket | PRODUCT.md Capabilities |
| REQ-UX-MONEY-4 | A live run approval shows the LIVE stamp, the brass button and asks for the code every time. | must | existing | `tests/e2e/test_journeys_ux_today.py:231` | docs/design/ux-ease.md Decision log |
| REQ-UX-MONEY-5 | The words "live" and "real money" are used only for real money at a broker, never for strategy status or paper trading. | must | partial | The copy lint (`web/scripts/check-copy.mjs:47`) catches "go live" only; other uses of "live" are a review rule, not a check | docs/design/vocabulary.md The one rule |
| REQ-UX-MONEY-6 | The picked portfolio's mode stamp is visible on every page without scrolling, on every viewport. | must | existing | `shared/ui/session-strip.ts:149`, `tests/e2e/test_journeys_ux_shell.py:175` | https://helpcentre.trading212.com/hc/en-us/articles/360007380937 |
| REQ-UX-MONEY-7 | Sample data (the demo portfolio and the landing tape) is labelled as sample and never mixes with a real book. | must | existing | `pages/demo/demo.page.spec.ts:78`, `app.routes.ts:43` | PRODUCT.md Evidence on Hand |
| REQ-UX-MONEY-8 | Every order ticket, paper included, shows the estimated amount, the estimated costs and fees from the cost model, and the send-by time before confirm. | must | existing | "Costs and fees: about ..." on the manual order, suggested order and run approval tickets (`shared/ui/order-costs.ts`, `manual-ticket.page.spec.ts`, `ticket-actions.spec.ts`), from `execution/cost_estimate.py` (`tests/unit/test_order_cost_estimate.py`) on `ManualOrderResult`, `TicketView` and `OrderDraftView`; the run ticket keeps About and Send by | P18, P22; Owner UX8 (2026-12-06) |
| REQ-UX-MONEY-9 | Hide money amounts blurs every money figure, including the headline figure, and survives a reload. | should | existing | `core/privacy/privacy.service.ts:6-54` | docs/ui.md Smaller comforts |
| REQ-UX-MONEY-10 | Every money figure shows its currency (the portfolio's currency, or the instrument's for a quote), and totals across portfolios in different currencies name the conversion currency and the FX date. | must | partial | Per-portfolio currency is a product decision (memory: product completeness); a currency label on every figure was not verified | memory: product completeness decisions |
| REQ-UX-MONEY-11 | A ticket approved, rejected or expired elsewhere (another tab, Telegram, a halt, the send-by time) cannot be confirmed from a stale screen: the confirm answers "This was not done" with the reason and the list refreshes. | must | partial | 409 maps to "This was not done" (`core/http/api-error.ts:171-173`); no e2e test of a stale ticket | NN/g H5; P40 |
| REQ-UX-MONEY-12 | A money confirm button is disabled from the first tap until the answer, so a double tap never sends twice. | must | partial | Not inventoried across ticket, resume and manual order sheets | NN/g H5 |
| REQ-UX-MONEY-13 | A path-to-real-money view per portfolio lists, in order, every gate left between paper and live: paper days n of 20, a passing replay, go-live check, broker connected, the account checks in REQ-ACCT-REG-5, each live stage gate. Each item has its state and the one action that clears it. | should | new | Blockers exist per follow (`src/stonks/app/subscriptions.py:200-215`) and stage reports exist per portfolio (`stonks live stage report`). They are not joined in one view. | Intent review: journey paper to live, NN/g H1 |
| REQ-UX-MONEY-14 | The landing page's session strip shows the real US session (open, close, open or closed now, the next open) and the time now in the visitor's zone, from the exchange calendar with holidays and early closes. The sample day's replay is named as a replay with its own sample time and never sits on the real rail. | must | existing | `pages/landing/market-clock.spec.ts`, `pages/landing/landing.page.spec.ts` (the session strip, on the real clock), `tests/integration/app/test_api_schedule.py` (public `GET /api/schedule/market`) | Owner request (2026-12-07) |

## 5. Safety actions and confirmations (SAFE)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-SAFE-1 | Stop trading is in the first viewport of every route at 390 px and submits in 2 taps. | must | existing | `tests/e2e/test_journeys_ux_shell.py:175` | PRODUCT.md Principle 2 |
| REQ-UX-SAFE-2 | Stop trading shows once a person has something to stop (a broker portfolio or a trading follow), always for admins, and then stays. | must | existing | `shell/stop-visibility.ts:9-14` | docs/ui.md (FR-06) |
| REQ-UX-SAFE-3 | The Stop trading sheet names how many waiting orders it holds, for the chosen scope, before confirm. | must | existing | `shared/ui/kill-sheet.ts:264-280` (now "held and come back when you resume", REQ-UX-SAFE-4), `tests/e2e/test_journeys_ux_shell.py:247` | docs/design/ux-ease.md flow 3 |
| REQ-UX-SAFE-4 | Orders waiting for approval are held on Stop trading and come back on resume. | must | existing | Stop trading no longer cancels pending order drafts: `production/order_drafts.py` (`holding_halts`, `release_held_drafts`; held drafts cannot be approved and do not expire, resume gives back the time left), `app/halts.py` (`_release_drafts`); strategy tickets stay and `production/submit.py` holds them. Tests: `tests/unit/test_order_drafts.py`, `tests/integration/app/multiuser/test_order_drafts_api.py`, `pages/tickets/suggested-orders.spec.ts` | docs/design/ux-ease.md Later steps; Owner UX6: v1 (2026-12-06) |
| REQ-UX-SAFE-5 | Resuming a live book needs a reason, the typed words RESUME TRADING and a fresh code entered inside the ticket. | must | existing | `shared/ui/resume-sheet.ts:75`, `:360`; `shared/ui/resume-sheet.spec.ts:91` | P40, P41 |
| REQ-UX-SAFE-6 | A confirmation can require a typed phrase, and its confirm button stays disabled until the phrase matches. | must | existing | `shared/ui/confirm-dialog.ts:54-58`, `:85-88` | NN/g H5 error prevention |
| REQ-UX-SAFE-7 | Every status, risk or order change by a person asks for a reason, and paper resumes prefill it. | must | existing | docs/ui.md "Status changes need a reason"; DESIGN.md Resume Ticket | P41 |
| REQ-UX-SAFE-8 | A hold-to-confirm button works by mouse, touch and held Enter or Space, and every hold has a tap path with a typed phrase for people who cannot hold. | should | partial | `shared/ui/sheet-hold-button.ts:20-31` supports keyboard hold; no alternative to holding. Raised from could: a hold with no alternative fails WCAG 2.5.1 | WCAG 2.5.1, 2.2.1 |
| REQ-UX-SAFE-9 | A reversible action without money (remove from list, dismiss) offers Undo in a toast that stays at least 10 s. | should | partial | `core/notify/toast.service.ts:6-14`, `:36`; Undo is used in `pages/admin-users/admin-users.page.ts`, `pages/connections/statement-import.page.ts`, `pages/settings/system-settings.ts`, `shared/ui/ticker-input/ticker-input.ts`; other reversible actions not inventoried | NN/g H3 user control |
| REQ-UX-SAFE-10 | When Stop trading fails (offline, server error, timeout), the sheet stays open, says in one line that trading was NOT stopped, and offers Try again; it never shows a success state it did not get from the server. | must | partial | Generic error mapping exists (`core/http/api-error.ts`); no offline or failure test of the kill sheet (`shared/ui/kill-sheet.ts` has no offline handling) | P40; never stall bar |
| REQ-UX-SAFE-11 | After any money or safety action succeeds, the console names what happened in plain words (for example "Trading stopped for Growth. 3 waiting orders cancelled.") and the rail reflects it within 2 s. | must | partial | Toasts exist (`core/notify/toast.service.ts`); success copy per action and the 2 s bound are not tested | NN/g H1 |

## 6. Phone (PHONE)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-PHONE-1 | Below 768 px the chrome is a 52 px bar, the rail scrolls away and a 64 px bottom nav shows Today, Orders, Strategies, Portfolio and More. | must | existing | `shell/bottom-nav.ts:28-46` | DESIGN.md Navigation |
| REQ-UX-PHONE-2 | More is the phone site map with every group open, System first for admins. | must | existing | `shell/bottom-nav.ts:55-60`, `tests/e2e/test_journeys_ux_shell.py:153` | docs/design/ux-ease.md Navigation |
| REQ-UX-PHONE-3 | No page scrolls sideways at 360 to 430 px; wide content scrolls inside its own region. | must | existing | `tests/e2e/test_accessibility.py:110-117`, `tests/e2e/conftest.py:237-242` | DESIGN.md No Page Scroll Rule |
| REQ-UX-PHONE-4 | Every target is at least 44 x 44 px on phones and coarse pointers and at least 24 px elsewhere. | must | partial | Styles do this (docs/ui.md Mobile rules); the axe run uses its default options (`tests/e2e/conftest.py:315-319`, `Axe().run(page)`), and no test measures 44 px. See REQ-UX-A11Y-2 | WCAG 2.5.8; docs/design/ux-ease.md Targets |
| REQ-UX-PHONE-5 | Tables become stacked cards on phones with a set key column and figure. | must | existing | `shared/ui/data-table/data-table.ts:63`, `:127` | docs/ui.md Tables |
| REQ-UX-PHONE-6 | Dialogs become full-screen sheets with actions at the bottom, clear of the bottom nav and safe areas. | must | existing | docs/ui.md Mobile rules; `shared/ui/sheet.ts:15` | DESIGN.md |
| REQ-UX-PHONE-7 | Phone inputs use 16 px text so iOS does not zoom. | must | existing | docs/ui.md Accessibility; DESIGN.md Inputs | Apple HIG |
| REQ-UX-PHONE-8 | No information or action is reachable only by hover; help tips open on tap. | must | existing | `shared/ui/help-tip.ts:20-30`, `tests/e2e/test_journeys_ux_lab.py:121` | PRODUCT.md Accessibility |
| REQ-UX-PHONE-9 | Every journey e2e test runs at both 1280 x 800 and a phone viewport. | must | existing | `tests/e2e/conftest.py:6`, `:140-142` | memory: UI must be mobile-responsive |
| REQ-UX-PHONE-10 | Content reflows without loss at 320 CSS px wide (400% zoom on a 1280 px screen). | should | new | Tests stop at 375 x 812 and the rule names 360 px; 320 px is not checked | WCAG 1.4.10 |
| REQ-UX-PHONE-11 | The installed PWA can be unlocked on a phone with the device's biometrics or a passkey, which counts as the second factor (REQ-ACCT-MFA-9), instead of a full password plus code on every session (v1.x). | should | existing | `pages/login/login.page.html` (Use passkey or fingerprint), `core/auth/step-up-dialog.ts`, `pages/profile/profile-passkeys.ts`; T `login.page.spec.ts` `signs in with a passkey`, e2e `tests/e2e/test_journeys_account.py` `test_passkey_sign_in` | https://www.interactivebrokers.com/en/trading/ibkr-mobile.php (IB Key biometrics); Owner UX3, ACCT9 (2026-12-06) |
| REQ-UX-PHONE-12 | The console works in portrait and landscape and never locks orientation; a sheet open during rotation keeps its input. | should | new | No orientation test found | WCAG 1.3.4 |
| REQ-UX-PHONE-13 | Push notification permission is asked only after the person taps an action that needs it, never on first load, and a refusal leaves Telegram and email as plain alternatives. | must | partial | Notification settings exist (`shared/ui/notification-settings.ts`); prompt timing not verified | https://robinhood.com/us/en/support/articles/updating-your-notification-settings |

## 7. Pages and screen states (PAGE)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-PAGE-1 | Every page opens with one header: one H1, one standfirst sentence from data, and at most one primary action. | must | partial | One H1 per page is tested (`tests/e2e/test_accessibility.py:107`); standfirst and one primary action are a DESIGN.md rule with no check | DESIGN.md Layout |
| REQ-UX-PAGE-2 | Loading shows skeleton rows in the final shape with a screen reader label, never a page spinner. | must | existing | `shared/ui/states.ts:13-33` | docs/ui.md Lighthouse budget |
| REQ-UX-PAGE-3 | Empty shows the blank board mark, a title, one sentence and one action. | must | existing | `shared/ui/states.ts:111` | DESIGN.md Empty State |
| REQ-UX-PAGE-4 | A failed load shows the plain error message and "Try again" in place, reserving the same height. | must | existing | `shared/ui/states.ts:264-313`, docs/ui.md Layout shift | NN/g H9 |
| REQ-UX-PAGE-5 | A refreshed page keeps current values on screen while reloading and shows "Updated N ago". | should | existing | `shared/auto-refresh.ts:12-86` (`AUTO_REFRESH_MS = 60_000`) | NN/g H1 visibility |
| REQ-UX-PAGE-6 | Any load that has not answered in 15 s shows "Still loading" with Try again, and in 60 s turns into the error state. | must | existing | `shared/ui/states.ts:257-275,345` (15 s and 60 s clock, Try again) and `core/http/load-watch.ts:8-10,21,43` (every API read errors with `load_timeout` at 60 s, Try again resends waiting reads). Tests: `shared/ui/states.spec.ts` "loading is never endless", `core/http/load-watch.spec.ts` | never stall bar; NN/g H1 |
| REQ-UX-PAGE-7 | Long jobs (backfill, lab runs, retrains) show progress, a time estimate and Cancel, and survive a page reload. | must | existing | `shared/ui/job-progress.ts`, `shared/ui/live-progress.ts`, `core/jobs/jobs.service.ts`, `core/jobs/sse-parser.ts` | NN/g H1, H3 |
| REQ-UX-PAGE-8 | Nothing jumps as data arrives: cumulative layout shift stays under 0.1 on main pages. | should | partial | Measured by hand (docs/ui.md, CLS 0.002 to 0.064); not in CI. See REQ-UX-PERF-1 | https://web.dev/articles/cls |
| REQ-UX-PAGE-9 | Tables can export CSV and pick columns. | could | existing | `shared/ui/export-button.ts`, `shared/ui/columns-picker.ts` | docs/ui.md Tables |
| REQ-UX-PAGE-10 | A page whose sections load separately shows each section's own state (loaded, loading, empty, failed), and a partial result (some tickers or portfolios failed) says how many are missing and which, never a silent short list. | must | partial | Section states exist (`shared/ui/states.ts`); a "partly loaded" pattern is not shared | never crash bar; CLAUDE.md soft fail per ticker |
| REQ-UX-PAGE-11 | A form keeps every typed value when the save fails, marks the failing fields, and moves focus to the first one. | must | partial | Field errors exist (`core/http/api-error.ts:255`); focus on the first failing field not verified across forms | WCAG 3.3.1, 3.3.3 |
| REQ-UX-PAGE-12 | Leaving a page with unsaved changes (Studio, settings, a ticket with typed reason) asks to keep or discard them. | should | new | No `canDeactivate` guard found in `app.routes.ts` | NN/g H3, H5 |
| REQ-UX-PAGE-13 | Long lists (orders, trades, journal, audit, screener results) page or virtualise so a list of 10 000 rows opens in under 2 s and scrolls without dropped input; the page states the total count. | should | partial | `shared/ui/data-table/` exists; no stated row cap or large-list test | REQ-UX-PERF-2 |

## 8. Words, errors and vocabulary (COPY)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-COPY-1 | Every word people read comes from docs/design/vocabulary.md and the glossary, on every surface (console, notifications, Telegram, assistant, CLI help, docs). | must | partial | Console is linted by `npm run lint` (`web/package.json:11`, `web/scripts/check-copy.mjs`); `web/public/manifest.webmanifest` description still says "run ticks and backtests"; CLI, Telegram and MCP text is not linted | docs/design/vocabulary.md |
| REQ-UX-COPY-2 | Error titles are plain by status: Check what you entered, Sign in again, You do not have access to this, This needs a code from your authenticator app, This no longer exists, This was not done, Too many tries, Stonks is busy. Try again in a minute, Something went wrong on the server. Try again. | must | existing | `core/http/api-error.ts:161-179`, `tests/e2e/test_journeys_ux_shell.py:286` | docs/design/ux-ease.md Copy rules |
| REQ-UX-COPY-3 | Field errors use the field's words ("Fill in Start date."), never an API name or HTTP status name. | must | existing | `core/http/api-error.ts:255` | docs/design/ux-ease.md Copy rules |
| REQ-UX-COPY-4 | No internal id (`sub_`, `pf_`, `tk_`, hex) appears in text people read. | must | partial | Rule stated; enforced only for the cases in ux-ease; not in `check-copy.mjs` | docs/design/ux-ease.md Copy rules |
| REQ-UX-COPY-5 | Run and check states use one word each: Done, Partly done, Failed, Passed, Not enough data yet, Running, Waiting, Cancelled, Skipped. | must | existing | `shared/status-words.ts`, `shared/check-status.ts` | docs/design/vocabulary.md Status words |
| REQ-UX-COPY-6 | Copy is sentence case with no em dashes, and plurals follow the number. | must | partial | DESIGN.md Typography rules; `check-copy.mjs` checks system words, CLI and config text, not case, dashes or plurals | PRODUCT.md |
| REQ-UX-COPY-7 | A missing value is an en dash, never "n/a" or "0". | must | existing | `core/format/format.ts:14` (`MISSING`) | DESIGN.md Typography |
| REQ-UX-COPY-8 | Every status pill carries a glyph and text so state never rests on colour alone. | must | existing | `shared/ui/status-pill.ts:54`, DESIGN.md Chips | WCAG 1.4.1 |
| REQ-UX-COPY-9 | A ticker shown to a trader carries the instrument name on first mention in a view, so the vendor access key (`AAPL.US`) is never the only label. | should | partial | Tickers render as mono tags (`.ticker`); names are shown on some pages only | CLAUDE.md vendor-agnostic schemas |
| REQ-UX-COPY-10 | Server-side plain errors (`jobs.error`, `lab_runs.error`) are shown to everyone; the raw `error_detail` is shown to admins only, behind a "Details" fold with Copy. | must | partial | Split is a schema rule (CLAUDE.md Error columns); `shared/ui/job-failure.ts` exists; role gating of the detail fold not verified | CLAUDE.md Schemas |
| REQ-UX-COPY-11 | Every failure message says what the person can do next (Try again, Sign in again, ask an admin, fix a named field), never only what went wrong. | must | partial | Titles exist (REQ-UX-COPY-2); next-step text per error is not inventoried | NN/g H9 |
| REQ-UX-COPY-12 | The pages in the first-session journey (landing, sign-up, Today, demo, strategies, follow dialog, alerts) use no term outside the glossary without a help tip. The copy lint holds a list of words a newcomer must not meet bare: shadow, tick, survival suite, deflated Sharpe, PBO, notify, approve, auto, stage gate. | should | new | Glossary exists (`web/src/app/core/help/glossary.ts`). The lint checks system words only (`check-copy.mjs`). | Intent review: PRODUCT.md Principle 5 |

## 9. Help and onboarding (HELP)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-HELP-1 | A glossary page explains every metric and system term in one plain sentence each, grouped, with deep links. | must | existing | `core/help/glossary.ts` (123 terms), `pages/help/glossary.page.ts:81-88` | NN/g H10 |
| REQ-UX-HELP-2 | A "?" help tip next to a metric label opens its sentence on tap and links to the glossary entry. | must | existing | `shared/ui/help-tip.ts:20-30` | NN/g H10 |
| REQ-UX-HELP-3 | Help is reachable from the same place on every page. | must | partial | Help sits in the Account menu and palette (`shell/nav-items.ts:281-284`); not on the phone bottom bar or page headers | WCAG 3.2.6 |
| REQ-UX-HELP-4 | Help has task pages (approve orders, stop trading, test an idea, go live, no-broker alerts) as well as the glossary. | should | new | Only the glossary exists (`pages/help/`); "split Help into topic pages" is a later step | docs/design/ux-ease.md Later steps |
| REQ-UX-HELP-5 | A first-run guide ("Get set up") walks a new trader through account protection, a paper portfolio, a watchlist, a follow and alerts, no-broker path first. | must | existing | `pages/welcome/welcome-steps.ts:5-31`, `tests/e2e/test_journeys_workspace.py:26` | memory: no-broker path must work |
| REQ-UX-HELP-6 | Admins see install checks (data key, first load, strategies, backups, scheduler), each with where to fix it. | must | existing | `pages/welcome/welcome-steps.ts:34-56`, `tests/e2e/test_journeys_workspace.py:79` | docs/operations.md |
| REQ-UX-HELP-7 | A new person can open a demo portfolio with sample data to see the product before following anything. | should | existing | `pages/demo/demo.page.spec.ts:78-81` | docs/ui.md Smaller comforts |
| REQ-UX-HELP-8 | An admin can invite a person by a one-time sign-in link instead of handing over a password. This covers admin-created accounts only; anyone else registers through sign-up (REQ-ACCT-REG-1). | should | new | Add person creates the account directly; invite link is a later server step | docs/design/ux-ease.md flow 8; Intent review |
| REQ-UX-HELP-9 | The cheat sheet (`?`) lists every shortcut the person may use. | could | existing | `shared/ui/shortcut-help.ts`, docs/ui.md Accessibility | NN/g H7 |
| REQ-UX-HELP-10 | A first-time user goes from first sign-in to a paper portfolio following one strategy with Telegram or push alerts on in at most 10 taps and 5 minutes, without a broker. | must | partial | Steps exist (`pages/welcome/welcome-steps.ts`); no tap or time budget is tested | memory: no-broker path must work |
| REQ-UX-HELP-11 | The first sign-in forces 2FA enrolment before any other page, shows recovery codes once with Copy, and says plainly they will not be shown again. | must | partial | 2FA is mandatory (memory: accounts policy); `shared/ui/one-time-secret.ts` exists; the forced-first-step journey was not verified | memory: accounts policy decisions |
| REQ-UX-HELP-12 | A person who registers reaches a paper portfolio following one strategy with Telegram or push alerts without any admin action. From Create account to first alert set up (email round trip included) takes at most 10 minutes and 15 taps on a phone. | must | new | HELP-10 starts at first sign-in. With a viewer default, ID-14 shows the portfolio and follow steps cannot be done. | Intent review: owner correction, memory "No-broker path must work"; Owner S1: trader is the default role, so no admin step is needed (2026-12-06) |

## 10. Roles (ROLE)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-ROLE-1 | The console reads one permission policy per role (viewer, trader, admin) generated from the API's route permissions. | must | existing | `core/auth/permissions.ts:26-31`, `core/auth/route-permissions.gen.ts`, `web/package.json` (`api:generate`) | CLAUDE.md One service layer |
| REQ-UX-ROLE-2 | System pages are guarded for admins in the router as well as hidden in the nav. | must | existing | `app.routes.ts:47-51`, `:113-123`; `shell/nav-items.ts:195-252` | docs/ui.md Permissions |
| REQ-UX-ROLE-3 | A viewer sees no setup card, no follow prompts and no Approve buttons. | must | existing | `tests/e2e/test_journeys_ux_today.py:271` | docs/design/ux-ease.md flow 1 |
| REQ-UX-ROLE-4 | Add person shows one line per role with Trader preselected. | must | existing | `tests/e2e/test_journeys_ux_shell.py:313` | docs/design/vocabulary.md Roles |
| REQ-UX-ROLE-5 | Axe and phone-width checks run on every page for admin and trader. | must | existing | `tests/e2e/test_accessibility.py:20-100`, `:130-150` | WCAG 2.2 AA |
| REQ-UX-ROLE-6 | Axe and phone-width checks also run on every page a viewer can open. | should | new | `tests/e2e/test_accessibility.py` has no viewer list | derived from REQ-UX-ROLE-5 |
| REQ-UX-ROLE-7 | A viewer sees a quiet "Viewer: sees everything, changes nothing" line in the account menu, and a disabled or hidden action names its reason in one line where it would be. | should | existing | Account menu line "Viewer: sees everything, changes nothing." (`web/src/app/shell/account-menu.ts`, `account-menu.spec.ts`); per-action reasons in `shared/ui/permission-note.ts` | NN/g H1; docs/design/vocabulary.md Roles; Owner UX5: yes (2026-12-06) |
| REQ-UX-ROLE-8 | A trader never sees another person's portfolios, figures or names, and an admin sees totals only. | must | partial | API enforces ownership; console screens for admin totals were not checked here, and no e2e test signs in as a second trader | memory: accounts policy decisions |
| REQ-UX-ROLE-9 | When an admin changes a person's role or disables them, the person's open console drops the lost pages and actions on the next request, showing "You do not have access to this" once, never a broken page. | should | partial | 403 maps to the plain title (`core/http/api-error.ts:165-168`); live role change while signed in is not tested | REQ-UX-ROLE-1 |
| REQ-UX-ROLE-10 | Every action hidden or disabled by role names the role it needs and offers "Request trader access". The request notifies admins, shows its state (sent, granted, declined with reason) in the profile, and can be sent once a week. | must | new | `web/src/app/shared/ui/permission-note.ts` says "Admins only." and offers no request path | Intent review: NN/g H1, H3 |

## 11. Accessibility (A11Y)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-A11Y-1 | Every page passes axe-core with no violations on desktop and phone, with an empty known-violations list. | must | existing | `tests/e2e/test_accessibility.py:130`, `tests/e2e/conftest.py:79` (`KNOWN_AXE = {}`) | WCAG 2.2 AA |
| REQ-UX-A11Y-2 | The axe run enables the WCAG 2.2 AA rule tags explicitly (`wcag2a`, `wcag2aa`, `wcag21aa`, `wcag22aa`, including `target-size`), and a test asserts those options. | must | new | `tests/e2e/conftest.py:315-319` calls `Axe().run(page)` with no options. Whether the axe default set already runs `target-size` was not confirmed; the requirement is the explicit option either way | https://www.w3.org/WAI/standards-guidelines/wcag/new-in-22/ |
| REQ-UX-A11Y-3 | Text and UI colours meet 4.5:1 and 3:1 in both themes, including brass for LIVE. | must | existing | docs/ui.md Accessibility (checked per token); axe colour-contrast runs on every page (REQ-UX-A11Y-1) | WCAG 1.4.3, 1.4.11 |
| REQ-UX-A11Y-4 | Loading uses `role="status"`, errors `role="alert"`, each toast is its own live region, and error toasts stay until dismissed. | must | existing | `shared/ui/states.ts:24`, `core/notify/toast.service.ts:6-9` (`error: null`) | WCAG 4.1.3, 2.2.1 |
| REQ-UX-A11Y-5 | All motion stops under reduced motion, and forced-colours mode keeps the focus ring. | must | existing | `web/src/styles/_base.scss:341`, docs/ui.md Accessibility | WCAG 2.3.3 |
| REQ-UX-A11Y-6 | Sign-in supports password managers and pasting (autocomplete set, codes can be pasted) and needs no puzzle. | must | existing | `pages/login/login.page.html:73`, `:97`, `:198` | WCAG 3.3.8 |
| REQ-UX-A11Y-7 | Every drag action (chart pan, list reorder) has a single-pointer alternative. | must | partial | Charts use tap and hold for the crosshair (docs/ui.md Charts); no inventory of drag actions | WCAG 2.5.7 |
| REQ-UX-A11Y-8 | A form never asks again for something entered earlier in the same flow; the lab form remembers its last inputs. | should | existing | docs/design/ux-ease.md flow 4; `tests/e2e/test_journeys_ux_lab.py:60` | WCAG 3.3.7 |
| REQ-UX-A11Y-9 | Before the 12-hour idle session ends, the console warns 2 minutes ahead with "Stay signed in", and unsent form input is kept across the re-sign-in. | should | partial | "Still there?" with Stay signed in 2 minutes before the idle sign-out, activity shared across tabs, and a line on the sign-in page (`core/auth/idle.service.ts`, `shell/idle-warning.ts`, specs; `MeView.idle_sign_out_seconds` in `tests/integration/app/test_api_auth.py`). Gap: unsent form input is not kept across a sign-out that does happen | WCAG 2.2.1, 2.2.5; Owner UX2: 12 h idle, 7 days, warn 2 minutes ahead (2026-12-06) |
| REQ-UX-A11Y-10 | The headline figure is read once by screen readers, not digit by digit. | must | existing | DESIGN.md Headline Figure ("Screen readers hear the figure once"), `shared/ui/flap-figure.ts`, `shared/ui/flap-figure.spec.ts` | WCAG 1.3.1 |
| REQ-UX-A11Y-11 | Every journey that moves money or stops trading (approve, reject, Stop trading, resume, manual order) completes by keyboard alone, with focus trapped in the open sheet and returned to the opener on close. | must | partial | Sheets exist (`shared/ui/sheet.ts`); no keyboard-only e2e journey found | WCAG 2.1.1, 2.4.3 |
| REQ-UX-A11Y-12 | The live countdown and auto-refreshed figures do not flood screen readers: the countdown is not a live region, and refreshed figures announce only on a state change (halt, run done). | should | partial | Not verified in `shared/ui/session-strip.ts` | WCAG 4.1.3, 2.2.2 |
| REQ-UX-A11Y-13 | Text resized to 200% (browser zoom) loses no content or action on desktop. | should | new | Not tested | WCAG 1.4.4 |
| REQ-UX-A11Y-14 | Authenticator enrolment names desktop and password-manager authenticators as well as phone apps, and shows the secret as text with Copy, so a person without a smartphone or unable to scan a code can enrol. | should | partial | The secret is shown as text (REQ-ACCT-UX-1). Desktop options are not named. | Intent review: WCAG 3.3.8, inclusive design |

## 12. Design system (DS)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-DS-1 | Pages read tokens only: no raw hex, pixel font sizes, shadows or z-index values. | must | partial | Rule in DESIGN.md Do's; no lint found that enforces it (`web/package.json` has no stylelint) | DESIGN.md |
| REQ-UX-DS-2 | Every price, quantity, percent, time and countdown is Martian Mono with tabular digits; only the headline figure uses Archivo Condensed. | must | existing | DESIGN.md Typography; `.num`, `.ticker`, `shared/ui/flap-figure.ts` | DESIGN.md Mono Figure Rule |
| REQ-UX-DS-3 | Buy and sell use the shared side tag (solid B, outlined S) with "Buy" or "Sell" for screen readers, on every surface. | must | existing | `shared/ui/side-tag.ts`, `shared/ui/side-tag.spec.ts` | DESIGN.md Side Tag |
| REQ-UX-DS-4 | Light theme by default, dark under the OS preference or a forced choice. | should | existing | `core/theme/theme.service.ts:10-33` | DESIGN.md Overview |
| REQ-UX-DS-5 | No text is smaller than 11 px. | must | partial | Token floor `--text-2xs`; no automated check | DESIGN.md Eleven Pixel Floor Rule |
| REQ-UX-DS-6 | Numbers, dates and times follow the person's chosen locale, time zone and date style (ISO by default). | must | existing | `core/format/format.ts:16-39`, `shared/ui/display-prefs.ts:9-12` | docs/ui.md Formatting and copy |
| REQ-UX-DS-7 | Every market time (open, close, trading run, order send-by) shows in the person's time zone, and its tooltip gives the exchange's local time, so a European trader never converts US hours. | should | existing | Market times in the person's zone with an "Exchange time" tooltip: session rail, day spine and the run ticket's Send by (`core/format/format.ts` `exchangeTime`, `session-strip.spec.ts`, `day-spine.spec.ts`, `ticket-actions.spec.ts`); the zone comes from `MarketSessionsView.time_zone` and `TicketView.exchange_time_zone` (`tests/unit/test_scheduling_calendar.py`, `tests/integration/app/multiuser/test_tickets_api.py`) | docs/design/ux-ease.md Later steps; user rule (Europe/Berlin); Owner UX4 (2026-12-06) |
| REQ-UX-DS-8 | Gains and losses carry a sign (+ or minus) as well as colour, and the colour pair passes for red-green colour blindness. | must | partial | Status pills follow WCAG 1.4.1 (REQ-UX-COPY-8); signed figures not verified on every P&L view | WCAG 1.4.1 |

## 13. Never crash, never stall, point in time (RESIL)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-RESIL-1 | Offline, the shell shows "You're offline" instead of the page and never shows cached API figures. | must | existing | `shell/shell.html:55-59`, `shared/ui/offline-page.ts`, `core/pwa/connectivity.service.ts:23-31`, `web/ngsw-config.json` (app shell only) | docs/ui.md Install and notifications |
| REQ-UX-RESIL-2 | Offline, the rail still shows the last known halt state with its time and the mode stamp, and Stop trading says it needs a connection (and names Telegram as the other way to stop) instead of failing silently. | must | partial | Rail stays rendered; `shared/ui/kill-sheet.ts` has no offline handling. See REQ-UX-SAFE-10 | never stall bar |
| REQ-UX-RESIL-3 | An error inside one page section never blanks the shell or other sections; an uncaught error shows one plain toast with Reload and is logged. | must | partial | Section-level error states exist (`shared/ui/states.ts:264`); confirmed no custom `ErrorHandler` in `web/src/app` | never crash bar |
| REQ-UX-RESIL-4 | An expired session sends the person to sign-in and back to the same address afterwards. | must | existing | `core/auth/session.interceptor.ts:63-93` (`next`) | NN/g H3 |
| REQ-UX-RESIL-5 | An open console finds a new app version on start, on focus and every 5 minutes, says so with a toast and reloads into it after a short notice, never while a form has unsaved changes or a field has focus; a broken app cache reloads the same way. `index.html` and the service worker files are never served from the HTTP cache. | should | existing | `core/pwa/app-update.service.ts`, `app-update.service.spec.ts`, `api/static.py` (`NO_CACHE_FILES`), `tests/integration/app/test_api_static_pwa.py`, DESIGN.md Toasts ("Reload") | docs/ui.md PWA; owner report of a stale console (2026-12-08) |
| REQ-UX-RESIL-6 | Every figure on Today, Insights and strategy pages states the date it is as of, and a figure built from data later than that date is never shown. | must | partial | Today names the last session ("On Friday 4 Dec"); other pages show "Updated N ago" (fetch time), not data as-of | P12 |
| REQ-UX-RESIL-7 | A lab result shows its data window and the date the data was read, so a rerun with restated data reads as a different result. | should | partial | `stonks lab verify` reports drift (CLAUDE.md); the console result view was not checked for this | P12 |
| REQ-UX-RESIL-8 | The console stays usable when the scheduler, the assistant model, the broker or a data source is down, with one plain line naming what is down and since when. | must | partial | Scheduler chip exists (`shared/ui/session-strip.ts:215`); assistant, broker and data source down states are not centralised | never stall bar |
| REQ-UX-RESIL-9 | A write that fails with a network error is never retried automatically for money actions; the person sees whether the server got it (by re-reading the ticket or order) before being offered Try again. | must | existing | `core/http/write-outcome.ts:64` reads `GET /api/requests/{key}` (`api/routers/requests.py:55`, `app/idempotency.py:111`) instead of resending. Done shows the result, refused shows the refusal, and running, not received or unknown each say so (`core/http/api-error.ts:47`). Tests: `core/http/write-outcome.spec.ts`, `core/http/load-watch.spec.ts` "never times out or resends a write", `tests/integration/app/test_api_request_outcome.py` | P40; NN/g H5 |
| REQ-UX-RESIL-10 | Times and countdowns are computed from server time, so a phone clock that is off by minutes never shows a wrong countdown or send-by time. | should | new | Countdown ticks on the device clock (`shared/ui/session-strip.ts`); no server offset found | never stall bar |

## 14. Screen states inventory (STATE)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-STATE-1 | Every page and section has a written state inventory covering first use, empty, loading, slow, partial, stale, error, no access, offline and success, and each state has a component test or an e2e check. | should | new | States exist as components (`shared/ui/states.ts`); no per-page inventory | NN/g H1, H9 |
| REQ-UX-STATE-2 | Stale data reads as stale: a figure whose source data is older than its freshness limit (prices older than the last session, a broker sync older than its interval) carries an orange "As of <date>" mark and a sentence saying why, for every role. | must | partial | Stale warnings are admin only today (REQ-UX-TODAY-8); `shared/ui/data-table/data-table.html` has a stale style | P12 |
| REQ-UX-STATE-3 | A "no broker" person sees every page work with the simulated book and Telegram or push alerts, and no page shows a broker error or a broker-only empty state as a failure. | must | partial | `shared/ui/no-book.ts` exists; a full no-broker page sweep is not tested | memory: no-broker path must work |
| REQ-UX-STATE-4 | A halted portfolio's pages show the halt (scope, reason, since when, who) at the top of each page that could act on it, and every action that the halt blocks is disabled with "Trading is stopped for <portfolio>". | must | partial | Rail shows halt (REQ-UX-SHELL-8); per-action disabled reason not inventoried | P40 |
| REQ-UX-STATE-5 | The sign-up states are drawn: verification link expired ("This link has expired. Send a new one."), link already used while signed in (go to Today), link already used while signed out (go to sign-in), sign-up closed mid-form (the typed values stay and the closed message shows), account pending deletion at sign-in ("Your account will be deleted on <date>. Keep it?"). | must | new | none | Intent review: NN/g H9; Owner S5: modes are Open, Approval and Closed (2026-12-06) |

## 15. Security and privacy in the console (SEC)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-SEC-1 | Sensitive writes (live approvals, resume, role changes, broker connect, API keys) ask for a fresh authenticator code in a prompt, then retry the same request once, and a cancelled prompt leaves nothing done. | must | existing | `core/auth/session.interceptor.ts:34-38`, `:78`; `core/auth/step-up.service.ts`; `shell/shell.html:63-73` | P41; memory: 2FA mandatory |
| REQ-UX-SEC-2 | Secrets (API tokens, recovery codes, broker keys) are shown once with Copy, never again, never in a URL, toast, log or export. | must | partial | `shared/ui/one-time-secret.ts` exists; "never in a toast, log or export" is not checked | CLAUDE.md secrets rule |
| REQ-UX-SEC-3 | A person can see their own signed-in sessions (device, place by IP country, last seen) and sign out every other session in one action. | must | existing | Profile, Signed-in devices (`web/src/app/pages/profile/profile-sessions.ts`) over `GET /api/auth/sessions`, `POST /api/auth/sessions/sign-out-others`, `DELETE /api/auth/sessions/{id}`; T `tests/integration/app/test_api_account_security.py`, `profile-sessions.spec.ts`. Place is the network kind from the address (This computer, Tailscale, Home network, Internet): there is no geo-IP database, so no country | https://www.interactivebrokers.com/en/trading/ibkr-mobile.php; Intent review (was should); Owner UX10: v1 (2026-12-06) |
| REQ-UX-SEC-4 | After 5 failed sign-ins or codes, sign-in says "Too many tries. Wait N minutes." with the minutes, and never says whether the email exists. | must | partial | 429 maps to "Too many tries" (`core/http/api-error.ts:174-175`); the wait time and no-enumeration copy were not verified | OWASP ASVS V2 |
| REQ-UX-SEC-5 | Hide money amounts also hides amounts in the browser tab title, notifications shown in the console and the app switcher preview on phones. | could | new | `core/privacy/privacy.service.ts` blurs on-page figures only | docs/ui.md Smaller comforts |
| REQ-UX-SEC-6 | The console runs under a strict Content Security Policy with no inline script, and a test fails a build that breaks it. | must | existing | `web/package.json:11` runs `scripts/check-csp.test.mjs` in lint | docs/ui.md Security |
| REQ-UX-SEC-7 | Signing out, or an admin disabling a person, ends every session of that person within 1 minute, and a cached page shows nothing after it. | must | partial | Sign out reloads (`shell/shell.ts:132-135`); server-side revoke timing not checked here | memory: accounts policy decisions |

## 16. Audit and history in the console (AUDIT)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-AUDIT-1 | Every strategy, portfolio, halt and live stage shows its change history (what, who, when, reason) on its own page, newest first, from the append-only tables. | must | partial | `status_changes`, `audit_log`, `live_stage_changes` exist (CLAUDE.md Schemas); `registry history` is CLI; a console history view per object was not verified | P41 |
| REQ-UX-AUDIT-2 | Admins can browse and filter the audit log (person, action, object, date) and export it as CSV. | must | existing | System, Audit log (`web/src/app/pages/admin-audit/admin-audit.page.ts`) over `GET /api/audit`, `/api/audit/facets`, `/api/audit/export` (`src/stonks/app/audit_log.py`, admins only: `audit.read`); T `tests/integration/app/test_api_account_security.py`, `admin-audit.page.spec.ts` | P41; Intent review (was should); Owner UX11: v1 (2026-12-06) |
| REQ-UX-AUDIT-3 | A trader can see every order ticket they approved or rejected, with the code-confirmed time and the reason, for at least the retention period. | must | partial | Tickets pages exist (`pages/tickets/`); history range and reason display not verified | P41 |
| REQ-UX-AUDIT-4 | Console-edited settings show who changed each value, when, why, and the value before, and offer Reset with a reason. | should | existing | `pages/settings/system-settings.ts`; CLAUDE.md Settings (`settings_overrides`, `stonks settings reset --reason`) | P41 |

## 17. Performance budgets (PERF)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-PERF-1 | Lighthouse runs in CI on Today, Portfolio and Strategies at phone settings, together with a 320 px reflow check, and warns (without failing the build) when LCP exceeds 2.5 s, CLS 0.1, total blocking time 200 ms, or a page scrolls sideways at 320 px. | should | existing | `perf` job in `.github/workflows/e2e.yml` runs `tests/e2e/perf_check.py` (Lighthouse, Fast 4G and 4x CPU, median of 3, plus the 320 px reflow check) and only warns (`tests/unit/test_console_perf.py`) | https://web.dev/articles/vitals; Owner UX7 (2026-12-06) |
| REQ-UX-PERF-2 | Interaction to next paint stays under 200 ms for opening a sheet, switching portfolio and typing in a filter, on a 4x CPU slowdown. | should | new | Not measured | https://web.dev/articles/inp |
| REQ-UX-PERF-3 | The initial bundle stays under 600 kB (warning) and 1 MB (error), and each component's styles under 16 kB; the build fails past the error limits. | must | existing | `web/angular.json:44-59` (`budgets`) | docs/ui.md Lighthouse budget |
| REQ-UX-PERF-4 | A tap on any action shows feedback (pressed state, spinner on the button or a skeleton) within 100 ms, and an action longer than 1 s says what it is doing. | must | partial | Not inventoried; long jobs covered by REQ-UX-PAGE-7 | NN/g response times |
| REQ-UX-PERF-5 | The landing page paints its headline without waiting for the background animation, and the animation adds no main-thread long task after first paint: its WebGL work runs in a worker where the browser allows, text bundles go out gzipped with a one-year cache on hashed names, and the service worker installs only after load. | should | existing | Lighthouse 12.8 on the scratch stack, median of 3 (2026-12-07): mobile 40 to 89, LCP 8.9 s to 3.4 s, TBT 1052 to 56 ms; desktop 86 to 99, LCP 1.7 s to 0.8 s, TBT 198 to 0 ms. `order-flow/motion.spec.ts`, `tests/integration/app/test_api_static_pwa.py`, `core/pwa/sw-registration.spec.ts`. Not in CI (REQ-UX-PERF-1). | Owner request (2026-12-07); https://web.dev/articles/vitals |

## 18. Figures people can trust (DATA)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-DATA-1 | The same figure (portfolio value, day P&L, position count) is identical on Today, Portfolio, the rail and notifications for the same as-of time, because every surface reads the same API field. | must | partial | One service layer (CLAUDE.md); no cross-page consistency test | P12; CLAUDE.md One service layer |
| REQ-UX-DATA-2 | Rounding is display only: money to the currency's minor unit, percents to 2 places, quantities to the instrument's lot size, and totals are computed from unrounded values. | must | partial | Formatters exist (`core/format/format.ts`); rounding rules per type are not written down | DESIGN.md Typography |
| REQ-UX-DATA-3 | Backtest and paper figures are labelled as such wherever they sit next to live figures, and are never summed with live money. | must | partial | Mode stamps (REQ-UX-MONEY-1); mixed sums not checked | PRODUCT.md Principle 1 |
| REQ-UX-DATA-4 | Day change uses the previous session close of the instrument's own exchange, and says "since <time>" when the session has not closed. | should | partial | `core/format/day-change.ts` exists; exchange and label not verified | P12 |
| REQ-UX-DATA-5 | Every strategy return shown to someone other than its builder is labelled Backtest, Paper or Live, with its period, on every surface (strategy pages, leaderboard, notifications, assistant answers). | must | new | REQ-LAB-UI-5 covers lab results only | Intent review: PRODUCT.md Evidence on Hand |

## 19. Interactions with other areas (XAREA)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-UX-XAREA-1 | Orders drafted by the assistant appear as normal order tickets with the same mode stamp, checks and code prompt, marked "Drafted by the assistant", and never send without the person's confirm. | must | partial | Assistant drafts orders only (CLAUDE.md Other blocks); the ticket label was not verified | assistant chat requirements |
| REQ-UX-XAREA-2 | Every notification (push, Telegram, email) links to the exact console page and item, and that page shows the same facts the notification stated. | must | partial | Old links redirect (REQ-UX-NAV-5); fact match is not tested | https://robinhood.com/us/en/support/articles/updating-your-notification-settings |
| REQ-UX-XAREA-3 | An action taken in Telegram or the CLI (approve, stop, resume) shows in the console with its source named ("Approved in Telegram"), pushed over server-sent events, and within 30 s by polling when the event stream is down. | should | partial | Pushed and polled like halts (REQ-UX-SHELL-15; `core/tickets/ticket-count.service.ts` reads again on `tickets` and `drafts` events). A Stop trading turned on outside the console names its source in the rail ("Trading stopped in Telegram", `HaltView.source`, `core/halts/halt-view.ts` `haltSourceText`). Gap: the source of an approval and of a resume is not shown yet (`HaltView.cleared_source` is served) | P41; Owner UX9 (2026-12-06) |
| REQ-UX-XAREA-4 | The console reads all role, permission and route rules from the API; no business rule (limits, risk checks, go-live gates) is computed only in the browser. | must | existing | `core/auth/route-permissions.gen.ts`; CLAUDE.md thin transports | CLAUDE.md One service layer |
| REQ-UX-XAREA-5 | A price alert, screen alert or signal notification opens the ticker page with the triggering rule highlighted. "Place order" there opens the manual order ticket prefilled with ticker and picked portfolio, with its mode stamp, side and quantity left empty. The ticket shows the alert's price and time next to the current reference price and its as-of time. | must | partial | REQ-NOTIF-PRICE-10 links to the alert list. The ticket does not show the alert's price. | Intent review: journey alert to chart to order, P12 |
| REQ-UX-XAREA-6 | An assistant answer that names a security or a strategy action shows the data source and as-of date and one line saying it is not advice. The assistant never speaks of itself as a person with opinions about returns. | should | new | See also [assistant-chat.md](assistant-chat.md) (CHAT-GRND, CHAT-SAFE) | Intent review: Intent anti-pattern catalog (AI anthropomorphism) |

## Conflicts resolved

- Note: "never crash, never stall" is P49 in `docs/principles.md` (PR #101), applied here through REQ-UX-PAGE-6 and RESIL. Owner decisions of 2026-12-06 are in [decisions.md](decisions.md).
- Note: PRODUCT.md says Stop trading is always one step away; `shell/stop-visibility.ts` hides it for a new trader with nothing to stop. Kept as built: there is nothing to stop, and it shows for good once there is (REQ-UX-SAFE-2).
- Note: DESIGN.md says the rail shows "Scheduler stopped" (no role named); ux-ease says admins only, with traders getting the sentence on Today. ux-ease is newer and wins. REQ-UX-SHELL-7 now names admins, REQ-UX-TODAY-7 covers everyone.
- Note: `app.routes.ts:55` comments that the Dashboard "folded into System > Overview", but the nav and vocabulary call it Dashboard. Vocabulary wins; the comment is stale.
- Note: docs/ui.md lists shortcuts under retired names (Health, Users, Trial results, Leaderboard). Vocabulary wins (REQ-UX-NAV-11).
- Note: the PWA manifest says "run ticks and backtests". Vocabulary wins: "trading runs" and "tests" (REQ-UX-COPY-1).
- Note: docs/ui.md says the phone rule is 360 to 430 px; WCAG reflow is 320 px. 360 stays the design target, 320 is a should check (REQ-UX-PHONE-10).
- Note: Robinhood-style one-tap trading was considered and rejected; Stonks keeps the ticket on every money action (PRODUCT.md Principle 2), and speed comes from fewer taps to the ticket (REQ-UX-TODAY-3, 4).
- Note (review): the draft's REQ-UX-COPY-2 list did not match the code. `core/http/api-error.ts:161-179` maps 429 to "Too many tries", 503 to "Stonks is busy. Try again in a minute" and 403 `step_up_required` to "This needs a code from your authenticator app". The row now follows the code.
- Note (review): REQ-UX-MONEY-5 and REQ-UX-COPY-6 were marked existing on the strength of the copy lint, but `check-copy.mjs` checks system words, CLI text and "go live" only. Both are partial.
- Note (review): REQ-UX-PAGE-1 was existing, but only the one-H1 part is tested. Now partial.
- Note (review): REQ-UX-ROLE-7 was new, but `shared/ui/permission-note.ts` already gives per-action reasons. Now partial, with the account-menu line as the gap.
- Note (review): REQ-UX-SAFE-8 was could, but a hold-only confirm with no alternative fails WCAG 2.5.1 (level A). Raised to should.
- Note (review): the baseline commit in the draft (b1e2d520) was not HEAD; HEAD is 6edd55c6. Cited line numbers in `tests/e2e/conftest.py` moved (axe call at 315-319, `KNOWN_AXE` at 79).
- Note (review): REQ-UX-TODAY-9 and REQ-UX-PAGE-8 overlap REQ-UX-PERF-1. They stay as page targets; PERF-1 is the CI gate that proves them.

## Out of scope

- Translations into languages other than English and Greek. The Greek translation is REQ-QUAL-I18N-9 in [quality.md](quality.md) (owner decision QUAL10).
- Native iOS or Android apps and home-screen widgets. The console is a PWA.
- Billing and marketing pages beyond the landing page.
- Social features, leaderboards between people, gamified rewards or streaks.
- The assistant chat's own experience: covered by the assistant chat requirements. Only its hand-off to tickets is here (REQ-UX-XAREA-1).
- Visual redesign of the identity: DESIGN.md is an owner decision of 2026-12-05.
- Server-side rules behind halts, tickets, risk and permissions: covered by their own areas. This file covers how the console shows them.
