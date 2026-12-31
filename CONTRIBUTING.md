# Contributing

Stonks is source-available under an all-rights-reserved [license](LICENSE). Issues and pull requests are welcome; by opening one you agree that the owner may use your change.

## Set up

```bash
uv sync                           # Python 3.12+
cd web && npm ci                  # Node 22+
```

## Before you open a pull request

- **Tests first.** Write a failing test, then the code. `uv run pytest -n auto` and `cd web && npm test` must pass.
- **Lint and format.** `uv run ruff check . && uv run ruff format .`, `cd web && npm run lint && npm run format`. To run ruff on every commit, `uvx pre-commit install` once (`.pre-commit-config.yaml`).
- **Generated files.** After changing API routes or MCP tools, regenerate them (see [CLAUDE.md](CLAUDE.md), Commands) and commit the result.
- **Broker adapters.** After changing one, run `uv run python -m tools.broker_conformance` and commit the record it writes. Without a new record that broker only reads ([docs/broker-routes.md](docs/broker-routes.md#keeping-it-current)).
- **Requirements.** A change in behaviour updates its rows in [docs/requirements](docs/requirements/README.md) in the same pull request. `uv run python -m tools.requirements_check` checks the rows and prints the totals per area. The totals are not stored in git, so there is no table to refresh.
- **No secrets.** Keys and tokens live in `.env`, never in code, config or tests. Push protection blocks known secret formats.
- **A stall or crash fix ships with its test.** The test breaks the same part again (a held lock, a full disk, a vendor or model that does not answer) and proves the app still serves. Reuse the faults in `tests/faults/harness.py` ([docs/testing.md](docs/testing.md#breaking-one-part-on-purpose)). A route over a slow source goes through `bounded` in `src/stonks/api/slow_reads.py`, and `tests/faults/test_slow_sources.py` stalls every one of them.
- **No slow work inside a transaction.** Make network calls and write files before `with state.transaction():` or after it. `uv run python -m tools.transaction_check` finds the ones that do not, and CI runs it as `tests/unit/test_transaction_check.py`. A call that must stay says why on its own line: `# transaction-io: <reason>`.
- **Principles.** Changes respect [docs/principles.md](docs/principles.md).
- **Guide commands.** `uv run python -m tools.cli_snippets` checks every `stonks` command in the guides against the real CLI. CI runs it when a guide or the code changes, so a renamed option fails the build until the guide follows.
- **Words.** `uv run python -m tools.text_gate` checks three things: no em dash in the docs, nothing says Stonks is closed to strangers (anyone who reaches it can sign up), and every P-number cited exists in [docs/principles.md](docs/principles.md).
- **Trader words.** The words people read come from [docs/design/vocabulary.md](docs/design/vocabulary.md), and "live" means real money only. `npm run lint` in `web/` checks the console, and `uv run python -m tools.copy_check` checks CLI help, alerts, Telegram, the assistant, MCP tools and the guides for traders. Both read one word list, `web/scripts/copy-words.json`. Add `--warn` to see the list without failing.
- **Migrations that cannot be undone.** See [Migrations](#migrations).
- **Licences.** Stonks is all rights reserved. A new dependency may not be under GPL, AGPL, SSPL or the Commons Clause, and code from another project comes in only under a permissive licence, with a folder in `third_party/` (see [third_party/README.md](third_party/README.md)). Never copy GPL, LGPL or Commons Clause code, not even translated. `uv run python -m tools.licence_check` checks the packages that ship, our source and `third_party/`, and CI runs it in the lint job.
- **Writing.** Docs are plain, short English, one topic per page, with no em dashes. `uv run python -m tools.docs_check` finds an em dash, or a page with no top heading or more than one, in every Markdown page and on the docs site. The unit tests run it on code changes and on every push to main. A pull request that only touches docs skips the unit tests, so run it yourself before you push.

CI runs tests, lint, `pip-audit`, `npm audit`, CodeQL, an image build, and checks of the deploy files. Accepted audit findings go in `.github/audit/allowlist.json` with a reason and an end date ([docs/security.md](docs/security.md#security-checks-in-ci)).

Every action in `.github/workflows/` is pinned to a full commit SHA with its tag in a comment, GitHub's own actions included, and every workflow starts from a read-only token. A job that writes names each scope it needs. `tests/unit/test_workflows.py` enforces both, and Dependabot moves the pins. OpenSSF Scorecard (`.github/workflows/scorecard.yml`) scores the repository weekly and on each push to main. The target is 7 or more.

## How to push

GitHub runs about 20 jobs at once for this repo, and every pull request shares them. To keep the queue short:

- **Open the pull request after the local checks pass**, not to find out whether they pass. Run the tests you touched, ruff and the console checks first.
- **Push a few times, not many.** Each push to a pull request starts CI and E2E again (the older run is cancelled, but its jobs already took runners). Batch fixes into one push.
- **Merge main into your branch only when GitHub reports a conflict.** Branches do not have to be up to date with main to merge, so a merge just to catch up only restarts CI.

What a pull request runs:

- The required `test`, `ui` and `e2e` checks always report, also on a docs-only change (they pass at once there).
- The image build runs on a pull request only when `Dockerfile`, `.dockerignore`, `deploy/`, `pyproject.toml`, `uv.lock`, `web/package-lock.json` or `ci.yml` change; the deploy lint only when `deploy/`, `infra/` or `ci.yml` change. Main runs both on every push.
- Python 3.12 (`.github/workflows/python-3-12.yml`) runs on push to main, nightly and by hand, not on pull requests.
- CodeQL runs on a pull request that changes code, as one job. The full scan, which fills the Security tab, runs on push to main and nightly (`codeql.yml`).
- The Python tests run only for the modules the change can reach (see [Which tests a pull request runs](#which-tests-a-pull-request-runs)). Main runs the whole suite on every push and every night.
- The browser journeys run only for the areas the change can reach (see [Which journeys a pull request runs](#which-journeys-a-pull-request-runs)). Main runs every journey on every push and every night.

## Test shards

The Python tests run in four parallel shards of about 9 minutes each. `tools/ci_shards.py` splits the test modules by file, the same way every run, and each module lands in exactly one shard. It balances the shards by the seconds each file took in CI, from `tools/test_durations.json`, slowest file first. A file missing from that list (a new test) is estimated from its size. To run one shard yourself:

```bash
uv run pytest -n 2 $(uv run python -m tools.ci_shards 1 4)
```

Keep test set-up cheap. A new state DB copies a migrated template instead of running every migration (`tests/fixtures/db_templates.py`, installed by `tests/conftest.py`), the `lake` fixture copies a migrated lake, and the API tests' `seeded` workspace is built once per test process and copied. A test module whose name contains `migration` runs the real migrations.

Every shard uploads a junit report (`junit-python-N`, and `junit-e2e-N` from the E2E workflow). The refresh adds a measured cost per Python test (`PER_TEST_SECONDS` in `tools/ci_durations.py`) to each file, since a shard pays for many quick tests more than their summed time. When the shards drift apart in run time, refresh the durations from the latest green runs on main and commit the result:

```bash
uv run python -m tools.ci_durations refresh             # needs gh signed in
uv run python -m tools.ci_durations refresh --run ID    # or name the runs
```

The required `test` check waits for lint and every shard. It fails if any of them fails. After a run of the whole suite it combines the shards' coverage and runs the coverage gates (overall `fail_under` and `tools/coverage_gate.py`). A pull request that only changes docs (`docs/` or Markdown files, but not the generated `docs/api` and `docs/site`, and not Markdown under `src/` or `tests/`) skips lint and the shards, and `test` passes at once. A push to main, the nightly run and a run by hand always run everything.

The Python 3.12 workflow runs the whole suite in the same shards, without coverage. A new test file needs no CI change. To change the shard count, edit `CI_SHARDS` in `.github/workflows/ci.yml` (the `changes` job builds the matrix from it), and `CI_SHARDS` and the `shard` list in `.github/workflows/python-3-12.yml`; `tests/unit/test_ci_shards.py` checks they agree and that the shards stay balanced.

## Which tests a pull request runs

A pull request runs only the Python test modules its changes can reach. `tools/affected_tests.py` picks them in the `changes` job:

1. It reads every Python file under `src/stonks`, `tests` and `tools` (with `ast`, cached by content in `.pytest_cache`) and builds the import graph: top-level imports, imports inside functions, the parent packages an import runs, `"module:attr"` strings and other module names loaded by name, the plugin modules a registry finds with `pkgutil.iter_modules`, and the `conftest.py` files above each test. Imports under `if TYPE_CHECKING:` never run, so they do not count.
2. A changed Python file selects every test module that imports it, directly or through other modules. A renamed or deleted module selects the files that still import the old name.
3. A changed file that is not Python selects the modules that name it (its path, its file name, or a folder above it such as `web/src/app`) and the modules of the package it sits in.

The whole suite runs instead when a change touches a conftest file, `pyproject.toml`, `uv.lock`, `tools/ci_*` or `tools/affected_tests.py`, a workflow, `config/default.toml`, a migration, the shared fixtures in `tests/fixtures` or `tests/fakes`, or a helper directly in `tests/`. It also runs when the selection would cost more than half the suite's measured time, and whenever the selector cannot decide. Changes only to docs, or only to the browser journeys in `tests/e2e` (the E2E workflow runs those), run no Python tests.

The selection runs on as few shards as keep each one no slower than in a full run, so a small change takes one shard. It runs without coverage, and the coverage gates are skipped: they need the whole suite, which runs again on main after the merge and every night. A change that lowers coverage below a floor therefore shows on main, not on the pull request. Lint, the type check and the console checks always run on code changes.

To see what your branch would run:

```bash
uv run python -m tools.affected_tests --base origin/main
```

The selection is as good as the import graph. A test that reaches code another way (a file read by a path the graph does not see, a subprocess) can be missed; main and the nightly run still run it. If that happens, make the dependency visible (import the module, or name the file path in the test) or add the path to `RUN_ALL` in `tools/affected_tests.py`.

## Which journeys a pull request runs

A pull request runs only the browser journeys in `tests/e2e` that its changes can reach. `tools/affected_e2e.py` picks them in the `changes` job of `.github/workflows/e2e.yml`. The rules, in order:

- Docs, requirements, unit and integration tests, console unit specs (`*.spec.ts`), deploy files and other tools run no journey. The required `e2e` check passes at once.
- Shared code runs every journey. That is the console's `core`, `shared` and `shell` folders, its app wiring, generated client and build files, the API app wiring, `app`, `auth`, `core`, `store` and the settings on the server, the e2e conftest and stack, the workflows, the CI tools and the locked dependencies.
- A file in a known area runs that area's journeys. `AREAS` in the tool names each area by its console pages, console API services, API routers and server packages. A console change also runs a small smoke set: the shell, sign-in, the kill switch and the money keys.
- A changed journey or e2e helper runs itself and the journeys that import it.
- Anything no rule covers runs every journey. When the tool is unsure, it runs them all.

The selection takes as few shards as keep each one no slower than in a full run, so a small change takes one shard. The Lighthouse job runs only with every journey.

A new console page, API router or server package runs every journey until it joins an area. A new journey runs on main, every night and whenever it changes, and joins an area's `tests` to run on pull requests too.

To see what your branch would run:

```bash
uv run python -m tools.affected_e2e --base origin/main
```

## Tell people what changed

Stonks has a What's new page for the people who use it. They are not programmers. When your pull request changes something they can see or do, add one note: one new file in `src/stonks/whats_new/notes/`, named `<date>-<short-slug>.toml`, for example `2026-12-08-see-the-cost-first.toml`. Use the day you expect to merge. Nobody else edits your file, so notes never conflict.

```toml
kind = "better"       # new, better or fixed
link = "/orders"      # optional: a page from the menu, as in web/src/app/shell/nav-items.ts
# audience = "admins" # only when the change matters to admins alone

[title]
en = "See the cost before you confirm"
el = "Δείτε το κόστος πριν επιβεβαιώσετε"

[body]
en = "Each order now shows about how much it will cost you before you confirm it."
el = "Κάθε εντολή δείχνει πλέον περίπου πόσο θα σας κοστίσει, πριν την επιβεβαιώσετε."
```

How to write it:

- Talk to the person as "you". Say what they can do now or what got better for them, never how it was built.
- A short title and one to three short sentences, in everyday words. Explain a trading term the first time, or leave it out.
- Be honest. Check the claim in the code. If something is off until an admin turns it on, say so. Never promise profit. Never describe a security weakness in a way that helps someone misuse it.
- Write the Greek as a Greek speaker would say it, not word for word. Use the words in [docs/design/vocabulary.md](docs/design/vocabulary.md).

Bad: "Added idempotent retry handling to the order submission endpoint."

Good: "If your connection drops while you place an order, Stonks won't send it twice."

Leave out work nobody sees: tests, CI, refactors, speed nobody feels. Several pull requests that make one change need one note.

`uv run python -m tools.whats_new` checks every note: both languages, the lengths, the links and a list of words that are too technical. The unit tests run the same check. CI also warns, and never fails, when console files changed and no note did.

## Migrations

A new migration takes the next number in its folder (`src/stonks/store/migrations_duckdb/` or `migrations_sqlite/`). `tests/integration/test_upgrade_from_releases.py` upgrades a small copy of each past release's data (`tests/fixtures/releases/`) and checks that nothing is lost.

A migration that drops or rewrites stored data says in a comment at the top whether the version before can still read the result:

```sql
-- one-way: an API token without an end date gets one.
-- two-way: the dropped index is rebuilt by the old version.
```

One-way means that going back needs the backup taken before the upgrade. Each one-way migration is also named, with its number, under `### One-way upgrade` in CHANGELOG.md. The release notes are that section, so people read it before they upgrade. `uv run python -m tools.one_way_check` checks both. It only warns about a migration with no comment on a pull request, and stops a release.

## Commit messages

One line in the imperative, starting with a verb: `Add ...`, `Fix ...`, `Remove ...`, `Document ...`. The changelog sorts commits into sections by that first word (`cliff.toml`).

## Releases (owner)

Before the tag, work through this checklist:

- [ ] CI, E2E and Docs are green on the commit you tag.
- [ ] The version is the same in `pyproject.toml` and `src/stonks/__init__.py`, and `CHANGELOG.md` has its section.
- [ ] The wiki guides and glossary match the release. Clone the wiki next to the repo, run the check, fix what it lists on the wiki, then read the guides for the areas that changed. The check finds old commands, routes and links and missing glossary words. It cannot tell whether a sentence is still true.

  ```bash
  git clone https://github.com/sleousis/Stonks.wiki.git ../Stonks.wiki
  uv run python -m tools.docs_check --wiki ../Stonks.wiki
  ```

- [ ] The MCP server offers the newest protocol revision: `uv run python -m tools.mcp_revision_check`. When a newer one is out, upgrade the `mcp` package and set `PROTOCOL_REVISION` in `src/stonks/mcp/protocol.py`, or note why it waits. The release workflow runs the same check and only warns.
- [ ] Dependabot alerts and security updates are on: `uv run python -m tools.dependabot_check --strict`, signed in to `gh` as an admin of the repository. The nightly CI run checks the alerts too.
- [ ] On the home PC, run the release benchmark and read its warnings. It warns about each budget figure more than 20 % worse than the stored baseline and never blocks the tag ([docs/capacity.md](docs/capacity.md#release-benchmark)). After a release that is meant to be slower, store a new baseline with `--update` and commit `tools/release_bench_baseline.json`.

  ```bash
  uv run python -m tools.release_bench --report release-bench.md
  ```

- [ ] The roadmap, handbook and deck match the app: `uv run python -m tools.pages_outside` lists each one that is behind and what it does not show yet. After refreshing one, record it with `--refreshed <page>` and commit `docs/pages-outside.toml`.
- [ ] The [accessibility statement](docs/site/accessibility.html) still lists the right gaps, with a new review date.
- [ ] The API is still quick on the home PC with the full lake: Today reads in p95 under 300 ms, health under 50 ms, a job start under 500 ms. The check only warns, it never blocks the release (owner decision API13). It starts one dry-run tick of one ticker; `--no-job` leaves it out.

  ```bash
  uv run python -m tools.api_load --release-check --url http://127.0.0.1:8001 --token "$STONKS_API_TOKEN"
  ```


Versions follow [Semantic Versioning](https://semver.org): breaking change = major, feature = minor, fix = patch.

```bash
# 1. bump version in pyproject.toml and src/stonks/__init__.py
# 2. list the commits since the last tag, then write the "## [1.2.3]"
#    section of CHANGELOG.md by hand, grouped by area, and add a What's new
#    note for that day with version = "1.2.3"
git cliff --unreleased
# 3. read docs/security-asvs.md against the code and set its "Last review" line
#    to "for release 1.2.3 on YYYY-MM-DD"
# 4. keep a small copy of this release's data under tests/fixtures/releases/,
#    so later versions are tested against it
uv run python -m tools.release_snapshot --version 1.2.3
# 5. check what the release workflow will check
uv run python -m tools.one_way_check --release 1.2.3
uv run python -m tools.asvs_check --release 1.2.3
uv run python -m tools.vendor_loss_check --release   # docs/vendor-loss.md was read again this year
git add tests/fixtures/releases && git commit -am "Release v1.2.3"
git tag v1.2.3 && git push origin main v1.2.3
```

The tag builds the image, publishes a GitHub release with that CHANGELOG section (or the `git cliff` list when there is none) and deploys it ([docs/deploy.md](docs/deploy.md)).

## Security

Report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md).
