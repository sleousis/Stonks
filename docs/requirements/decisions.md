# Owner decisions on the requirements

On 2026-12-06 the owner answered every open question from the requirement files (158 questions, 165 rows below because the sign-up questions S1 to S9 were also asked in the area files). This page records each answer and the requirement rows it changed. The area files already follow these decisions.

## Owner context

- **Family install.** Stonks runs on the owner's home PC and the family reaches it over Tailscale. Nothing is public (S8). Since 2026-12-07 the PC runs it in Docker Compose in a WSL distro (CTR1).
- **One data key.** Stonks is for personal use only (LEAD37). The data of the owner's own EODHD key is shown only to the holder of that key (LEAD25), as a permanent rule. This replaces S4 for vendor data.
- **No per-person limits.** There are no per-person quotas and no sign-up rate limits or disposable-email block (S6, S7). Only the global vendor budget and an API safety ceiling of 600 requests a minute against runaway scripts apply (API3).
- **Sign-up stays.** People can still register: Open, Approval or Closed (S5). A new account is a trader at once, and real money needs a verified email, an authenticator, and the terms (S1), with no admin involved (S10).
- **P49.** PR #101 merged, so "never crash, never stall" is principle P49 in [docs/principles.md](../principles.md). Rows that cited the never-stall bar now mean P49.
- **Contact details.** The data controller is the owner. The contact email is a setting and is never written into the repository (QUAL9).

## How to read the table

- **ID** is the question's number: `S1` to `S9` for sign-up, otherwise the area and its number in the old open questions list (`ACCT12` is question 12 of [acct.md](acct.md)).
- **Changes** names the rows the decision changed. "new" marks a row added for it. A retired row keeps its ID with priority `goal`. "See S1" means the question repeated a sign-up question.
- Each changed row also carries `Owner <ID> (2026-12-06)` in its source column.

## Decisions

| ID | Decision | Date | Changes |
|---|---|---|---|
| S1 | A self-registered account is a trader at once (paper, lab, screens); real money stays locked until the email is verified, an authenticator is enrolled and the terms are accepted. | 2026-12-06 | REQ-ACCT-REG-4, REQ-QUAL-OPEN-5, REQ-UNIV-OPEN-1, REQ-UX-HELP-12 |
| S2 | Real money also needs an admin grant per person after those checks pass. Replaced by S10 on 2026-12-13. | 2026-12-06 | new REQ-ACCT-REG-20, REQ-QUAL-OPEN-5 |
| S3 | The owner has checked the legal side, and sharing and following strategies across people is allowed with no extra limits. | 2026-12-06 | REQ-QUAL-COMP-6 |
| S4 | The owner's own EODHD key serves everyone; Stonks is an internal project used only within the owner's family, with no per-person data keys. Narrowed by LEAD7 on 2026-12-22 for live prices, and replaced for all vendor data by LEAD25 on 2026-12-25. Since LEAD37 on 2026-12-29 that is a permanent rule, and nothing waits for the vendor. | 2026-12-06 | REQ-DATA-SRC-11, REQ-DATA-GOV-4, REQ-QUAL-COMP-4 |
| S5 | Sign-up modes are Open, Approval and Closed; an upgraded install starts Open once HTTPS and email work, and Approval otherwise. | 2026-12-06 | REQ-ACCT-REG-13, REQ-QUAL-OPEN-21, REQ-QUAL-PORT-4, REQ-UX-STATE-5 |
| S6 | There are no per-person quotas (family install); only the global vendor budget applies. | 2026-12-06 | REQ-ACCT-REG-16, REQ-ACCT-SESS-12, REQ-ACCT-TOK-13, REQ-ACCT-PF-10, REQ-QUAL-OPEN-19, REQ-QUAL-OPEN-20, REQ-QUAL-XA-1, REQ-UNIV-OPEN-2, REQ-UNIV-OPEN-3, REQ-UNIV-OPEN-4, REQ-DATA-ENS-9, REQ-DATA-SURF-15 |
| S7 | Sign-up rate limits and the disposable-email block are off. | 2026-12-06 | REQ-ACCT-REG-11, REQ-ACCT-REG-12, REQ-QUAL-OPEN-8, REQ-QUAL-OPEN-9, REQ-QUAL-OPEN-10 |
| S8 | Stonks runs on the owner's home PC, reached by the family over Tailscale; nothing is public, and the Docker and cloud path drops to should. | 2026-12-06 | REQ-OPS-DEP-1, -2, -4, -5, -6, -8, -9, -10, -12, -13, -23, -24, -25, REQ-OPS-BAK-10, REQ-QUAL-PORT-1 to -7, REQ-QUAL-PORT-9, REQ-QUAL-SEC-22 |
| S9 | No listing gate for strategies other people register; the author warning is enough. | 2026-12-06 | REQ-STRAT-SEC-10 |
| DATA1 | Same as S4. | 2026-12-06 | see S4 |
| DATA2 | P49 "never crash, never stall" is a principle; PR #101 added it to `docs/principles.md`. | 2026-12-06 | REQ-QUAL-MAINT-9; P49 notes in each area file |
| DATA3 | Only admins release a quarantined bar. | 2026-12-06 | REQ-DATA-QUAL-12 |
| DATA4 | Keep a revision log of changed bars, not full bitemporal bars. | 2026-12-06 | REQ-DATA-PIT-7 |
| DATA5 | Each macro series carries a default publication lag. | 2026-12-06 | REQ-DATA-PIT-6 |
| DATA6 | Keep the symbol-change patches for now; no permanent instrument id yet. | 2026-12-06 | REQ-DATA-UNI-7 |
| DATA7 | Store a delisting reason and settle by it: a merger at the deal price, a failure as a heavy loss. | 2026-12-06 | REQ-DATA-ADJ-4 |
| DATA8 | An unexpected error on one ticker fails that ticker, the run continues as partial, and admins get an alert. | 2026-12-06 | REQ-DATA-ING-7 |
| DATA9 | No per-person cap on vendor calls (S6); only the global daily budget. | 2026-12-06 | REQ-DATA-ENS-9 |
| DATA10 | Keep quarantined bars and ingest run rows for 2 years. | 2026-12-06 | REQ-DATA-QUAL-16 |
| UNIV1 | One "shared with everyone" switch for universes, no named groups. | 2026-12-06 | REQ-UNIV-SET-23 |
| UNIV2 | A reason is needed only for edits to trading universes. | 2026-12-06 | REQ-UNIV-SET-18 |
| UNIV3 | Screens default to the person's first portfolio currency. | 2026-12-06 | REQ-UNIV-SCR-9 |
| UNIV4 | A factor tear sheet counts as a trial. | 2026-12-06 | REQ-UNIV-FAC-12 |
| UNIV5 | P49 "never crash, never stall" is a principle; PR #101 added it to `docs/principles.md`. | 2026-12-06 | REQ-QUAL-MAINT-9; P49 notes in each area file |
| UNIV6 | Build the iCalendar feed, and support Google Calendar too (subscribe by URL now, an optional push later). | 2026-12-06 | REQ-UNIV-CAL-17, new REQ-UNIV-CAL-23, new REQ-UNIV-CAL-24 |
| UNIV7 | Grow the chart page into the instrument page. | 2026-12-06 | REQ-UNIV-MKT-9 |
| UNIV8 | Same as S1. | 2026-12-06 | see S1 |
| UNIV9 | Same as S6: no per-person quotas or rate limits, only the global vendor budget. | 2026-12-06 | see S6 |
| LAB1 | P49 is a principle; a lab run gets no hard wall-time limit, and an alert fires when its progress stops for 30 minutes. | 2026-12-06 | REQ-LAB-RUN-13 |
| LAB2 | The lockbox is the last 12 months, per strategy class, opened only by an admin with a reason. | 2026-12-06 | REQ-LAB-DATA-12 |
| LAB3 | At most 2 running and 10 queued lab jobs per person, as a fairness cap; admins are exempt. | 2026-12-06 | REQ-LAB-PAR-5 |
| LAB4 | The hypothesis rule also applies to sweeps. | 2026-12-06 | REQ-LAB-RUN-12 |
| LAB5 | Snapshots may use 50 GB; retired strategies' snapshots are pruned oldest first and an active one is always kept. | 2026-12-06 | REQ-LAB-REPRO-9 |
| LAB6 | Signal IC runs count as trials. | 2026-12-06 | REQ-LAB-SIG-6 |
| LAB7 | A quick run on 10 tickers takes at most 2 minutes and a promotion run at most 30 minutes, checked by a benchmark that warns. | 2026-12-06 | REQ-LAB-PERF-2 |
| LAB8 | At most 1,000 tickers per run and 50 strategies per sweep. Raised by LEAD8 on 2026-12-22 to 5,000 for ranking on daily bars only. | 2026-12-06 | REQ-LAB-PERF-1, REQ-LAB-SWEEP-6 |
| STRAT1 | P49 "never crash, never stall" is a principle; PR #101 added it to `docs/principles.md`. | 2026-12-06 | REQ-QUAL-MAINT-9; P49 notes in each area file |
| STRAT2 | Promotion subscribes `pf_default` in paper; approve or auto is a separate step. | 2026-12-06 | new REQ-STRAT-GATE-18, REQ-STRAT-GATE-11 |
| STRAT3 | Promote and model swap need a fresh second factor on the server. | 2026-12-06 | REQ-STRAT-GATE-13, REQ-STRAT-MODEL-15 |
| STRAT4 | The only admin may approve their own strategy with an audited reason. | 2026-12-06 | REQ-STRAT-REG-19 |
| STRAT5 | Review every 90 days; a missed review only alerts. | 2026-12-06 | REQ-STRAT-MON-4 |
| STRAT6 | At most 3 tunable values per Studio draft. | 2026-12-06 | REQ-STRAT-STUDIO-20 |
| STRAT7 | Anyone may add code strategies, and each runs in a locked-down sandbox subprocess. | 2026-12-06 | REQ-STRAT-CODE-2, REQ-STRAT-CODE-7 |
| STRAT8 | `auto_demote` is on by default for strategies followed in auto at real-money portfolios, off for paper. | 2026-12-06 | REQ-STRAT-MON-7 |
| STRAT9 | Prove the `inner_class_path` hole with a test first, then restrict it if it is real. | 2026-12-06 | REQ-STRAT-CAT-7 |
| STRAT10 | On retirement, ask each portfolio owner what to do with the positions, hold meanwhile, and remind after 3 days. | 2026-12-06 | REQ-STRAT-XA-2 |
| STRAT11 | No limits on Studio drafts or Studio jobs. | 2026-12-06 | REQ-STRAT-LIM-3, REQ-STRAT-LIM-4 |
| STRAT12 | Accept the proposed numbers as defaults, measured on the owner's home PC; a benchmark warns on a regression and never blocks a release. | 2026-12-06 | REQ-STRAT-LIM-7, -8, -9 |
| PORT1 | Ship finite live caps: 5,000 per order, 25,000 per day and a 5% price band; portfolio limits may only tighten them. | 2026-12-06 | REQ-PORT-PRE-4 |
| PORT2 | No half-Kelly cap; the gross cap and the per-position risk rule are enough. | 2026-12-06 | REQ-PORT-CON-15 |
| PORT3 | A paper resume skips the typed words and the fresh code; a live resume keeps the full ritual. | 2026-12-06 | REQ-PORT-HALT-10 |
| PORT4 | Clearing a halt on a real-money book needs a fresh second factor. | 2026-12-06 | REQ-PORT-HALT-19, REQ-EXEC-HALT-5 |
| PORT5 | Traders can stop a strategy in their own portfolios; a global strategy stop stays with admins. | 2026-12-06 | REQ-PORT-HALT-23 |
| PORT6 | A one-day loss limit is on by default at 3% of equity and halts new buys for the day. | 2026-12-06 | REQ-PORT-RULE-20 |
| PORT7 | Stop trading reaches the first broker cancel within 5 seconds. | 2026-12-06 | REQ-PORT-HALT-9 |
| PORT8 | A quarterly controls review reminder with a checklist and a kill switch drill; nothing blocks. | 2026-12-06 | REQ-PORT-PRE-12 |
| PORT9 | P49 "never crash, never stall" is a principle; PR #101 added it to `docs/principles.md`. | 2026-12-06 | REQ-QUAL-MAINT-9; P49 notes in each area file |
| PORT10 | `risk_halts` gets an append-only trigger. | 2026-12-06 | REQ-PORT-HALT-27 |
| PORT11 | Accept the proposed numbers as defaults, measured on the owner's home PC; a benchmark warns on a regression and never blocks a release. | 2026-12-06 | REQ-PORT-CON-20, REQ-PORT-TICK-21, REQ-PORT-PNL-21 |
| PORT12 | The fat-finger check fires above 10% of equity or 5 times the median order. | 2026-12-06 | REQ-PORT-PRE-14 |
| EXEC1 | Live orders enter at the opening auction. | 2026-12-06 | new REQ-EXEC-BRK-19 |
| EXEC2 | Same as PORT4: clearing a halt on a real-money book needs a fresh second factor. | 2026-12-06 | REQ-EXEC-HALT-5 |
| EXEC3 | Support other people's IBKR logins, one gateway container per login. | 2026-12-06 | REQ-EXEC-CONN-10 |
| EXEC4 | Add a read-only gateway stage before broker paper. Since LEAD24 (2026-12-22) a practice stage takes the place of broker paper at an exchange that has no test account. | 2026-12-06 | new REQ-EXEC-STAGE-14 |
| EXEC5 | A cash mismatch at end of day stays a warning; positions drift still halts. | 2026-12-06 | REQ-EXEC-REC-6 |
| EXEC6 | Keep IBKR's bypass of order precautions on and rely on Stonks' caps plus IBKR account limits. | 2026-12-06 | REQ-EXEC-SAFE-12 |
| EXEC7 | The first live account is IBKR Ireland (EU) in EUR, converting FX per trade for US stocks. | 2026-12-06 | new REQ-EXEC-SAFE-16 |
| EXEC8 | P49 "never crash, never stall" is a principle; PR #101 added it to `docs/principles.md`. | 2026-12-06 | REQ-QUAL-MAINT-9; P49 notes in each area file |
| EXEC9 | Push per live fill; paper fills only in the daily summary. | 2026-12-06 | REQ-EXEC-OPS-7, REQ-NOTIF-TRADE-6 |
| EXEC10 | Keep execution history at least 7 years, never pruned. | 2026-12-06 | REQ-EXEC-ORD-11 |
| EXEC11 | Accept the proposed numbers as defaults, measured on the owner's home PC; a benchmark warns on a regression and never blocks a release. | 2026-12-06 | REQ-EXEC-MAN-19, REQ-EXEC-BRK-17, REQ-EXEC-TKT-17 |
| ACCT1 | Keep sessions at 12 hours idle and 7 days absolute, with a warning 2 minutes before the idle sign-out. | 2026-12-06 | REQ-ACCT-SESS-3, REQ-UX-A11Y-9 |
| ACCT2 | Viewers can follow strategies in notify mode. | 2026-12-06 | REQ-ACCT-ROLE-12 |
| ACCT3 | The shared `STONKS_API_TOKEN` stops working at the next release. | 2026-12-06 | REQ-ACCT-TOK-10, REQ-QUAL-SEC-21 |
| ACCT4 | API tokens expire after 365 days by default. | 2026-12-06 | REQ-ACCT-TOK-8, REQ-API-AUTH-9 |
| ACCT5 | Account deletion anonymises orders, fills, feed and audit rows and deletes personal data. | 2026-12-06 | REQ-ACCT-ID-12, REQ-NOTIF-SEC-5 |
| ACCT6 | Sign-in and credential-change notices go to the in-app feed, web push and Telegram. | 2026-12-06 | REQ-ACCT-AUTH-15 |
| ACCT7 | Admin totals are converted to EUR, with paper and live shown separately. | 2026-12-06 | REQ-ACCT-TEN-6, REQ-BOOKS-X-11 |
| ACCT8 | The whole risk layer can never be turned off from the console; only from TOML and the shell. | 2026-12-06 | REQ-ACCT-SET-6 |
| ACCT9 | Passkeys and phone biometrics in v1.x, counting as the second factor. | 2026-12-06 | REQ-ACCT-MFA-9, REQ-UX-PHONE-11 |
| ACCT10 | Same as S6: no per-person caps on sessions, tokens, portfolios or follows; the API keeps a 600 a minute safety ceiling. | 2026-12-06 | REQ-ACCT-SESS-12, REQ-ACCT-TOK-13, REQ-ACCT-PF-10, REQ-ACCT-SEC-7 |
| ACCT11 | Keep the audit log and trade and tax records 10 years, logs 90 days, and dormant accounts 24 months with a warning first. | 2026-12-06 | REQ-ACCT-AUD-8, REQ-OPS-OBS-11, REQ-QUAL-PRIV-2, REQ-QUAL-PRIV-5, REQ-QUAL-OPEN-23 |
| ACCT12 | Same as S1. | 2026-12-06 | see S1 |
| ACCT13 | Same as S2. | 2026-12-06 | see S2 |
| NOTIF1 | Viewers manage their own push devices, Telegram link and quiet hours. | 2026-12-06 | REQ-NOTIF-ROLE-2 |
| NOTIF2 | Keep the feed and outbox 180 days; a person can clear (hide) their feed while the audit log keeps its copy. | 2026-12-06 | REQ-NOTIF-DELIV-9 |
| NOTIF3 | Fill notifications are on for live books and off for paper. | 2026-12-06 | REQ-NOTIF-TRADE-6, REQ-EXEC-OPS-7 |
| NOTIF4 | A new price alert fires once by default. | 2026-12-06 | REQ-NOTIF-PRICE-8 |
| NOTIF5 | Briefings get their own category. | 2026-12-06 | REQ-NOTIF-ROUTE-14 |
| NOTIF6 | Intraday price alerts when streaming is on, daily closes otherwise. | 2026-12-06 | REQ-NOTIF-PRICE-12 |
| NOTIF7 | Webhooks are HMAC-signed. | 2026-12-06 | REQ-NOTIF-MAIL-5 |
| NOTIF8 | Only halts, rejected orders, drift and failures on live books bypass quiet hours; fills respect them. | 2026-12-06 | REQ-NOTIF-TRADE-10 |
| NOTIF9 | Same as ACCT5: the feed is kept anonymised on account deletion. | 2026-12-06 | REQ-NOTIF-SEC-5 |
| BOOKS1 | Cyprus is its own jurisdiction `cy`; the owner is non-domiciled (no SDC on dividends); a Cypriot adviser confirms which exchanges count. | 2026-12-06 | REQ-BOOKS-TAX-16, REQ-BOOKS-TAX-17, new REQ-BOOKS-TAX-26 |
| BOOKS2 | Tax rates carry the year they apply to. | 2026-12-06 | REQ-BOOKS-TAX-19 |
| BOOKS3 | Next CSV presets: IBKR Activity CSV and eToro statement. | 2026-12-06 | REQ-BOOKS-IMP-12 |
| BOOKS4 | Accept the proposed numbers as defaults, measured on the owner's home PC; a benchmark warns on a regression and never blocks a release. | 2026-12-06 | REQ-BOOKS-X-4 |
| BOOKS5 | P49 "never crash, never stall" is a principle; PR #101 added it to `docs/principles.md`. | 2026-12-06 | REQ-QUAL-MAINT-9; P49 notes in each area file |
| BOOKS6 | Same as ACCT7: admin totals in EUR, paper and live separate. | 2026-12-06 | REQ-BOOKS-X-11 |
| BOOKS7 | Journal daily notes and screenshots are in v1. | 2026-12-06 | REQ-BOOKS-JRN-17, REQ-BOOKS-JRN-19 |
| BOOKS8 | Paper to live starts new return series, and the paper history stays viewable. | 2026-12-06 | REQ-BOOKS-INT-1 |
| BOOKS9 | Accept the proposed numbers as defaults, measured on the owner's home PC; a benchmark warns on a regression and never blocks a release. | 2026-12-06 | REQ-BOOKS-X-4, REQ-BOOKS-PERF-3, REQ-BOOKS-IMP-17 |
| ADV1 | P49 "never crash, never stall" is a principle; PR #101 added it to `docs/principles.md`. | 2026-12-06 | REQ-QUAL-MAINT-9; P49 notes in each area file |
| ADV2 | Do not buy options chain history yet; collect forward only. | 2026-12-06 | REQ-ADV-OPTDATA-12 |
| ADV3 | The daily chain snapshot covers holdings plus watchlists. | 2026-12-06 | REQ-ADV-OPTDATA-8 |
| ADV4 | Traders see and stop their own engine books; admins see and stop all. | 2026-12-06 | REQ-ADV-IMON-8 |
| ADV5 | Delayed quotes are refused on live intraday books and allowed on paper. | 2026-12-06 | REQ-ADV-IRISK-8 |
| ADV6 | Forecast models use the GPU when it is free (the assistant has priority), otherwise the CPU. | 2026-12-06 | REQ-ADV-FCAST-10 |
| ADV7 | The forecast fan is shown to traders only. | 2026-12-06 | REQ-ADV-FCAST-13 |
| ADV8 | Use the IBKR halt status feed plus the stale-data gate. | 2026-12-06 | REQ-ADV-ENGINE-8 |
| ADV9 | Option halts and option drift are proven before the first live option order. | 2026-12-06 | REQ-ADV-OPTLIVE-15, REQ-ADV-OPTLIVE-16 |
| ADV10 | The engine and the daily tick may share a portfolio, with one sleeve owning each ticker. | 2026-12-06 | REQ-ADV-ENGINE-14 |
| ADV11 | Streaming, engine and live options switches move into console settings overrides, admin only, with 2FA for live. Changed by LEAD7 and LEAD23 on 2026-12-22: the admin's switches only turn them off for the whole install. | 2026-12-06 | REQ-ADV-XC-2 |
| ADV12 | Accept the proposed numbers as defaults, measured on the owner's home PC; a benchmark warns on a regression and never blocks a release. | 2026-12-06 | REQ-ADV-OPTPRICE-10, REQ-ADV-STREAM-19, REQ-ADV-ENGINE-13, REQ-ADV-XC-9 |
| UX1 | P49 "never crash, never stall" is a principle; PR #101 added it to `docs/principles.md`. | 2026-12-06 | REQ-QUAL-MAINT-9; P49 notes in each area file |
| UX2 | Same as ACCT1: 12 hours idle, 7 days absolute, warning 2 minutes ahead. | 2026-12-06 | REQ-UX-A11Y-9 |
| UX3 | Same as ACCT9: passkeys and phone biometrics in v1.x. | 2026-12-06 | REQ-UX-PHONE-11 |
| UX4 | Times show in the person's zone, with the exchange's zone in the tooltip. | 2026-12-06 | REQ-UX-DS-7 |
| UX5 | Viewers see an explicit Viewer line. | 2026-12-06 | REQ-UX-ROLE-7 |
| UX6 | Stop trading also holds waiting orders, in v1. | 2026-12-06 | REQ-UX-SAFE-4 |
| UX7 | Lighthouse and the 320 px reflow check run in CI and only warn. | 2026-12-06 | REQ-UX-PERF-1 |
| UX8 | Every ticket shows a cost line, paper included. | 2026-12-06 | REQ-UX-MONEY-8 |
| UX9 | Halts reach open consoles over server-sent events, with a 30 s poll as fallback. | 2026-12-06 | REQ-UX-SHELL-13, REQ-UX-XAREA-3, new REQ-UX-SHELL-15 |
| UX10 | The session list with sign out everywhere is v1. | 2026-12-06 | REQ-UX-SEC-3 |
| UX11 | The admin audit log page is v1. | 2026-12-06 | REQ-UX-AUDIT-2 |
| OPS1 | P49 "never crash, never stall" is a principle; PR #101 added it to `docs/principles.md`. | 2026-12-06 | REQ-QUAL-MAINT-9; P49 notes in each area file |
| OPS2 | Off-machine backup goes to an encrypted cloud bucket (B2 or R2), with RPO 24 hours and RTO 4 hours. | 2026-12-06 | REQ-OPS-BAK-13, REQ-OPS-BAK-17, REQ-QUAL-PORT-5 |
| OPS3 | The home PC runs Stonks as a Windows service under WinSW: no sign-in needed, unlimited restarts, hidden. | 2026-12-06 | REQ-OPS-DEP-15, new REQ-OPS-DEP-26 |
| OPS4 | Idempotent data jobs retry 3 times with backoff, then alert. | 2026-12-06 | REQ-OPS-SCHED-18 |
| OPS5 | Accept the proposed numbers as defaults, measured on the owner's home PC; a benchmark warns on a regression and never blocks a release. | 2026-12-06 | REQ-OPS-PERF-6 |
| OPS6 | Ops alerts reach every admin on their own channels. | 2026-12-06 | REQ-OPS-HLT-11 |
| OPS7 | Same as S8: the Docker and cloud path drops to should. | 2026-12-06 | see S8 |
| OPS8 | Run now on live jobs needs its own typed phrase, RUN LIVE JOB. | 2026-12-06 | REQ-OPS-SCHED-21 |
| OPS9 | `/api/health` hides the version from callers who are not signed in. | 2026-12-06 | REQ-OPS-HLT-6 |
| OPS10 | Same as ACCT11: the audit log is kept 10 years. | 2026-12-06 | REQ-OPS-OBS-11 |
| OPS11 | Same as S3. | 2026-12-06 | see S3 |
| API1 | P49 "never crash, never stall" is a principle; PR #101 added it to `docs/principles.md`. | 2026-12-06 | REQ-QUAL-MAINT-9; P49 notes in each area file |
| API2 | Same as ACCT4: tokens expire after 365 days by default. | 2026-12-06 | REQ-API-AUTH-9 |
| API3 | No per-person rate limits; only a safety ceiling of 600 requests a minute against runaway scripts. | 2026-12-06 | REQ-API-WRITE-9, REQ-ACCT-SEC-7, REQ-QUAL-SEC-10, REQ-UNIV-OPEN-3 |
| API4 | The console must send an Idempotency-Key on every create; scripts may omit it. | 2026-12-06 | REQ-API-WRITE-2, REQ-API-MOB-4 |
| API5 | Add a remote MCP (Streamable HTTP with OAuth), reachable only over Tailscale. | 2026-12-06 | REQ-API-MCP-22 |
| API6 | A token never places real-money orders; only the console with 2FA does. | 2026-12-06 | REQ-API-AUTH-10 |
| API7 | Body limit 10 MB, uploads 50 MB. | 2026-12-06 | REQ-API-OPS-3 |
| API8 | CLI writes go through the API while the app runs. | 2026-12-06 | REQ-API-CLI-10 |
| API9 | Add MCP prompts for common flows. | 2026-12-06 | REQ-API-MCP-19 |
| API10 | Vendor and broker calls inside a request time out after 10 s. | 2026-12-06 | REQ-API-ERR-12 |
| API11 | MCP results are capped at 50 rows or 64 KB. | 2026-12-06 | REQ-API-MCP-23 |
| API12 | Jobs are kept 30 days. | 2026-12-06 | REQ-API-JOBS-13 |
| API13 | Accept the proposed numbers as defaults, measured on the owner's home PC; a benchmark warns on a regression and never blocks a release. | 2026-12-06 | REQ-API-OPS-6 |
| QUAL1 | P49 "never crash, never stall" is a principle; PR #101 added it to `docs/principles.md`. | 2026-12-06 | REQ-QUAL-MAINT-9; P49 notes in each area file |
| QUAL2 | Same as S3. | 2026-12-06 | see S3 |
| QUAL3 | Same as S4, replaced by LEAD25 on 2026-12-25 and LEAD37 on 2026-12-29. | 2026-12-06 | see S4 |
| QUAL4 | Same as S1. | 2026-12-06 | see S1 |
| QUAL5 | Same as S6. | 2026-12-06 | see S6 |
| QUAL6 | Same as S5. | 2026-12-06 | see S5 |
| QUAL7 | Same as S8. | 2026-12-06 | see S8 |
| QUAL8 | Same as ACCT11. | 2026-12-06 | see ACCT11 |
| QUAL9 | The owner is the data controller, with a private contact email kept in a setting and never in the repository. | 2026-12-06 | REQ-QUAL-PRIV-1, REQ-QUAL-COMP-7 |
| QUAL10 | The console is offered in English and Greek. | 2026-12-06 | REQ-QUAL-I18N-6, new REQ-QUAL-I18N-9 |
| QUAL11 | Accept the proposed numbers as defaults, measured on the owner's home PC; a benchmark warns on a regression and never blocks a release. | 2026-12-06 | REQ-QUAL-PERF-1, -2, -5, -6, -8 |
| CHAT1 | A pending draft stays in Approvals until it expires. | 2026-12-06 | CHAT-QUEUE-9 |
| CHAT2 | Chat drafts orders for paper portfolios only until its first soak period. | 2026-12-06 | new CHAT-SAFE-32, CHAT-SAFE-22 |
| CHAT3 | Deleted chats stay 7 days in Recently deleted, with a Delete forever now button. | 2026-12-06 | CHAT-LIST-3, new CHAT-LIST-14 |
| CHAT4 | PDF attachments are extracted as text, with OCR for scans when available. | 2026-12-06 | CHAT-ATT-18 |
| CHAT5 | No chat caps (the model is local); only a 50 MB cap per file. | 2026-12-06 | CHAT-SAFE-20 |
| CTR1 | Reverse S8 and OPS7 for the PC itself and REQ-OPS-DEP-26: the home PC runs Stonks in Docker Compose in a WSL distro `stonks`, with `.wslconfig` memory 18 GB, swap 8 GB, no idle stop, gradual memory reclaim and sparse disk; one owner-approved read of the data folder for the rehearsal and one for the cutover; the PC never sleeps and Windows Update keeps active hours; the GHCR image is public; the native folder stays frozen 14 days; cutover not before Saturday 2026-12-19; no pre-logon start, no admin shutdown script, and an off-site restic repository later. | 2026-12-07 | REQ-OPS-DEP-1, -2, -3, -12, retired REQ-OPS-DEP-26, new REQ-OPS-DEP-27 to -31 |
| OPS12 | The deputy gets a new role that can only stop trading, not a second admin account. The deputy is named in the app, never in the repository. | 2026-12-13 | REQ-OPS-ABS-1, REQ-OPS-ABS-2 |
| OPS13 | An admin's absence never stops anyone's trading. Each trader is alerted about their own absence only. Replaces the 30-day stop on buys chosen earlier the same day (S10). | 2026-12-13 | REQ-OPS-ABS-5 |
| EXEC12 | A real-money portfolio needs protective stops, or its owner accepts the risk in writing. | 2026-12-13 | REQ-EXEC-DOWN-2 |
| DATA11 | Yahoo does not stand in for EODHD on real-money portfolios. They open nothing new until EODHD is back. | 2026-12-13 | REQ-DATA-LOSS-2 |
| S10 | Real money is the full responsibility of each trader alone, who has been warned and accepted the risk notice. Admins have no part in it. Replaces S2 and ACCT13. | 2026-12-13 | REQ-ACCT-REG-20, REQ-OPS-ABS-5 |
| FLOW18 | A trader opens the lockbox of their own strategy once, without an admin, and always sees how often they have opened those months. Replaces LAB2 for a person's own strategies. | 2026-12-14 | REQ-FLOW-HONEST-8, REQ-LAB-DATA-12 |

## Repeated tasks for the assistant

The owner asked for repeated tasks on 2026-12-24. The limits are the recommendation of [the study](../design/vibe-trading-study.md), lane 4A.

| ID | Decision | Reason | Date | Changes |
|---|---|---|---|---|
| TASK1 | A person can save questions that the assistant repeats on a schedule, and such a task may send a notice when it ends. A person has about ten tasks, one switch pauses all of them, and nothing is sent when nothing changed. Tasks never place, draft or approve an order. | Setting up the task is the person's own act, so its notice is not a call to come back. All tasks share one graphics card. | 2026-12-24 | CHAT-SAFE-29, CHAT-TASK-1 to CHAT-TASK-6 |

## Visual strategy building: decided by Claude

On 2026-12-14 the owner asked for visual strategy building in the Studio and asked Claude to decide. These are Claude's choices, not the owner's answers, and the owner can change any of them. The owner approved the plan on 2026-12-14. The reasons in full are in [visual-studio.md](../design/visual-studio.md).

| ID | Decision | Reason | Date | Changes |
|---|---|---|---|---|
| FLOW1 | One versioned document of typed blocks is the strategy. The map, steps, API, MCP and assistant all edit it, through one list of typed edits. | One source of truth, and the phone and the assistant get everything the desktop has. | 2026-12-14 | REQ-FLOW-DOC-1 to -7, REQ-FLOW-API-3 |
| FLOW2 | The editor is a guided map with five lanes plus an equal step list. Screens from 1100 px open on the map, smaller ones on the steps, and a test with people may change the first view. | The owner asked for visual building, while the best study found that people did better with steps. | 2026-12-14 | REQ-FLOW-MAP-1, -2, REQ-FLOW-STEP-1, REQ-FLOW-GOAL-2 |
| FLOW3 | Conditions are nested rows inside one block, never wired, and look the same in both views. | Mixing two notations in one task slowed people down. | 2026-12-14 | REQ-FLOW-MAP-4 |
| FLOW4 | Connections have nine types, and a wrong one cannot be made and says why. | A domain language prevents mistakes that a general tool allows. | 2026-12-14 | REQ-FLOW-WIRE-1, -2, -3 |
| FLOW5 | A strategy ends in holdings, never orders. Limits, risk rules, halts, the paper period and go-live checks stay outside it. | Safety must not be something a person can delete from a drawing. | 2026-12-14 | REQ-FLOW-TEST-4, REQ-FLOW-BLOCK-8, -9 |
| FLOW6 | Blocks come from a registry, carry versions from stage 3, and prove by test that they cannot read the future. | One module adds one block everywhere, and running strategies never change by surprise. | 2026-12-14 | REQ-FLOW-BLOCK-1, REQ-FLOW-TIME-2, REQ-FLOW-VER-4 |
| FLOW7 | Values on blocks show signals and counts only, free of charge, and are never called live. Performance needs a tap and counts as a look. | Play stays instant and each look at a result is deliberate (P2). | 2026-12-14 | REQ-FLOW-LIVE-3, REQ-FLOW-HONEST-1, -2, REQ-FLOW-LANG-3 |
| FLOW8 | Looks belong to a strategy with all its copies and versions, on every route that can run its rules, and the lab judges it by that count. A copy sent to another person starts its own count. | All rule drafts share one class count today, and the plain backtest route skips the Studio's count. | 2026-12-14 | REQ-FLOW-HONEST-3, -4, -14, -15, REQ-FLOW-SHARE-2 |
| FLOW9 | All tests of a Studio strategy stop at its practice end, 12 months back at creation. This changes Studio backtests, which read up to today now. | A lockbox that backtests can read is not locked (P7). | 2026-12-14 | REQ-FLOW-HONEST-7, -16, REQ-FLOW-MIG-5 |
| FLOW10 | The lockbox opens once per strategy, for one frozen version, answers in words, and says how often the person has opened the same months. The trader opens it without an admin (FLOW18). | A reused final check wears out, also when twenty strategies share it. | 2026-12-14 | REQ-FLOW-HONEST-8, -9 |
| FLOW11 | A quick test uses up to 20 names and 5 years with the real engine and costs on. | Saving on years makes luck look best, so it saves on names. | 2026-12-14 | REQ-FLOW-TEST-1, REQ-FLOW-SPEED-3 |
| FLOW12 | Previews run on the server in one worker process of their own, never in the browser and never as a thread of the app. | One answer, point in time data, honest counting, and work that can be capped and stopped. | 2026-12-14 | REQ-FLOW-LIVE-4, -6, -7, -13 |
| FLOW13 | The first map is our own drawing with an Add button and a limit line to drag. Drag and connect opens stage 3, with Foblex Flow behind one adapter if it wins a two day trial. Trial done on 2026-12-28: it passed on size, speed, touch and the keyboard, but cannot keep the lanes as an ordered list for a screen reader, so drag and connect is on our own map. | The Add button builds every strategy, so the values come first. One person maintains the library. | 2026-12-14 | REQ-FLOW-LIVE-12, REQ-FLOW-MAP-3, REQ-FLOW-SPEED-4, -5 |
| FLOW14 | Layout is automatic and saved apart from the meaning. | Moving a box must never change a result or a count. | 2026-12-14 | REQ-FLOW-DOC-4 |
| FLOW15 | No live co-editing. Saves carry a revision and a conflict is refused with a choice. Sharing is a file first. | A merge can create a strategy that nobody chose. | 2026-12-14 | REQ-FLOW-VER-1, -2, REQ-FLOW-SHARE-1, -2 |
| FLOW16 | The assistant proposes small checked edits that the trader accepts, never opens the lockbox, never puts a strategy on trial and never promises profit. | A valid strategy is not the same as the one that was meant. | 2026-12-14 | REQ-FLOW-AI-1 to -7 |
| FLOW17 | Version 1 drafts open as flows, and flows run on today's rule engine until stage 3 brings blocks it cannot express. The old form goes away once the steps pass its tests. | Nothing may change under a running strategy, and two editors must not live on. | 2026-12-14 | REQ-FLOW-DOC-7, REQ-FLOW-MIG-1 to -4 |
| FLOW19 | A lab run of a strategy with one setting runs one trial, not 20 copies. Its luck bar uses the spread of its own earlier looks, and the two tests that compare many settings say "Not needed: one setting". | Copies have no spread, so the luck bar is zero today whatever the count. | 2026-12-14 | REQ-FLOW-HONEST-4, -17 |
| FLOW20 | A strategy can be drawn on its own stored list only once the trading run scores it over that list. Until then it chooses from the daily list. | Otherwise it tests on one list and trades another. | 2026-12-14 | REQ-FLOW-BLOCK-19, -20, REQ-FLOW-TEST-10 |
| FLOW21 | Groups, sleeves, mixed own-sized strategies, code blocks, options and intraday flows have no rows yet. | High cost, and no flow exists that needs them. | 2026-12-14 | [flow.md](flow.md#later-without-rows) |

## Beyond the competitors: decided by Claude

On 2026-12-14 the owner asked for the requirements that make Stonks better than QuantConnect, Composer, NautilusTrader, Freqtrade and Portfolio123. These are Claude's choices, not the owner's answers, and the owner can change any of them. The owner has not approved the plan yet. The reasons in full are in [beyond-competitors.md](../design/beyond-competitors.md). LEAD1 to LEAD8, LEAD23 and LEAD24 were questions to the owner. Their answers are in the [second table](#ten-open-questions-answered-by-claude).

| ID | Decision | Reason | Date | Changes |
|---|---|---|---|---|
| LEAD9 | All rows live in one area, LEAD, in the order of the owner's gaps, and cite the area they tighten. | One plan to read and approve, and no existing row is copied. | 2026-12-14 | [lead.md](lead.md) |
| LEAD10 | Stonks aims to win on honesty, safety and fit for the EU. It does not chase the number of users, strategies, brokers, factors or machines. | Those counts cannot be won by a family install, and most add little for one person. | 2026-12-14 | REQ-LEAD-LIB-3, REQ-LEAD-BRK-5, REQ-LEAD-SPEED-3 |
| LEAD11 | Stage 0 comes first: wrong numbers and history that cannot be recovered later. | Each day without stored estimates is lost for good. | 2026-12-14 | REQ-LEAD-HIST-5, REQ-LEAD-COIN-1, REQ-LEAD-LIVE-10, -11 |
| LEAD12 | A record is declared before it starts, sealed after each session in a public and a private layer, and checked against the broker each month. An outside timestamp is a switch of the record's owner and sends only a hash. | Triggers can be dropped by whoever owns the PC, so they prove nothing to an outsider. A stranger can check the public layer only, so the page says the private figures stay unproven. | 2026-12-14 | REQ-LEAD-SEAL-1 to -8, REQ-LEAD-PUB-8 |
| LEAD13 | Real result, model book and replayed test share one chart, one phrase and one rule everywhere. | Two charts with two rules would disagree. | 2026-12-14 | REQ-LEAD-GAP-1 to -4 |
| LEAD14 | A plan is a small block of its own that only buys. It never moves money from a bank, and its money left over is carried. | A savings habit is not a trading edge, and Stonks is not a payment service. | 2026-12-14 | REQ-LEAD-PLAN-1, REQ-LEAD-CASH-1, REQ-LEAD-BUY-1, -4 |
| LEAD15 | Fractions are a fact about a broker and an instrument, not a setting. Unknown means whole shares. | A wrong guess is a refused order. | 2026-12-14 | REQ-LEAD-BUY-7 to -10 |
| LEAD16 | The library shows evidence levels, keeps failures visible and ranks strategies, never people. LEAD5 allows it. | A list sorted by return shows the luckiest entries first (P3). | 2026-12-14 | REQ-LEAD-LIB-1 to -5, REQ-LEAD-IDEA-2 |
| LEAD17 | Every route passes one shared suite before it may take live orders, and a crypto key that can withdraw is refused. | A few proven routes are worth more than many untested ones. | 2026-12-14 | REQ-LEAD-BRK-1 to -5, REQ-LEAD-COIN-8 |
| LEAD18 | No crypto perpetual futures, and options strategies only with a known worst loss. | EU rules for retail clients and P25. | 2026-12-14 | REQ-LEAD-COIN-23, REQ-LEAD-OPT-3 |
| LEAD19 | Strategies decide on bars of one minute or longer. Ticks and market depth serve fills and cost estimates only. | A home line and 3 depth symbols cannot compete on speed, and the existing out-of-scope line stays. | 2026-12-14 | REQ-LEAD-TICK-1 to -5 |
| LEAD20 | Stonks keeps its own engine and uses NautilusTrader and LEAN only to measure it, losses published. | One order pipeline keeps test and real trading the same (P21). | 2026-12-14 | REQ-LEAD-SPEED-1 to -5 |
| LEAD21 | Grade old statements now, then load the SEC's free figures. Buy no data before the gap is measured. | Free data may be enough. | 2026-12-14 | REQ-LEAD-HIST-1, -8, -15 |
| LEAD22 | A ranking system behaves as a factor, and the tear sheet grows into the rank test. | One engine for the screener, the Studio and the lab (P44). | 2026-12-14 | REQ-LEAD-RANK-1, -2, -7 |

### Ten open questions, answered by Claude

LEAD1 to LEAD8, LEAD23 and LEAD24 were asked to the owner. On 2026-12-22 the owner asked Claude to answer them. These answers are Claude's, not the owner's, and the owner can change any of them. What still needs a person is in [open-questions.md](open-questions.md).

| ID | Decision | Reason | Date | Changes |
|---|---|---|---|---|
| LEAD1 | The first real-money portfolio trades a strategy on single US stocks, inside today's submit window. It does not use the shortcut that promotes a strategy before its go-live check passes, which stays available to every trader as today. The amount and the broker account are the trader's own choice at go-live (S10). Stonks shows the yearly cost as a share of the amount, advises keeping it under 1% and advises a separate account. No row waits for the amount. | It works with today's window, and an EU retail account cannot buy US funds. A record that starts before the check proves less. | 2026-12-22 | REQ-LEAD-START-5 stays a should, REQ-LEAD-START-6 |
| LEAD2 | A person may publish their own record, by their own choice only, in percentages, without tickers or amounts, at a neutral address without an account name. It may be built now. It stays off, and nothing can be published from an install until its owner has recorded that a legal check was done. No published page shows an index line, for good (LEAD37). S8 stays true for the app itself. | An honest record is worth more when others can check it. Public results can count as advice in the EU, so publishing waits for a person who checked. | 2026-12-22 | REQ-LEAD-PUB-1 to -10, [books.md](books.md) out of scope |
| LEAD3 | The LICENSE stays exactly as it is: all rights reserved, and outside use needs the owner's written permission. The README, the guides and the docs check say the same. There are no outside testers (LEAD37). | Rights given to strangers are hard to take back, so Claude does not give them on the owner's behalf. | 2026-12-22 | REQ-LEAD-TRY-1 can be built, REQ-LEAD-TRY-2, REQ-LEAD-TRY-3 retired |
| LEAD4 | (a) A fixed mix plan needs no lab tests. It keeps the paper days, the live stages and the account checks. (b) One broad fund may be the whole mix, only in a fixed mix plan, only when Stonks can look through its holdings, and confirmed once by the trader. Every other portfolio keeps the cap per ticker. (c) The drawdown halt stops plan buys, and the plan page says so. Look at it again after 6 months of real use. | A fixed mix claims no edge, so there is nothing for the lab to test. A broad fund already spreads the risk that the cap limits. A halt that lets some buys through does not protect the money. | 2026-12-22 | REQ-LEAD-PLAN-3, REQ-LEAD-BUY-3, REQ-PORT-RULE-5 |
| LEAD5 | This install may have a library of members' strategies, inside this install only. Strategies are ordered by evidence. People are never ranked. | S3 already allows sharing, and each strategy on trial is already visible to everyone. | 2026-12-22 | REQ-LEAD-LIB-1 to -10, REQ-LEAD-AI-3, out of scope in [ux.md](ux.md) and [flow.md](flow.md) |
| LEAD6 | Crypto exchanges are allowed, Kraken first, through the CCXT library behind a seam. A second exchange waits for REQ-LEAD-COIN-19. Bitvavo is not built (LEAD26). Coins at Interactive Brokers come after that. Saxo is decided after its fees, custody cost and terms are confirmed. Futures are for research and paper only, so live futures stay out of scope. Official public APIs only. LEAD27 decides on Saxo. | Kraken has an EU licence, allows bots and holds stops at the exchange. One proven route is worth more than many untested ones. | 2026-12-22 | The rows that connect an exchange (REQ-LEAD-COIN-5 to -22, -24 and -25), REQ-LEAD-BRK-11, REQ-LEAD-FUT-5 is not built, out of scope in [exec.md](exec.md) and [live-trading.md](../design/live-trading.md) |
| LEAD7 | The data vendor's live prices are shown only to the holder of the data key, as a permanent rule (LEAD37). Other people use live prices from their own broker login. For the key holder, live prices are on by default for the screen and for alerts when the key includes the stream. Each trader may start an intraday portfolio on paper alone, without an admin and without editing a file. The admin keeps one switch that turns all of it off. Narrows S4 for live prices only and changes ADV11. LEAD25 applies the same rule to all data of the vendor. | The holder of the key uses it privately. Paper trading risks no money, so it needs no admin. | 2026-12-22 | REQ-LEAD-LIVE-1, -9, REQ-LEAD-INTRA-1, -2, REQ-ADV-STREAM-1, REQ-ADV-PROC-1, REQ-ADV-XC-2, REQ-DATA-GOV-4, REQ-QUAL-COMP-4 |
| LEAD8 | Up to 5,000 names for rank tests and ranking backtests on daily bars only, as a queued job that waits for free memory. Every other run keeps the limit of 1,000 (LAB8). | Ranking the whole US market needs 3,000 to 5,000 names. | 2026-12-22 | REQ-LAB-PERF-1, REQ-LEAD-RANK-11 |
| LEAD23 | Follows S10, the later owner decision. The portfolio's own trader turns live options on for that portfolio and sets its approval level, with a fresh second factor and a reason that is logged. The admin keeps only the switch that turns live options off for the whole install. This replaces the admin step per portfolio in ADV11 and REQ-ADV-OPTLIVE-4. Known worst loss only, the broker's approval and the live stages stay. | S10 says real money is each trader's own responsibility and admins have no part in it. | 2026-12-22 | REQ-LEAD-OPT-5, REQ-ADV-OPTLIVE-1, REQ-ADV-OPTLIVE-4, REQ-ADV-XC-2 |
| LEAD24 | Practice on an exchange's live prices takes the place of `broker_paper` only where the exchange has no test account. The read-only stage stays. Practice asks for the same 20 clean sessions, then each order type goes through the exchange's check-only mode where it has one, and the first 10 real orders are held to the exchange's smallest size. Every route that has a test account keeps `broker_paper`. Changes EXEC4 for those exchanges only. | Kraken spot and Bitvavo have no test account. Practice does not prove that real orders, cancels and fills work, so the check-only step and the small first orders make up for it. | 2026-12-22 | REQ-LEAD-COIN-18, REQ-EXEC-STAGE-1, -2, -14 |

### Decisions of 25 December 2026

On 2026-12-25 the owner answered the open decisions and asked Claude to decide some of them. The Who column says which is which. The owner can change any of them.

| ID | Decision | Reason | Who | Date | Changes |
|---|---|---|---|---|---|
| LEAD25 | The data plan covers one person, the holder of the data key. No data of the vendor is shown to other people, in any form. Other people use a data source of their own. After the plan ends, its holder may keep the stored data and what was made from it, for their own private use only. It is never passed on. Replaced by LEAD37 on 2026-12-29 where it waited for the vendor's answer: the limit is permanent and nothing is asked. | The vendor's pages on [personal use](https://eodhd.com/help/personal-use) and [storage](https://eodhd.com/help/storage) say so, and name family members. | Claude, at the owner's request | 2026-12-25 | REQ-DATA-GOV-4, REQ-DATA-LOSS-8, REQ-DATA-SRC-11, REQ-QUAL-COMP-4, REQ-LEAD-LIVE-9. Replaces S4 and QUAL3 for vendor data |
| LEAD26 | Bitvavo is not built: no orders, no account sync, no prices, directly or through an aggregator. A file that a person exported there may be imported. This is final (LEAD37). | Its developer agreement bars an app that also supports a competing service. | Claude, at the owner's request | 2026-12-25 | REQ-LEAD-COIN-20 retired, `src/stonks/connections/route_policy.py` |
| LEAD27 | Saxo is not added now. Later it may serve one person's own account, on an install that this person runs and uses alone. | Its fees and fractions are only partly confirmed, and its terms allow a personal app for its owner only. | Claude, at the owner's request | 2026-12-25 | REQ-LEAD-BRK-11 |
| LEAD28 | Outside testers get a personal written test licence from the copyright holder: one named person, free, 90 days, paper portfolios only, on their own computer with their own data. They get no account on this install. The LICENSE file stays as it is. Replaced by LEAD37 on 2026-12-29: there are no outside testers and no test licence. | It ends by itself and gives no lasting rights. A lawyer reads the text before the first tester signs. | Claude, at the owner's request | 2026-12-25 | REQ-LEAD-TRY-3 retired |
| LEAD29 | Publishing results stays off. Claude's own review of the rules does not count as the legal check that LEAD2 asks for. | Only a qualified person can give that check. | Claude, at the owner's request | 2026-12-25 | REQ-LEAD-PUB-10 stays open |
| LEAD30 | The daily run covers the S&P 500. | The owner's choice. | Owner | 2026-12-25 | A setting of the install, not a new default |
| LEAD31 | There is no plan to charge for Stonks. Licences are still chosen as if it might happen, so vectorbt never becomes a dependency. | It costs nothing, because the vectorised tests are our own code. | Claude, at the owner's request | 2026-12-25 | None |
| LEAD32 | Contract terms and expiry rules of futures may be ported from LEAN under Apache 2.0, with its licence text in `third_party/lean/`, for 12 contracts only: MES, MNQ, M2K, MYM, ZT, ZF, ZN, ZB, MGC, SIL, MCL and M6E. Each value is checked against the exchange's page first. Live futures stay out of scope. | A short list is small enough to check. | Claude, at the owner's request | 2026-12-25 | REQ-LEAD-FUT-1, REQ-LEAD-FUT-4, REQ-LEAD-FUT-5 retired |
| LEAD33 | `libgomp1` and LightGBM stay out of the image until LightGBM beats `hist_gbm` on the same features, folds, costs and number of trials: a better rank IC in at least 4 of 5 folds, and a gain in Sharpe after costs above zero with 95% confidence. | `hist_gbm` does nearly the same job with no extra package. | Claude, at the owner's request | 2026-12-25 | None |
| LEAD34 | The speed benchmark may install LEAN and NautilusTrader, each apart from Stonks and with a pinned version. Neither is shipped or on the trading path. | A speed claim needs real rivals. | Claude, at the owner's request | 2026-12-25 | REQ-LEAD-SPEED-1 to -4 |
| LEAD35 | No order book data is bought. | Strategies decide on bars of one minute or longer (LEAD19). | Claude, at the owner's request | 2026-12-25 | None |
| LEAD36 | One deep ranking model, TRA from Qlib, may be tried, in the lab only and as an optional install. It is never in the default image and passes the same survival tests as every strategy. | The owner wants to try it in the lab. | Owner | 2026-12-25 | REQ-LEAD-RANK-21 (new) |
| LEAD37 | Stonks is for personal use only. No vendor is asked for permission, nothing waits for a vendor's answer, and the app shows no licence question or licence warning about its data. The data of the install's key is shown only to the holder of that key, as a permanent rule. Published pages show no index line. There are no outside testers and no test licence. Everything that only waited for one of these is closed. The licence check of the open source code and model weights that Stonks ships stays. | Private use leaves nothing to ask. | Owner | 2026-12-29 | REQ-DATA-LOSS-8 and REQ-LEAD-TRY-3 retired, REQ-DATA-GOV-4, REQ-DATA-SRC-11, REQ-QUAL-COMP-4, REQ-LEAD-LIVE-9, REQ-LEAD-HIST-15, REQ-LEAD-BRK-7, REQ-LEAD-COIN-20, REQ-LEAD-PUB-4, REQ-LEAD-PUB-10. Replaces LEAD25 and LEAD28 where they wait for someone, and changes LEAD2, LEAD3, LEAD6, LEAD7 and LEAD26 |
| CHAT6 | Requests on the shared GPU run strictly first in, first out. | It is fair and easy to explain, and grouping would save little. | Claude, at the owner's request | 2026-12-25 | CHAT-MODEL-25 |
