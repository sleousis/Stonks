# Testing

Stonks has three kinds of tests.

| Kind | Where | Runs by default |
|---|---|---|
| Unit and integration | `tests/unit`, `tests/integration` | yes |
| Live vendor contracts | `tests/integration/live` | no, needs `STONKS_RUN_LIVE_TESTS=1` |
| End to end in a browser | `tests/e2e` | no, needs `-m e2e` |
| Paper soak, long run | `tests/soak` | no, needs `-m soak` (the smoke run is in the default suite) |

```bash
uv run pytest -n auto          # the default suite, no network, no browser
uv run pytest -n auto -m "not slow"   # a quicker loop: skips the tests marked slow
```

Tests that take several seconds carry `@pytest.mark.slow`. They still run by default and in CI.

## Migrated templates

A new lake or state DB in a test is not migrated from empty. `tests/fixtures/db_templates.py` migrates once per set of migration files into a template folder under the system temp folder (`stonks-test-templates/<kind>-<hash>`), and each test gets a copy. The hash covers the migration files, the store code that runs them and the DuckDB and SQLite versions, so a branch with new migrations builds its own template, and every worker and later run reuses it. Measured on 2026-12-21: a new lake takes 0.07 s instead of 0.28 s, a new state DB 0.04 s instead of 0.66 s, and a sample of 131 lake-heavy tests ran in 39.5 s instead of 52.3 s on 2 workers.

The migration tests themselves (modules named `*migration*`, `state_roundtrip`, `state_transactions`, `db_templates`) migrate for real. Mark any other test `real_migrations` when it must migrate from empty.

## Breaking one part on purpose

`tests/faults/` runs the app with one part broken. `tests/faults/harness.py` holds the faults, so every stall or crash fix can reuse them. A test asks for the `faults` fixture and breaks a part for the length of a `with` block.

| Fault | What it does |
|---|---|
| `lake_held(path)` | Another real process holds the lake's write lock. |
| `state_held(path)` | Another connection holds the state database's write lock. |
| `slow_state()` | Every state query waits until the block ends. |
| `full_disk()` | Every write to the lake and the state database fails as on a full disk. Reads still work. |
| `vendor(status)` | An EODHD source whose every answer is that status, such as 401 or 402. |
| `broker_timeout()` | A broker whose every call times out. |
| `dead_model()` | The address of a model server that is not there. |
| `hanging()` | A call that never answers, to put in place of a slow read. |

```bash
uv run pytest -n 2 tests/faults
```

## End to end in one command

Build the console once, install Chromium once, then run the suite:

```bash
(cd web && npm ci && npm run build)
uv run playwright install chromium
uv run pytest -m e2e tests/e2e
```

Add `--headed` to watch the browser, or `--slowmo 300` to slow it down. Run one journey with `-k`, for example `-k "kill_switch and phone"`.

To run the journeys in parallel, add `-n 2 --dist loadgroup`. Each xdist worker builds its own stack: its own temp folder, stores, seeded people and free port. `tests/e2e/conftest.py` puts each journey in the group `<file>::<viewport>`, and `--dist loadgroup` runs a group on one worker, in order. So a file's desktop and phone journeys may run on different stacks: never let one viewport rely on state the other left. Keep each worker count low on a small machine: every worker runs a server and a browser.

## What the suite starts

```mermaid
flowchart LR
  F[Canned market data] --> P[Ingest pipeline]
  P --> L[(Lake)]
  S[Seed people, strategies, books] --> T[(State)]
  L --> A[stonks serve]
  T --> A
  D[web/dist] --> A
  A --> B[Headless Chromium]
```

`tests/e2e/stack.py` builds a throwaway install in a temp folder:

- Both stores are migrated.
- Canned bars go in through the real ingest pipeline. `AAA.US` rises, `BBB.US` has a 2:1 split, `CCC.US` pays a dividend, `SPY.US` is the benchmark and `BTC-USD.CC` is crypto. The data ends on the last weekday before today.
- An admin and a trader are enrolled with known TOTP secrets. Tests compute codes with `pyotp`.
- The trader has a paper book with its own cash. The admin has the default book.
- Four active buy and hold strategies, one per ticker, so a tick limited to one ticker places one order. One shadow strategy per viewport waits for the promote journey.
- `stonks serve` runs on a free localhost port with the built console. `tests/e2e/serve.py` swaps every data source for the canned one, so nothing reaches a vendor. The broker is the simulated one. The fake connection providers `fake` and `fake_trading` are enabled.
- The assistant is on, but its model is `tests/e2e/fake_assistant.py`: a keyword model that reads the portfolio, asks for the kill switch, or greets. No model server runs.

To click around the same stack by hand:

```bash
uv run python -m tests.e2e.stack --root .e2e-stack --port 8765
```

It writes the test sign-ins (emails, password and TOTP secrets) to `credentials.txt` in the `--root` folder and prints that path.

## Why Playwright for Python

The suite uses `pytest-playwright`, not Playwright Test in `web/e2e`.

- The stack is Python. The fixtures seed the stores, compute TOTP codes and publish notifications with the same code the server uses.
- One runner, one report and one set of markers for the whole repo.
- The `e2e` marker keeps it out of the default run with no extra config.

## The journeys

Every journey runs twice, on a desktop (1280 by 800) and on a phone (375 by 812).

| Journey | What it proves |
|---|---|
| First sign-in | Password, TOTP enrolment from the key on screen, recovery codes shown once, sign out, then sign in with a code |
| Sign-up to first alert | On a 360 px phone, Create account to a followed strategy with push or Telegram on, within 15 taps and 10 minutes, and 10 taps and 5 minutes from the first sign-in. The browser is asked about notifications only by the tap that needs it |
| Password reset, export, deletion | Reset by email with a code, sign in with a recovery code, download your data, ask to delete the account and keep it |
| Trader home | The home shows the trader's own portfolio value, a fresh signal and the strategies panel |
| Notifications | A new item appears in the feed with the unread mark, Mark all read clears it on screen and on the server |
| Universe from CSV | Create a list universe from a CSV file, refresh it and see its three members |
| Lab run | Run momentum with the quick preset and see the verdict |
| Promote | The go-live gate refuses a trader's plain approval, then the trader overrides with a reason and the strategy turns active |
| Paper tick | A real tick on the simulated broker places one order that stays working, and the session strip stays calm. The next session's tick fills it at the open, listed on the Fills tab |
| Kill switch | Engaging it turns the strip red and the next tick places no orders. Resume over real money needs RESUME TRADING and a fresh code; paper needs a reason only |
| Backup | Back up now finishes and shows in the backup list |
| Tenant isolation | The trader gets 404 for the admin's book and sees only their own value and orders |
| Data pages | An admin starts an update, reads the backfill and the universes with 44px controls, and finds a price the checks set aside. A trader reads which buy our data held back, why, and for which portfolio |
| Broker route on a phone | `test_journeys_broker_route_phone.py`, at 360 px in English and Greek: a refused key says why, a good key connects, its account gets a portfolio, the first order is approved, an order the broker refused shows the plain reason, and Stop trading stops it and Resume starts it again. The broker is the test trading provider |
| Phone rules | `test_phone_rules.py` opens every page with touch at 320, 360 and 430 px wide, and the money and research pages again with something on them: a waiting ticket, an order with errors, a halt, screen results, calendar tables, a payoff. Neither a page nor a dialog scrolls sideways, every control is at least 44 x 44 px, text in fields is 16 px, no text is under 12 px, and nothing shows only on hover. The measurements are in `tests/e2e/phone_rules.py`, proven on planted faults |
| Empty install | On its own stack with nothing loaded, the Data page and the setup guide say so and name the one step: an admin adds a key and loads prices, anyone else asks an admin |
| No broker | On its own stack with no broker, no connection and a Telegram bot whose sends land in a file: a Studio draft is tested, put on trial, approved with the override and followed in Alerts only, Telegram is linked and kept for signals only, and after a trading run the signal is in the feed and in Telegram while no order or fill exists ([without-a-broker.md](without-a-broker.md)) |
| Books pages | Every Journal, Insights and Import page with trades in the book: axe, phone cards with the money first, hidden money across a reload, a calendar day's trades in a sheet, the review form on a phone, a viewer with no write control and a 403 on each forced write, and the next step named with no portfolio or no fill |

Each journey also checks:

- no console errors,
- no failed request other than the refusals it expects,
- no sideways scroll on the phone,
- no axe-core violation on every page it visits, WCAG 2.2 target size included.

`test_accessibility.py` runs the accessibility gates on every page of the console, signed out and as the admin, the trader and a viewer, on both viewports. The gates live in `tests/e2e/a11y.py`:

| Gate | Fails when |
|---|---|
| `AXE_OPTIONS` | axe finds a WCAG 2.2 A or AA violation |
| `small_targets` | a control's press area is under 44 x 44 px on the phone or 24 x 24 px on desktop. Links inside a sentence are exempt |
| `sideways_scroll` | the page scrolls sideways, also at 320 px and at 200 % zoom |
| `silent_charts` | a drawing has no figures in its name or its summary |
| `colour_only` | a gain or loss has its colour but no sign and no word |
| `keyboard_walk` | Tab misses a control, gets stuck, goes back, or lands on something hidden or without a focus ring |

`test_accessibility_keyboard.py` runs the keyboard walk on the same pages. `test_accessibility_gates.py` plants one defect per gate on a small page, so a gate that stops looking fails. A new page goes into the `ADMIN_PAGES`, `TRADER_PAGES`, `VIEWER_PAGES` or `SIGNED_OUT_PAGES` list.

## When a test fails

Traces, the axe report and the server log land in `test-results/`. Under xdist the report and log names carry the worker, for example `axe-report-gw0.json` and `server-gw0.log`. Open a trace with:

```bash
uv run playwright show-trace test-results/<test>/trace-0.zip
```

A test also keeps its trace when only the final check failed, the one for console errors and refused requests.

## Keeping the journeys steady

A journey that fails by chance blocks every pull request. Before you run it again, read the trace and find out why.

- A CI runner shares its CPU and disk between three stacks. A time in milliseconds is a measurement there, not a limit. Compare it with something measured on the same runner, record it, and warn when it misses the product's goal. `test_chat_perf.py` and `test_auth_timings.py` show how.
- The console draws a change a frame after the press. Wait for what is drawn (`expect(...)`) before you read a value, press again or type over a field the page fills in.
- The second factor goes stale after 15 seconds on this stack. After any admin action wait with `answer_step_up_if_asked`, which gives a fresh code when the console asks.
- A control that does nothing, a page that jumps or a read that comes back 401 is usually the app's fault. Fix it there and add a spec.
- A test that drains the app uses the `no_trading_due` fixture, because a drain is refused shortly before a trading run by the real clock.

## Known app issues

None today. The suite fails on any console error, any refused request a journey does not expect and any axe violation.

When a new issue cannot be fixed at once, list it here with an id, add it to `KNOWN_NOISE` or `KNOWN_AXE` in `tests/e2e/conftest.py`, and mark its test `xfail(strict=True)`. Remove all three once the fix lands.

Fixed in integration step 6:

| Id | Issue | Fix |
|---|---|---|
| BUG-1 | The shell called `/api/halts`, `/api/schedule` and `/api/strategies` before sign-in | `/api/auth/me` says `reads_open` in its 401, and app-wide pollers wait for a session. A browser with no sign-in cookie and no API token does not ask it at all: `/api/auth/signup` says `reads_open` |
| BUG-2 | My strategies said Coming soon | It reads `GET /api/subscriptions` through the generated client |
| BUG-3 | A trader with no portfolio got 404 on home | Home shows No portfolio yet and asks for no holdings |
| BUG-4 | Traders could press Promote | Go live is turned off for traders, with the reason |
| A11Y-1 | The toast region had the same name as the Notifications panel | The toast region is named Messages |
| A11Y-2 | A table's scroll region repeated its panel heading | It is named after the caption plus "scrollable table" |

## The CLI golden run

`tests/integration/test_cli_golden_run.py` runs the daily loop through the CLI on a fresh folder: `db init`, ingest from the canned source, a lab run that registers the strategy, `registry promote --override`, a tick and the report. It compares the key numbers with `tests/fixtures/golden/cli_golden_run.json` within a small tolerance. It is part of the default suite.

After a change that should move those numbers, refresh the file and check it in:

```bash
STONKS_UPDATE_GOLDEN=1 uv run pytest tests/integration/test_cli_golden_run.py
```

## The paper soak

`tests/soak` runs the whole daily loop for many trading days in fast forward, in one process, on the simulated broker.

```mermaid
flowchart LR
  C[Fake clock] --> S[Real scheduler]
  S --> M[Ingest metadata]
  S --> P[Ingest prices]
  S --> T[Tick]
  S --> H[Health]
  S --> B[Backup]
  T --> I{Invariants}
```

`tests/soak/harness.py` builds a throwaway install: both stores, the canned market from `tests/e2e/fake_market.py`, buy and hold strategies and a churn strategy that trades every day. The real scheduler runs the real jobs through the `local` backend. The clock jumps from one fire to the next, so a quarter takes about two minutes.

The run adds trouble on purpose:

- **Crashes.** On chosen days the tick dies mid-portfolio, after the order reaches the broker and before the ledger commits. A new scheduler starts, recovers the interrupted rows, and the day's tick is run again by hand.
- **Kill switch.** Engaged before one day's tick and resumed after it.
- **DST.** The window crosses a clock change, so ticks must keep firing once per session at 16:45 New York time.
- **Holidays.** No tick fires on an exchange holiday.

After every tick it checks:

- cash plus positions at the day's closes equals the snapshot's equity, and cash is not negative,
- positions equal the net of all fills,
- no fill is booked twice, no order fills more than its size, no order repeats, no order stays open from an earlier day,
- snapshots never go back in time,
- no order goes out under the kill switch,
- no tick or scheduled run is stuck in `running`,
- the day's bar landed and the day has one risk snapshot.

At the end: one successful tick per session, one New York time for every tick, and a non-empty backup folder.

```bash
uv run pytest tests/soak                 # the smoke run: 4 sessions across the March 2026 DST switch
uv run pytest -m soak tests/soak -s      # the long run: February to April 2026, 62 sessions
```

The long run prints one line, for example `62 sessions, 62 ticks, 61 orders, 61 fills, 3 restarts, 89 backups, 177 health runs, ...`. The smoke run also breaks the ledger on purpose and checks that each invariant reports it.

`.github/workflows/soak.yml` runs the long soak every Monday and by hand, and uploads its log.

## Flaky tests

A test that fails and then passes on the same code is flaky. Within a day of its first flaky run, open an issue and add the test to `tests/quarantine.toml`:

```toml
[[test]]
id = "tests/unit/test_example.py::test_something"
issue = "https://github.com/OWNER/REPO/issues/123"
first_flaky = 2026-12-14
quarantined = 2026-12-15
reason = "Times out on a busy runner"
```

A quarantined test still runs, as a non-strict `xfail`, so it cannot fail a run but its issue keeps getting data. Remove the entry when the fix lands. CI's lint job runs `python3 -m tools.quarantine check`: every entry needs an existing test file, an issue link or number, a reason, and a quarantine date at most one day after the first flaky run. A release tag runs `python3 -m tools.quarantine check --release`, which fails while any test is still listed.

## Time budget

The default suite must run in under 15 minutes on the CI shards (REQ-QUAL-PERF-10). Each shard of a full run times its pytest step with `tools/suite_time_budget.py`, and the job summary shows each shard's time. The suite does not fit yet: on 2026-12-22 the 4 shards took 13 to 28 minutes, depending on how busy the shared runners were. So CI runs the check with `--warn-only` and shows a warning instead of failing, because a failing check would block every merge. To close the gap, add shards (`CI_SHARDS` in `ci.yml`, within the CI job budget) or make the slowest modules faster, then drop `--warn-only`.

## Mutation testing

`.github/workflows/mutation.yml` runs `tools/mutation.py` every Sunday on the money paths: P&L, sizing (lots), order building, fills, risk rules, halts, the ledger sync and drift. Four targets run side by side in one job, and each gets an equal share of `--max-minutes`, so the run always ends and reports before the 6 hour job limit. A target that runs out of time has tested a random sample, a different one each week, and the summary says how many mutants were not run. The run fails when more than 10 percent of the tested mutants survive, or when a target's tests fail before any mutation. A mutant that survives in P&L, sizing, halts or order building also opens an issue titled "Surviving mutants in the money paths", or comments on the open one (`tools/mutation_issue.py`, REQ-QUAL-TEST-6). A run by hand on a branch writes its summary only and opens no issue. Close the issue once a test kills each mutant it lists, or once it says why a mutant changes nothing.

## In CI

`.github/workflows/e2e.yml` builds the console once in the job `console` and uploads `web/dist`. The build is cached by a hash of `web/` and the Node version, so a pull request that leaves `web/` alone skips `npm ci` and the build. A pull request can read only caches saved on main, and E2E runs on main are often replaced while they wait, so `.github/workflows/console-cache.yml` builds `web/` and saves that cache on every push to main that changes `web/`. It then runs the journeys in 3 parallel shards of about 5 minutes each. Each shard downloads the built console, caches the Playwright browsers and runs its share of the files headless in Chromium with 3 xdist workers (`-n 3 --dist loadgroup`), each worker on its own stack. Each shard uploads its junit report as `junit-e2e-N`. When a shard fails it also uploads its `test-results/` as `e2e-results-shard-N`.

`tools/ci_shards.py` makes the split, the same one the unit shards use. It works by file and is deterministic: it balances the files by their measured time in `tools/test_durations.json`, longest first. A new `tests/e2e/test_*.py` file joins a shard on its own, with no list to edit. So keep each journey file self-contained: never rely on state another file left on the stack. See a shard's files with:

```bash
uv run python -m tools.ci_shards 2 3 tests/e2e
```

A pull request runs only the journeys its changes can reach, picked by `tools/affected_e2e.py` on as few shards as they need. A docs-only pull request skips the console and the shards. A push to main, the nightly run and a run by hand always run every journey. CONTRIBUTING.md "Which journeys a pull request runs" has the rules.

The job `e2e` waits for every shard and fails if any shard failed. It passes when no journey was selected. It is the check to require, so its name stays `e2e` when the shard count changes. To change the count of a full run, edit `E2E_SHARDS` in `e2e.yml`.

The CI workflow does the same for a docs-only pull request: lint, the test shards, the audits, the image and the deploy lint are skipped, and the required `test` and `ui` jobs still report success. On a code pull request the image builds only when its inputs change (`Dockerfile`, `.dockerignore`, `deploy/`, `pyproject.toml`, `uv.lock`, `web/package-lock.json`, `ci.yml`), and the deploy lint only when `deploy/`, `infra/` or `ci.yml` change. A newer push to a pull request cancels its older CI and E2E runs; runs on main always finish. CodeQL and the Python 3.12 suite (`.github/workflows/python-3-12.yml`) run on each push to main, nightly and by hand, not on pull requests.

On a code pull request the Python shards run only the test modules the change can reach, picked by `tools/affected_tests.py` from the import graph, on as few shards as they need and without coverage. Shared inputs (conftest files, `pyproject.toml`, `uv.lock`, the workflows, `config/default.toml`, migrations, shared fixtures) run the whole suite with the coverage gates, as main does on every push and every night. CONTRIBUTING.md "Which tests a pull request runs" has the rules. See what a branch would run with `uv run python -m tools.affected_tests --base origin/main`.
