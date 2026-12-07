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
- **No secrets.** Keys and tokens live in `.env`, never in code, config or tests. Push protection blocks known secret formats.
- **Principles.** Changes respect [docs/principles.md](docs/principles.md).

CI runs tests, lint, `pip-audit`, `npm audit`, CodeQL, an image build, and checks of the deploy files. Accepted audit findings go in `.github/audit/` with a reason and a review date.

## How to push

GitHub runs about 20 jobs at once for this repo, and every pull request shares them. To keep the queue short:

- **Open the pull request after the local checks pass**, not to find out whether they pass. Run the tests you touched, ruff and the console checks first.
- **Push a few times, not many.** Each push to a pull request starts CI and E2E again (the older run is cancelled, but its jobs already took runners). Batch fixes into one push.
- **Merge main into your branch only when GitHub reports a conflict.** Branches do not have to be up to date with main to merge, so a merge just to catch up only restarts CI.

What a pull request runs:

- The required `test`, `ui` and `e2e` checks always report, also on a docs-only change (they pass at once there).
- The image build runs on a pull request only when `Dockerfile`, `.dockerignore`, `deploy/`, `pyproject.toml`, `uv.lock`, `web/package-lock.json` or `ci.yml` change; the deploy lint only when `deploy/`, `infra/` or `ci.yml` change. Main runs both on every push.
- Python 3.12 (`.github/workflows/python-3-12.yml`) and CodeQL run on push to main, nightly and by hand, not on pull requests.

## Test shards

The Python tests run in four parallel shards of about 9 minutes each. `tools/ci_shards.py` splits the test modules by file, the same way every run, and each module lands in exactly one shard. It balances the shards by the seconds each file took in CI, from `tools/test_durations.json`, slowest file first. A file missing from that list (a new test) is estimated from its size. To run one shard yourself:

```bash
uv run pytest -n 2 $(uv run python -m tools.ci_shards 1 4)
```

Every shard uploads a junit report (`junit-python-N`, and `junit-e2e-N` from the E2E workflow). The refresh adds a measured cost per Python test (`PER_TEST_SECONDS` in `tools/ci_durations.py`) to each file, since a shard pays for many quick tests more than their summed time. When the shards drift apart in run time, refresh the durations from the latest green runs on main and commit the result:

```bash
uv run python -m tools.ci_durations refresh             # needs gh signed in
uv run python -m tools.ci_durations refresh --run ID    # or name the runs
```

The required `test` check waits for lint and every shard. It fails if any of them fails, then combines the shards' coverage and runs the coverage gates (overall `fail_under` and `tools/coverage_gate.py`). A pull request that only changes docs (`docs/` or Markdown files, but not the generated `docs/api` and `docs/site`, and not Markdown under `src/` or `tests/`) skips lint and the shards, and `test` passes at once. A push to main always runs everything.

The Python 3.12 workflow runs the whole suite in the same shards, without coverage. A new test file needs no CI change. To change the shard count, edit `CI_SHARDS` and the `shard` lists in `.github/workflows/ci.yml` and `.github/workflows/python-3-12.yml` together; `tests/unit/test_ci_shards.py` checks they agree and that the shards stay balanced.

## Commit messages

One line in the imperative, starting with a verb: `Add ...`, `Fix ...`, `Remove ...`, `Document ...`. The changelog sorts commits into sections by that first word (`cliff.toml`).

## Releases (owner)

Versions follow [Semantic Versioning](https://semver.org): breaking change = major, feature = minor, fix = patch.

```bash
# 1. bump version in pyproject.toml and src/stonks/__init__.py
# 2. list the commits since the last tag, then write the "## [1.2.3]"
#    section of CHANGELOG.md by hand, grouped by area
git cliff --unreleased
git commit -am "Release v1.2.3"
git tag v1.2.3 && git push origin main v1.2.3
```

The tag builds the image, publishes a GitHub release with that CHANGELOG section (or the `git cliff` list when there is none) and deploys it ([docs/deploy.md](docs/deploy.md)).

## Security

Report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md).
