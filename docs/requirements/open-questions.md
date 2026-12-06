# Open questions for the owner

Every open question from the requirement files, as decisions for the owner. Sign-up decisions come first because the owner
correction of 2026-12-06 (anyone who reaches Stonks can register) touches every area. The rest are grouped by area and
numbered as in their file, so `ACCT 12` is question 12 in [acct.md](acct.md).

To answer, name the question (`S1`, `ACCT 12`) and the choice. The PR that applies an answer updates the rows the question names,
then deletes the question here and in its area file.

## Sign-up decisions

These cross several areas. "Also asked as" names the same question in the area files; it is counted once there.
"new" marks a question that is only asked here.

| # | Decision | Question | Also asked as |
|---|---|---|---|
| S1 | Default role for a self-registered account (REQ-ACCT-REG-4). | (a) Viewer with notify-only follows (REQ-ACCT-ROLE-12): alerts work, but no paper portfolio or lab. (b) Trader, with real money locked behind REQ-ACCT-REG-5. (c) Viewer plus Request trader access (REQ-UX-ROLE-10), granted by an admin. Viewer is assumed until you answer. REQ-UX-HELP-12 (paper portfolio and alerts without an admin) is must either way, so (a) also needs a paper path for viewers. | ACCT 12, UNIV 8, QUAL 4 |
| S2 | Admin grant before real money. | After REQ-ACCT-REG-5 passes (verified email, authenticator, terms accepted), should real money also need an admin grant per person? | ACCT 13 |
| S3 | Legal check before sign-up opens. | Publishing strategy signals to strangers may count as investment recommendations under EU MAR Art. 20, or as advice under MiFID II, and auto-following another person's strategy in your own broker account may count as portfolio management (REQ-QUAL-COMP-6 blocks it until there is legal advice). Has this been checked with legal advice before sign-up opens? | OPS 11, QUAL 2 |
| S4 | Data licence for people who register. | Does the EODHD plan allow showing its data to the public (REQ-DATA-GOV-4, REQ-QUAL-COMP-4)? Sign-up stays closed until this is answered. If not, should each person bring their own data key? | DATA 1, QUAL 3 |
| S5 | Sign-up switch states. | REQ-ACCT-REG-13 offers Open, Paused and Closed. REQ-QUAL-OPEN-21 offers open, invite-only and closed. Which set do you want, and which mode does an upgraded install start in? Closed until REQ-QUAL-PORT-4 passes is assumed. | QUAL 6 |
| S6 | Per-person quota numbers. | REQ-ACCT-REG-16 and REQ-QUAL-OPEN-19 propose close but different defaults (for example lab 2 running and 20 a day in both, assistant 50 turns a day in both, universes 20 in QUAL and 50 in UNIV-OPEN-2, 200 vendor calls a day in QUAL against a share of the EODHD budget in ACCT). REQ-QUAL-XA-1 makes every area read one setting. Which numbers? | ACCT 10, QUAL 5, UNIV 9 |
| S7 | Sign-up rate limits and disposable email list. | REQ-ACCT-REG-11 limits sign-up to 5 per IP an hour and 20 per /24 or /48 a day, and REQ-ACCT-REG-12 refreshes the disposable-domain list weekly. REQ-QUAL-OPEN-8 and REQ-QUAL-OPEN-10 limit per IP and per email domain and refresh monthly. Which limits and refresh period? | new |
| S8 | Where the public install runs. | The cloud VM path or the home PC? The home PC needs REQ-QUAL-PORT-7 first. REQ-OPS-DEP-10 adds a public profile with HTTPS next to the Tailscale one. | QUAL 7, OPS 7 |
| S9 | Listing approval for strategies registered by other people. | REQ-STRAT-SEC-10 (should) shows a strategy someone else registered to other people only after an admin approves its listing. Do you want that gate, or is the author warning in REQ-STRAT-SEC-6 enough? | new |

Total: 158 open questions (2 asked only in the sign-up list, the rest in the area files).

## DATA: Data (10)

From [data.md](data.md).

1. **Data licence.** EODHD personal plans are for "personal, non-commercial purposes", and its terms restrict displaying or granting access to others. Is showing EODHD data to anyone who registers covered by your plan, or do you need a commercial licence or a rule that non-admins see only derived results? (REQ-DATA-SRC-11, REQ-DATA-GOV-4)
2. **P49.** Should "never crash, never stall" become principle P49 in `docs/principles.md`, with its enforcement listed?
3. **Quarantine release.** Who may release a quarantined bar: admins only (proposed), or also the trader whose lab run is blocked by it?
4. **Bar revisions.** Keep a revision log of changed bars (proposed, REQ-DATA-PIT-7) or full bitemporal bar versions? The second doubles storage on a full lake.
5. **Default macro lag.** Should each macro series carry a default publication lag, so a strategy that passes none cannot see a print early (REQ-DATA-PIT-6)?
6. **Permanent instrument id.** Is it worth moving from the EODHD ticker key to a permanent id (FIGI or an own id) now, or keep the symbol-change patches (REQ-DATA-UNI-7)?
7. **Delisting returns.** Store a delisting reason and use a different settle return for mergers and failures (REQ-DATA-ADJ-4), or keep one configured return?
8. **Unexpected errors in a run.** Should a non-vendor error on one ticker fail only that ticker (proposed, REQ-DATA-ING-7), accepting that a code bug may then hide as many `partial` runs?
9. **Vendor budget for traders.** May a trader's ensure spend vendor calls without a cap, or should it be capped as a share of the day (REQ-DATA-ENS-9, proposed 20%)?
10. **Retention.** How long to keep quarantined bars and ingest run rows (REQ-DATA-QUAL-16, proposed 2 years)?

## UNIV: Universes, screener, calendars, factors and market pages (9)

From [univ.md](univ.md).

1. Universes are now owner-only to edit and private by default (SET-17, SET-23). Is a "shared with everyone" switch enough, or are named groups wanted?
2. Is a reason required for every universe edit, or only for the trading universe (SET-18)?
3. Which base currency should screens use by default: the person's first portfolio currency, or USD (SCR-9)?
4. Should a factor tear sheet count as a trial in the ledger (FAC-12)? It makes deflated Sharpe stricter for anyone who browses many factors.
5. Add P49 "never stall" to `docs/principles.md`, with a number for the time bound (2 seconds is assumed here in XC-2)?
6. Is the iCalendar feed (CAL-17) wanted? It needs a long-lived token that bypasses 2FA for read only.
7. Is a separate instrument page (MKT-9) wanted, or should the chart page grow into it?
8. With open registration, what role does a new person get: viewer (assumed here), or trader so they can save screens and run lab jobs at once?
9. The quota and rate numbers in OPEN-2 and OPEN-3 are first guesses. Which should they be, and what daily share of the EODHD budget may one person spend (OPEN-4)?

## LAB: Research lab (8)

From [lab.md](lab.md).

1. Should "never stall" become principle P49 in `docs/principles.md`, with a wall-time limit per lab run? Proposed default: 120 minutes, admin-editable.
2. Lockbox (REQ-LAB-DATA-12): one per strategy class or one per research family, and how long? Proposed: the last 12 months before today, per class, opened only by an admin with a reason.
3. Per-trader lab limits (REQ-LAB-PAR-5): are 2 running and 10 queued right for the 32-core PC?
4. Should the hypothesis rule (REQ-LAB-RUN-12) also apply to sweeps, which register nothing but add many trials?
5. Snapshot retention for promoted strategies (REQ-LAB-REPRO-9): how much disk may it use?
6. Should signal IC runs count as trials (REQ-LAB-SIG-6)?
7. Performance targets (REQ-LAB-PERF-2): are 2 minutes for a quick run and 30 minutes for a promotion run on 10 tickers right?
8. Request limits (REQ-LAB-PERF-1, REQ-LAB-SWEEP-6): 1,000 tickers per run and 50 strategies per sweep?

## STRAT: Strategies, Studio, registry and model lifecycle (12)

From [strat.md](strat.md).

1. P49 "never stall" is not in `docs/principles.md`. Should it be added there as P49 with the time limits used here (60 s code smoke run, 30 min per model fit)?
2. At an external broker, promotion subscribes `pf_default` in `auto`. Should promotion ever start auto trading on its own, or should `pf_default` start in `approve` or `paper` and need a separate step?
3. Should promote and model swap need a fresh second factor on the server (REQ-STRAT-GATE-13, REQ-STRAT-MODEL-15), at the cost of API-token automation?
4. Separate approver (REQ-STRAT-REG-19): is self-approval by the only admin acceptable with a logged reason?
5. Periodic review (REQ-STRAT-MON-4): is 90 days the right default, and should a missed review pause new buys or only alert?
6. Rule tuning (REQ-STRAT-STUDIO-20): is a cap of 3 tunable values per draft right (P4 few parameters)?
7. Code strategies (REQ-STRAT-CODE-6, -7): keep them in-process for the single-trusted-user case, or require a subprocess sandbox before anyone turns them on?
8. Quit rule `auto_demote` is off by default. Should it default on for strategies followed in `auto` at a real-money portfolio?
9. Should the wrapper `inner_class_path` path be restricted to the catalog now (REQ-STRAT-CAT-7), or first proven exploitable with a test?
10. When a strategy is retired, what happens to its open positions by default (REQ-STRAT-XA-2): hold, exit at the next tick, or ask each portfolio owner?
11. Is a cap of 200 drafts per user and 2 concurrent Studio jobs right (REQ-STRAT-LIM-3, -4)?
12. Are the performance numbers in REQ-STRAT-LIM-7 to -9 the right targets for the home PC deployment?

## PORT: Portfolio, risk, tick, halts and P&L (12)

From [port.md](port.md).

1. Should the shipped config set finite live caps (REQ-PORT-PRE-4), and if so what values: per-order notional, per-day notional and price band?
2. Should a half-Kelly cap be enforced in construction (REQ-PORT-CON-15), or is P26 met by the 1.0 gross cap and the per-position risk rule?
3. Should a paper resume skip the typed words and fresh code, as docs say, or follow the same server rule as live?
4. Should clearing a halt on a live book need a fresh second factor (REQ-PORT-HALT-19)?
5. Is a strategy-level stop for traders wanted (REQ-PORT-HALT-23), or should stopping a strategy stay an admin registry action?
6. Is a named one-day loss limit wanted for daily books (REQ-PORT-RULE-20), and should it be on in the shipped defaults?
7. What is the target time from Stop trading to the first broker cancel (REQ-PORT-HALT-9)? 5 seconds is proposed from RTS 6 Art. 16(5).
8. Should the quarterly controls review (REQ-PORT-PRE-12) exist for an install with open sign-up?
9. Should P49 "never stall" be written into `docs/principles.md`, since other areas cite it?
10. Should `risk_halts` join the append-only tables guarded by a trigger (REQ-PORT-HALT-27)?
11. What are the performance budgets on the reference PC: build_orders (CON-20, 2 s proposed), tick (TICK-21, 10 minutes proposed), P&L API (PNL-21, 1 s p95 proposed)?
12. What thresholds should the manual fat-finger confirmation use (REQ-PORT-PRE-14, 10% of equity or 5 times the median order proposed)?

## EXEC: Execution (11)

From [exec.md](exec.md).

1. Opening auction for every live order (proposed, matches the backtest) or a day order at the open with a collar? IBKR's paper account does not support some auction order types, so the paper stage may not prove the auction path (LT Q7, REQ-EXEC-STAGE-10).
2. Should clearing a drift, runaway or breaker halt on a real-money portfolio need a fresh second factor (REQ-EXEC-HALT-5)? Default proposed here: yes.
3. Will other traders bring their own IBKR logins? Each needs its own gateway container and weekly approval (LT Q8, REQ-EXEC-CONN-10).
4. Do you want a read-only gateway stage before broker paper (LT Q9)?
5. Should a cash item in the end-of-day check be drift (halts buys) or stay a warning (REQ-EXEC-REC-6)?
6. Should IBKR's own "Bypass Order Precautions for API orders" stay on so a headless gateway never waits on a dialog, relying on Stonks' caps plus IBKR's account-level limits (REQ-EXEC-SAFE-12)?
7. Which account location (US, EU or UK) and base currency handling (`fx_policy`) for the first live account (LT Q1, Q6)?
8. P49 ("never stall") is cited by the requirement method but is not yet written in `docs/principles.md`. Add it there?
9. Do you want a push per live fill (REQ-EXEC-OPS-7), or is the daily summary enough?
10. How long must execution history be kept (REQ-EXEC-ORD-11)? Proposed: at least 7 years, never pruned.
11. Are the proposed performance targets right: preview 2 s paper and 5 s live (MAN-19), cancel sent within 1 s (BRK-17), batch approval 2 s (TKT-17)?

## ACCT: Accounts, auth and settings (13)

From [acct.md](acct.md).

1. Session lifetime: keep 12 h idle and 7 days, or move closer to NIST (for example 1 h idle on desktop, 24 h total, remember the device for the second factor)?
2. Should viewers follow strategies in notify mode for alerts (ROLE-12)?
3. When should `STONKS_API_TOKEN` stop working (TOK-10)? Now, opt-in only, or next release?
4. Default API token expiry: 90 days, 365 days, or keep "never" allowed?
5. User deletion (ID-12, REG-9): delete orders and fills by default, or anonymise them by default for the tax and journal history?
6. Should login and credential-change notices (AUTH-15) go to Telegram and web push, or only the in-app feed?
7. Admin totals across currencies (TEN-6): convert to one currency (which one, EUR?) or show one sum per currency?
8. Should turning the whole risk layer off from the console (SET-6) be allowed at all, or only from TOML and the shell?
9. Passkeys (MFA-9): wanted for v1.x, or later?
10. Quotas (SESS-12, TOK-13, PF-10, SEC-7): are 10 sessions, 20 tokens, 20 portfolios, 100 follows and 600 requests a minute the right defaults?
11. Audit retention (AUD-8): is 10 years right for every country a user files tax in, or should it follow each portfolio's tax country?
12. Which role does a self-registered account get (REG-4)? (a) Viewer, with notify-only follows (ROLE-12): alerts work, but no paper portfolio or lab. (b) Trader, with real money locked behind REG-5. (c) Viewer plus Request trader access (UX-ROLE-10), granted by an admin.
13. After REG-5 passes, should real money also need an admin grant per person?

## NOTIF: Notifications and alerts (9)

From [notif.md](notif.md).

1. Should viewers manage their own push devices, Telegram link and quiet hours (REQ-NOTIF-ROLE-2)?
2. Retention: is 180 days for the feed and outbox right, and should a person be able to clear their feed (REQ-NOTIF-DELIV-9)?
3. Should fills of live books notify by default, and of paper books not at all (REQ-NOTIF-TRADE-6)?
4. Default trigger mode for new price alerts: once, or every time with a 1 day cooldown (REQ-NOTIF-PRICE-8)?
5. Should briefings get their own category, or a topic switch inside system (REQ-NOTIF-ROUTE-14)?
6. Do you want intraday price alerts when streaming is on, or are daily closes enough for v1 (REQ-NOTIF-PRICE-12)?
7. Is a signed webhook (HMAC) needed, given the URL itself is the secret today (REQ-NOTIF-MAIL-5)?
8. Should every alert about a LIVE book be high urgency and bypass quiet hours (REQ-NOTIF-TRADE-10)?
9. On account deletion, should the feed be deleted or kept anonymised for the audit trail (REQ-NOTIF-SEC-5)?

## BOOKS: Books (9)

From [books.md](books.md).

1. Should Cyprus (`cy`) be a jurisdiction of its own (REQ-BOOKS-TAX-16 to 18), and is the trader domiciled or non-domiciled for the defence contribution? The KPMG note says the listed-share exemption moves from "recognised" to "regulated" exchanges with grandfathering before 2026; a Cypriot adviser should confirm which of your exchanges count.
2. Should tax rates carry a year (REQ-BOOKS-TAX-19), or is one current pair enough?
3. Which brokers get presets next: IBKR Activity CSV and eToro statement (REQ-BOOKS-IMP-12), or others?
4. Is a 2 s read budget for 5,000 fills right for the journal and tax replay (REQ-BOOKS-X-4)?
5. Should "never stall" be written into `docs/principles.md` as P49?
6. Should admin totals be split by paper and live, or show live only (REQ-BOOKS-X-11)?
7. Daily notes and screenshots in the journal (REQ-BOOKS-JRN-17, -19): wanted for v1, or later?
8. Should a paper-to-live switch start new return series, or keep one series with a marker (REQ-BOOKS-INT-1)?
9. Which reference PC and book size set the budgets in X-4, PERF-3 and IMP-17?

## ADV: Advanced trading (12)

From [adv.md](adv.md).

1. P49: add "never crash, never stall" to `docs/principles.md` as P49, with the exact wording?
2. Options data: buy EODHD's two-year chain history now so options strategies can be validated on real quotes (OPTDATA-12), or keep collecting forward only?
3. Which underlyings should the daily chain snapshot cover (OPTDATA-8): holdings plus watchlists, a fixed list, or a universe id?
4. Should traders (not only admins) see their own engine books' intraday state (IMON-8), and should they be able to stop only their own engine book?
5. Is a hard refusal of delayed quotes on live books (IRISK-8) acceptable, given IBKR paper accounts often only have delayed data?
6. Forecast inference budget (FCAST-10): what per-batch time limit is acceptable on the home PC CPU, and should a GPU be allowed when free (the assistant already uses the 10 GB GPU)?
7. Should a forecast fan on ticker pages (FCAST-13) be shown to viewers, or only to traders running research?
8. LULD and exchange halt feed (ENGINE-8): is an IBKR halt status feed acceptable, or should the stale data gate stay the only guard?
9. Option halts (OPTLIVE-15) and option drift (OPTLIVE-16): must these be proven before the first live option order, or is the human ticket approval enough for `live_small`?
10. Engine and daily tick on one portfolio (ENGINE-14): refuse the overlap, or allow it with one sleeve owning each ticker?
11. Should the streaming, engine and live options switches move into console settings overrides so each change is audited with a reason (XC-2)?
12. Confirm the proposed performance targets (OPTPRICE-10, STREAM-19, ENGINE-13, XC-9).

## UX: Console experience (11)

From [ux.md](ux.md).

1. P49 is cited for "never crash, never stall" but does not exist. Add it to `docs/principles.md` with this wording, or keep it as a product rule?
2. Session idle warning (REQ-UX-A11Y-9): is 12 hours idle (and 7 days absolute) right for a console that can approve real-money tickets, and should the warning come 2 minutes ahead?
3. Passkeys or device biometrics on the phone PWA (REQ-UX-PHONE-11): wanted, given 2FA is mandatory today?
4. Times (REQ-UX-DS-7): show the person's zone only, or the person's zone plus the exchange's zone beside every market time?
5. Should viewers see an explicit "Viewer" line (REQ-UX-ROLE-7), or are the per-action notes enough?
6. Hold waiting orders on Stop trading (REQ-UX-SAFE-4) is a server change to halt behaviour. Approve it for v1?
7. Should Lighthouse (LCP, CLS, TBT) and the 320 px reflow check run in CI (REQ-UX-PERF-1), or stay manual checks per release?
8. Order ticket cost line (REQ-UX-MONEY-8): show estimated costs and fees from the cost model on every ticket, including paper?
9. Halt and cross-channel refresh (REQ-UX-SHELL-13, REQ-UX-XAREA-3): is 30 s the right bound, or should the console use the server-sent event stream it already has for jobs?
10. Signed-in session list and "sign out everywhere" (REQ-UX-SEC-3): v1 or later?
11. Audit log page for admins (REQ-UX-AUDIT-2): v1, now that strangers can register? It is raised to must here.

## OPS: Operations (11)

From [ops.md](ops.md).

1. Should OWNER-BAR ("never crash, never stall, never lose data, never send a late or doubled order") become P49 in `docs/principles.md` with its own enforcement line?
2. Where should the local PC's off-machine backup go: a cloud bucket (B2 or R2), a NAS, or a second disk? And is a 24 hour RPO and 4 hour RTO right (BAK-17)?
3. Should the local PC keep the hidden scheduled task, or move to a Windows service manager (WinSW, NSSM) that restarts without limit and runs without a sign-in?
4. Should idempotent data jobs retry by themselves (SCHED-18), and how many times?
5. Which SLO numbers do you want (PERF-6)? The ones written here are defaults.
6. Should ops alerts go to every admin's own channels, or only to one owner channel (HLT-11)?
7. Is the Docker and cloud path still a v1 target, or only the local PC? If only the local PC, the Docker items can drop to should.
8. Is the typed phrase for Run now on live jobs (SCHED-21) the same as for tickets ("APPROVE TICKETS") or its own?
9. Should the open `/api/health` stop returning the version to callers that are not signed in (DEP-19, HLT-6)?
10. How long should `audit_log` be kept (OBS-11)? Seven years is the default used here.
11. Publishing strategy signals to strangers may count as investment recommendations under EU MAR Art. 20, or as advice under MiFID II. Has this been checked with legal advice before sign-up opens?

## API: Interfaces (13)

From [api.md](api.md).

1. Add P49 "never stall" to `docs/principles.md`, or which number is meant?
2. Default expiry for new API tokens: 90 days, or no default (REQ-API-AUTH-9)?
3. Write rate limit per user and token: 60 per minute a good default, and should reads be limited too (REQ-API-WRITE-9)?
4. Should `Idempotency-Key` be required (not only accepted) on every create from the console (REQ-API-WRITE-2, MOB-4)?
5. Is a remote MCP (Streamable HTTP with OAuth, for a phone or claude.ai) wanted, or stays stdio on the home PC (REQ-API-MCP-22)?
6. Should a token ever be allowed to place real-money orders without the console (for a personal script), with `orders.live` and a step-up, or never (REQ-API-AUTH-10)?
7. Request body limits: 10 MB general and 50 MB uploads (REQ-API-OPS-3)?
8. Should the CLI go through the API for every write while `stonks serve` runs, or only stop with a clear message (REQ-API-CLI-10)?
9. Are MCP prompts for common flows worth adding (REQ-API-MCP-19)?
10. Upstream timeout for broker and vendor calls inside a request: 10 s (REQ-API-ERR-12)?
11. MCP result cap: 50 rows or 64 KB per tool call (REQ-API-MCP-23)?
12. Job retention: 30 days (REQ-API-JOBS-13)?
13. Performance budgets: p95 300 ms reads, 50 ms health on the full lake (REQ-API-OPS-6)?

## QUAL: Quality (11)

From [quality.md](quality.md).

1. Should OWNER-BAR ("never crash, never stall, never lose data, never send a late or doubled order") become P49 in `docs/principles.md`?
2. With open sign-up, may one user's strategy be followed in auto mode in another user's broker account? This may count as portfolio management or investment advice under MiFID II in the EU. COMP-6 blocks it until you have legal advice. Is paper and notify-only sharing acceptable meanwhile?
3. Does your EODHD plan allow showing its data to unrelated public users (COMP-4)? If not, should each user bring their own data key?
4. Which role should a self-registered account get: viewer (assumed) or trader after email and 2FA? Who raises it?
5. Are the quota defaults in OPEN-19 right, and how big is the users' share of the daily EODHD budget (OPEN-20)?
6. Default sign-up mode at first start of an upgraded install: open, invite-only or closed (OPEN-21)? Closed until PORT-4 passes is assumed.
7. Where will the public install run: the cloud VM path or the home PC? The home PC needs PORT-7 first.
8. Which retention periods: 7 years for trade and tax records, 90 days for logs, 24 months for dormant accounts (PRIV-2, PRIV-5, OPEN-23)?
9. Who is the data controller and contact named in the privacy notice and imprint (PRIV-1, COMP-7)?
10. Should the console be offered in other languages, and which first (I18N-6)?
11. Are the performance targets (PERF-1, PERF-2, PERF-5, PERF-6) right, and should a benchmark gate block releases (PERF-8)?

## CHAT: Assistant chat (5)

From [assistant-chat.md](assistant-chat.md).

1. When the user moves on in the chat, should a pending draft stay in Approvals until it expires (the default in CHAT-QUEUE-9), or be withdrawn?
2. Can chat draft orders for LIVE portfolios in v1, or only for PAPER portfolios until the chat has run its first soak period? The answer sets the scope of every draft-card item.
3. Is a 7-day Recently deleted window acceptable, given that CHAT-PRIV-3 expects a prompt hard purge?
4. Should PDF attachments be extracted as text or refused in v1 (CHAT-ATT-18)?
5. What are the daily token and attachment-byte caps (CHAT-SAFE-20) once a week of usage data exists?
