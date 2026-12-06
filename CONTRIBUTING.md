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

The Python tests run in six parallel shards. `tools/ci_shards.py` splits the test modules by file, the same way every run, and each module lands in exactly one shard. It balances the shards by the seconds each file took in CI, from `tools/test_durations.json`, slowest file first. A file missing from that list (a new test) is estimated from its size. To run one shard yourself:

```bash
uv run pytest -n 2 $(uv run python -m tools.ci_shards 1 6)
```

Every shard uploads a junit report (`junit-python-N`, and `junit-e2e-N` from the E2E workflow). When the shards drift apart in run time, refresh the durations from the latest green runs on main and commit the result:

```bash
uv run python -m tools.ci_durations refresh             # needs gh signed in
uv run python -m tools.ci_durations refresh --run ID    # or name the runs
```

The required `test` check waits for lint and every shard. It fails if any of them fails, then combines the shards' coverage and runs the coverage gates (overall `fail_under` and `tools/coverage_gate.py`). A pull request that only changes docs (`docs/` or Markdown files, but not the generated `docs/api` and `docs/site`, and not Markdown under `src/` or `tests/`) skips lint and the shards, and `test` passes at once. A push to main always runs everything.

`test-python-3-12` runs the whole suite on Python 3.12 on push to main only. On a pull request it only checks that the package imports and the unit tests collect on 3.12. A new test file needs no CI change. To change the shard count, edit `CI_SHARDS` and the `shard` lists in `.github/workflows/ci.yml` together.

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
