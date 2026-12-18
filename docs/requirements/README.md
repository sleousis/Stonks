# Platform requirements

This folder is the one list of what Stonks must do. Each area file holds numbered requirements, one testable sentence each, with a priority, a status and the evidence behind it. Use it to plan work, to review a PR against what was promised, and to see what is still missing.

Owner correction (2026-12-06): Stonks has **open sign-up**. Anyone who reaches the platform can register an account, and an admin can still create accounts. Every file follows that. Sign-up itself is [acct.md](acct.md) section 15 (REG). The cross-cutting bar for it is [quality.md](quality.md) section 4 (OPEN).

Owner decisions (2026-12-06): the owner answered every open question, recorded in [decisions.md](decisions.md). Stonks is a family install on the owner's home PC, reached over Tailscale, with the owner's EODHD key serving everyone and no per-person quotas or sign-up rate limits.

## How to read a row

| Column | Meaning |
|---|---|
| ID | `REQ-<AREA>-<SUB>-<n>`, for example `REQ-ACCT-REG-4`. The assistant chat uses `CHAT-<SUB>-<n>`. Numbers are stable: a new row takes the next number in its sub-area, and a number is never reused. |
| Requirement | One testable sentence. |
| Priority | `must`: v1 ships without it only by an owner decision. `should`: v1 target. `could`: later, or if cheap. `goal` marks a retired row kept so its ID stays stable; it is not counted. |
| Status | `existing`: the code does it today, and the row cites the code or test. `partial`: built in part, the gap is named. `new`: not built. A note may follow the word (`existing: src/...`). The assistant chat file has no status column ("No status" in the index). |
| Evidence | Paths are relative to the repo root. Some files define short forms in their "How to read this" section (`svc` = `src/stonks/auth/service.py`, `tu/` = `tests/unit/`). |
| Source | Where the requirement comes from: code, a doc, a principle (`P12`), an external standard, the owner, or "Intent review" for rows from the open sign-up and cross-area review of 2026-12-06. |

Each file ends with "Conflicts resolved" and "Out of scope". Owner answers are in [decisions.md](decisions.md), and any new open question goes into [open-questions.md](open-questions.md).

## Index

The table is generated. Run `uv run python -m tools.requirements_check --write-index` after changing rows.

<!-- requirements-index:start -->
| Area | Covers | Total | Must | Should | Could | Existing | Partial | New | No status |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| [DATA](data.md) | Data | 170 | 115 | 47 | 8 | 151 | 11 | 8 | 0 |
| [UNIV](univ.md) | Universes, screener, calendars, factors and market pages | 148 | 93 | 50 | 5 | 105 | 18 | 25 | 0 |
| [LAB](lab.md) | Research lab | 170 | 127 | 37 | 6 | 139 | 9 | 22 | 0 |
| [STRAT](strat.md) | Strategies, Studio, registry and model lifecycle | 192 | 132 | 50 | 10 | 155 | 19 | 18 | 0 |
| [FLOW](flow.md) | Visual strategy building (Strategy Studio flows) | 144 | 112 | 31 | 1 | 17 | 14 | 113 | 0 |
| [PORT](port.md) | Portfolio, risk, tick, halts and P&L | 157 | 127 | 27 | 3 | 145 | 7 | 5 | 0 |
| [EXEC](exec.md) | Execution | 180 | 123 | 49 | 8 | 162 | 14 | 4 | 0 |
| [ACCT](acct.md) | Accounts, auth and settings | 191 | 142 | 43 | 6 | 177 | 11 | 3 | 0 |
<<<<<<< HEAD
| [NOTIF](notif.md) | Notifications and alerts | 163 | 104 | 49 | 10 | 128 | 9 | 26 | 0 |
| [BOOKS](books.md) | Books | 191 | 148 | 38 | 5 | 166 | 18 | 7 | 0 |
=======
| [NOTIF](notif.md) | Notifications and alerts | 163 | 104 | 49 | 10 | 120 | 13 | 30 | 0 |
| [BOOKS](books.md) | Books | 191 | 148 | 38 | 5 | 175 | 9 | 7 | 0 |
>>>>>>> origin/main
| [ADV](adv.md) | Advanced trading | 192 | 128 | 56 | 8 | 160 | 16 | 16 | 0 |
| [UX](ux.md) | Console experience | 195 | 144 | 48 | 3 | 172 | 13 | 10 | 0 |
| [OPS](ops.md) | Operations | 239 | 155 | 76 | 8 | 193 | 14 | 32 | 0 |
| [API](api.md) | Interfaces (REST API, MCP, CLI, OpenAPI client, docs) | 165 | 95 | 56 | 14 | 137 | 22 | 6 | 0 |
| [QUAL](quality.md) | Quality | 156 | 122 | 32 | 2 | 130 | 16 | 10 | 0 |
| [LEAD](lead.md) | Beyond the competitors | 225 | 147 | 68 | 10 | 0 | 68 | 157 | 0 |
| [CHAT](assistant-chat.md) | Assistant chat | 483 | 280 | 180 | 23 | 0 | 0 | 0 | 483 |
<<<<<<< HEAD
| **Total** | | **3361** | **2294** | **937** | **130** | **2119** | **279** | **480** | **483** |
=======
| **Total** | | **3361** | **2294** | **937** | **130** | **2138** | **274** | **466** | **483** |
>>>>>>> origin/main
<!-- requirements-index:end -->

## Cross-area journeys

The journeys below cross several files. Each step names the rows that carry it.

1. **Register and get the first alert, no admin and no broker.** Landing page, Create account and the terms (REQ-ACCT-REG-1, REQ-ACCT-REG-6, REQ-ACCT-REG-7), verify the email (REQ-ACCT-REG-2, REQ-UX-STATE-5), enrol an authenticator (REQ-ACCT-MFA-1, REQ-UX-A11Y-14), follow a strategy in paper or notify (REQ-ACCT-SUB-1, REQ-ACCT-ROLE-12), link Telegram or push (REQ-NOTIF-TG-2). Target: 10 minutes and 15 taps on a phone (REQ-UX-HELP-12). Phone rules: REQ-ACCT-REG-19.
2. **Research to paper.** Run the lab (REQ-LAB-RUN-1), read the verdict with its hypothetical label (REQ-LAB-UI-5), register On trial (REQ-LAB-XAREA-7), go-live check and promotion (REQ-STRAT-GATE-1), follow in paper (REQ-ACCT-SUB-1). Others see returns labelled Backtest, Paper or Live (REQ-UX-DATA-5, REQ-STRAT-INV-8).
3. **Paper to real money.** Paper days and blockers (REQ-ACCT-SUB-5, REQ-ACCT-SUB-12), the account checks for self-registered people (REQ-ACCT-REG-5) and the admin grant (REQ-ACCT-REG-20), one view of every gate left (REQ-UX-MONEY-13), switch to approve or auto (REQ-ACCT-SUB-4, REQ-ACCT-SUB-7), live stages (REQ-EXEC-STAGE-1, REQ-EXEC-STAGE-2), pre-trade caps (REQ-PORT-PRE-1, REQ-PORT-PRE-2).
4. **Alert to chart to order.** A price, screen or signal alert (REQ-NOTIF-PRICE-10, REQ-NOTIF-TRADE-11) opens the ticker page and a prefilled ticket (REQ-UX-XAREA-5) that runs every check (REQ-EXEC-MAN-2) and shows its PAPER or LIVE stamp (REQ-EXEC-MAN-6).
5. **Stop trading.** Stop trading from any page in two taps (REQ-EXEC-HALT-8), cancels at the broker (REQ-PORT-HALT-6, REQ-PORT-HALT-9), resume with a reason, phrase and second factor (REQ-PORT-HALT-10, REQ-EXEC-HALT-4). Telegram `/kill` (REQ-NOTIF-TG-5).
6. **Ask the assistant.** Answers name their data source and as-of date and give no advice (REQ-UX-XAREA-6, [assistant-chat.md](assistant-chat.md) GRND and SAFE sections), with no per-person quota (decision S6, CHAT-SAFE-20).
7. **Leave.** Download my data (REQ-ACCT-REG-10, REQ-ACCT-ID-11), delete the account with a grace period (REQ-ACCT-REG-9, REQ-ACCT-ID-12), and what each area removes or keeps (REQ-BOOKS-SEC-4, REQ-UNIV-OPEN-6).
8. **Run the family install.** The home PC in Docker Compose in a WSL distro (REQ-OPS-DEP-27, REQ-OPS-DEP-28), reached over Tailscale (REQ-QUAL-PORT-7), off-machine backup (REQ-OPS-BAK-13), mail that arrives (REQ-OPS-DEP-24), privacy notice (REQ-OPS-DEP-25, REQ-QUAL-PRIV-1), the sign-up switch (REQ-ACCT-REG-13), and the recorded data licence decision (REQ-DATA-GOV-4).
9. **From an idea to paper, by drawing.** Open a working example (REQ-FLOW-START-1), add blocks on the map or in the step list (REQ-FLOW-MAP-2, REQ-FLOW-STEP-1), drag a limit and watch every block show its values (REQ-FLOW-LIVE-1, REQ-FLOW-LIVE-12), tap See how it did for a counted quick test (REQ-FLOW-HONEST-1, REQ-FLOW-TEST-1), read one plain verdict and one next step (REQ-FLOW-TEST-8, REQ-FLOW-TEST-9), ask why it bought a name (REQ-FLOW-TRACE-2), write the hypothesis and run the lab (REQ-STRAT-STUDIO-23, REQ-STRAT-STUDIO-8), put it on trial (REQ-STRAT-STUDIO-11), follow it in paper (REQ-ACCT-SUB-1). Target: the first test within 10 minutes without help (REQ-FLOW-GOAL-1), and the whole path works on a phone (REQ-FLOW-PHONE-1).
10. **200 euro every month.** Create a plan on paper or as reminders (REQ-LEAD-PLAN-1, REQ-LEAD-PLAN-2, REQ-LEAD-EASE-1), see its cost and test it on the past (REQ-LEAD-COST-1, REQ-LEAD-SIM-1), get the list on the day (REQ-LEAD-MSG-1), carry what is left (REQ-LEAD-BUY-4), and move to real money through the same stages as any portfolio (REQ-LEAD-PLAN-3). Planned, not built.
11. **A record others can check.** Declare it before the first session (REQ-LEAD-SEAL-1), trade through the live stages (REQ-EXEC-STAGE-1), seal each day (REQ-LEAD-SEAL-2), see the real result next to the test (REQ-LEAD-GAP-2), match each month with the broker (REQ-LEAD-SEAL-7), and publish only by choice (REQ-LEAD-PUB-1). Planned, not built.

## Citing an ID

- **PR:** list the rows the change implements or changes in the PR body, for example `Implements REQ-ACCT-REG-1, REQ-ACCT-REG-2`.
- **Test:** put the ID in the test docstring or a comment above it, for example `"""REQ-ACCT-REG-3: sign-up never tells whether an email has an account."""`. A search for the ID then finds the requirement, the code and the proof.
- **Commit and issue:** the same ID text, so `git log -S REQ-ACCT-REG-3` finds the history.

## Keeping it current

- A PR that changes behaviour updates the rows it touches in the same PR: a new row for new behaviour, `new` or `partial` to `existing` with the code and test as evidence, a changed sentence when the behaviour changes. Docs are always current.
- Never renumber or reuse an ID. A dropped requirement keeps its row with priority `goal` or a note that it was retired.
- An answered open question is applied to its rows, deleted from [open-questions.md](open-questions.md) and recorded in [decisions.md](decisions.md).
- `uv run python -m tools.requirements_check` checks the folder: IDs well formed, unique and in the right file, valid priorities and statuses, every `existing` row citing a path that exists, and this index up to date. It prints the counts. Add `--warnings` to list cited paths that no longer exist. The unit test `tests/unit/test_requirements_check.py` runs the same check in CI, so a moved file or a stale index fails the build.

## Files

| File | Area |
|---|---|
| [data.md](data.md) | Sources, ingest, quality, point in time, the lake, backfill |
| [univ.md](univ.md) | Universes, screener, calendars, factors, market pages |
| [lab.md](lab.md) | Lab runs, tuning, survival tests, trial ledger, verify |
| [strat.md](strat.md) | Strategy catalog, Studio, registry, go-live, model lifecycle |
| [port.md](port.md) | Construction pipeline, risk rules, tick, halts, P&L |
| [exec.md](exec.md) | Brokers, orders, tickets, algos, live stages, reconcile |
| [acct.md](acct.md) | Accounts, sign-in, 2FA, roles, portfolios, follows, settings, sign-up |
| [notif.md](notif.md) | Notifications, push, email, Telegram, alerts, briefings |
| [books.md](books.md) | Journal, TCA, P&L, cash flows, tax, FX, insights, imports |
| [adv.md](adv.md) | Options, streaming, intraday engine, forecasting |
| [ux.md](ux.md) | The console: shell, navigation, phone, states, words, roles |
| [ops.md](ops.md) | Deploy, scheduler, backups, health, CI, capacity |
| [api.md](api.md) | REST API, MCP, CLI, OpenAPI client, docs |
| [quality.md](quality.md) | Cross-cutting: resilience, performance, security, open sign-up, privacy, accessibility |
| [lead.md](lead.md) | What makes Stonks better than its competitors: a real-money record, regular investing, a library, more routes, live prices, crypto, options, ranking ([plan](../design/beyond-competitors.md)) |
| [assistant-chat.md](assistant-chat.md) | The assistant chat |
| [decisions.md](decisions.md) | The owner's answers to the open questions and the rows each changed, and the choices Claude made for the Studio and for LEAD |
| [open-questions.md](open-questions.md) | Questions still waiting for the owner |
