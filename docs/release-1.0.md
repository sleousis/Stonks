# Release 1.0

The checklist for Stonks 1.0.0 (roadmap 18.8): what was checked before the tag, the result, and the owner's steps. The changes are in [CHANGELOG.md](../CHANGELOG.md), with an "Upgrading" section.

```mermaid
flowchart LR
  P[Prepared: version, changelog, docs, dry run] --> T[Owner: push tag v1.0.0]
  T --> R[Release workflow: image, GitHub release]
  R --> D[Deploy workflow: skipped, no server]
  R --> L[Owner's PC: stonks serve on the full lake]
  L --> S[Stage 1: IBKR paper, 20 trading days]
```

## Released (2026-12-05)

| Item | Result |
|------|--------|
| Tag | `v1.0.0` on `caf9aaa9` (pull request #90) |
| Release workflow | [run 47568858676](https://github.com/sleousis/Stonks/actions/runs/47568858676): success. Image `ghcr.io/sleousis/stonks:v1.0.0` |
| GitHub release | [v1.0.0](https://github.com/sleousis/Stonks/releases/tag/v1.0.0) with the `1.0.0` changelog section |
| Deploy workflow | Failed: the repository has no `DEPLOY_*` secrets, because Stonks runs on the owner's PC. It now skips with a notice when `DEPLOY_HOST` is not set, so later releases stay green. |
| Where it runs | The owner's Windows PC: the hidden task `Stonks app` runs `stonks serve` on `127.0.0.1:8001` on the full EODHD lake, with the backfill inside the app ([deploy.md](deploy.md#local-pc-without-docker)) |

## Re-checked for the tag (2026-12-05)

The tag waited until 2026-12-05. Everything merged since (pull requests #27 to #89) is folded into the `1.0.0` changelog section, now dated 2026-12-05, and its "Upgrading" steps cover SQLite migrations 027 to 063, DuckDB migrations 019 to 026 and the move to DuckDB 2.0.

| Item | Result |
|------|--------|
| Main head | `a4899e6a` (pull request #89) |
| CI | [run 47564398566](https://github.com/sleousis/Stonks/actions/runs/47564398566): success (lint, ui, audit-python, audit-npm, deploy-lint, image, test on all shards) |
| E2E | [run 47564398483](https://github.com/sleousis/Stonks/actions/runs/47564398483): success (all four shards) |
| CodeQL | [run 47564398478](https://github.com/sleousis/Stonks/actions/runs/47564398478): success |
| Docs | [run 47564398511](https://github.com/sleousis/Stonks/actions/runs/47564398511): success |
| Version | `1.0.0` in `pyproject.toml`, `src/stonks/__init__.py`, `uv.lock`, `web/package.json` and `web/openapi.json` |
| Changelog | The release workflow's extraction step, run by hand on `CHANGELOG.md`, gives 147 lines for `1.0.0` |

The Docker checks that could not run on the preparing machine in September (`docker compose config` for every profile, and the image build with its smoke test) now run in CI as `deploy-lint` and `image`, and passed on the run above.

## Prepared (2026-09-28)

The first pass. Its counts (strategies, survival tests, migrations) are from that day. The current ones are in `CLAUDE.md` and `docs/architecture.md`.

| Item | Result |
|------|--------|
| Version | `1.0.0` in `pyproject.toml`, `src/stonks/__init__.py`, `uv.lock`, `web/package.json` and the OpenAPI contract. The release workflow checks that the tag matches `pyproject.toml`. |
| Changelog | `CHANGELOG.md` has a hand-written `1.0.0` section grouped by area, plus "Upgrading". The release workflow now publishes that section. Without one it falls back to `git cliff`, which would list about 1,460 commits for this first tag. |
| Docs | `CLAUDE.md`, `docs/architecture.md`, `docs/operations.md`, `docs/deploy.md`, `docs/strategies/README.md`, the design status lines and the docs site index match the code: 32 strategies and 6 wrappers, 22 survival tests, 8 constructors, SQLite migrations 001 to 044, DuckDB 001 to 022, the new blocks (`engine`, `streaming`, `calendars`, `screener`, `factors`, `assistant`, `lifecycle`). |
| Generated docs | `web/openapi.json`, `docs/api/*` regenerated. The docs tests pass (23). |
| Gates | ruff check and format pass. The pyright gate passes (465 errors, baseline 465, none new). Targeted tests pass (version, registry, docs, deploy, config and parity: over 1,400). Web lint, the generated client check and the production build pass. |

## Deploy dry run

Docker is not installed on the machine that prepared the release, so `docker compose config` and the image build could not run here. They run in CI (`deploy-lint` and `image` jobs) on the release commit. What ran instead:

| Check | How | Result |
|-------|-----|--------|
| Compose file, every profile | An offline stand-in for `docker compose config`: loads `deploy/compose.yaml` with its anchors, and for the core and each profile (`scheduler`, `lab-worker`, `backup`, `ibkr-paper`, `ibkr-live`, `ai`, then all together) checks images are pinned, `depends_on` targets are active, networks, volumes and secrets are declared, bind sources exist, and every `${VAR}` without a default is in `deploy/.env.example`. | Pass. The only findings are the four IBKR secret files, which the operator creates on the server (`deploy/ibkr/README.md`). |
| Tailscale overlay | Same stand-in: `compose.tailscale.yaml` only names services that exist. | Pass |
| Compose in CI | `deploy-lint` now runs `docker compose config` for the core, each profile and the Tailscale overlay, with placeholder IBKR secret files. | Added, runs on the next push |
| Deploy tests | `tests/unit/test_deploy_*.py` (crontab, IBKR, lab worker, probes, proxy) and the docs site test | 31 passed |
| Shell scripts | `bash -n` and `shellcheck -x` 0.11 on `deploy/scripts`, `deploy/backup` and `deploy/monitor` | Pass |
| Workflows | `actionlint` on `release.yml`, `ci.yml` and `deploy.yml`. The changelog extraction step was run by hand on `CHANGELOG.md` (88 lines for `1.0.0`, none for an unknown version, so the fallback runs). | Pass |
| Host check | `check-host.sh` has no dry mode. It ran on a copy of `deploy/` with a fake `docker` on `PATH`, no webhook and no ping URL, so nothing left the machine. Healthy stack: exit 0. Scheduler down and api unhealthy: exit 1 with both problems named. | Pass (the memory limit was lifted for the run: Git Bash on Windows has no `MemAvailable`) |
| Fresh install | `stonks db init` into an empty data folder | SQLite 001 to 044 and DuckDB 001 to 022 applied |
| Scheduler config | `stonks schedule check` on the fresh install | Loads. Reports the never-run jobs as missed deadlines, as designed |
| API | `stonks serve` on the fresh install | `/api/health/ready` 200 (state and lake ok), `/api/health/live` 200, console served |
| Image build | Not run here (no Docker). The build's two stages were checked on their own: `uv lock --check` and the web production build. | Build runs in CI |
| Terraform | Not run here (not installed). CI runs `terraform fmt` and `validate`. | CI |

## Owner's steps

1. **Merge.** Integrate `feat/roadmap` into `main` and wait for CI to pass, including `deploy-lint` (every profile) and `image` (build and smoke test). Done on 2026-12-05 (see above).
2. **Tag.** Done on 2026-12-05. On the merged `main`, after the release pull request:

   ```bash
   git tag -a v1.0.0 -m "Stonks 1.0.0"
   git push origin v1.0.0
   ```

3. **Release workflow.** Done (see above). It checks the tag against `pyproject.toml`, builds the amd64 and arm64 image with an SBOM and provenance, pushes `ghcr.io/<owner>/stonks:v1.0.0`, `1.0.0`, `1.0` and `latest`, and publishes the GitHub release with the `1.0.0` changelog section.
4. **Deploy workflow.** Not used: Stonks runs on the owner's PC ([deploy.md](deploy.md#local-pc-without-docker)), and the workflow skips without `DEPLOY_HOST`. For a server, it starts when the release succeeds and needs the repository secrets `DEPLOY_HOST`, `DEPLOY_SSH_KEY` and `DEPLOY_KNOWN_HOSTS` (and `TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET` over Tailscale), and `STONKS_URL` as a variable for the health check. `deploy.sh v1.0.0` snapshots the data, runs `stonks db init`, starts the new image and rolls back by itself if the health check fails. See [deploy.md](deploy.md).
5. **Server settings** (server only). Set `STONKS_IMAGE_TAG=v1.0.0` in `deploy/.env` if you pin tags. Add the new variables you need from the changelog's "Upgrading" section. Then run `docker compose run --rm api stonks users bootstrap --email you@example.com` on a first install.
6. **IBKR paper account.** Create the IBKR paper account and a dedicated API username with IBKR Mobile for the weekly login. Put the credentials in `deploy/ibkr/secrets/paper_username.txt` and `paper_password.txt`, add `ibkr-paper` to `COMPOSE_PROFILES`, and list the gateway under `[brokers.ibkr.gateways]` ([deploy/ibkr/README.md](../deploy/ibkr/README.md)). Set `STONKS_IBKR_FLEX_TOKEN` for the Flex statement checks. Then run stage 1: at least 20 trading days on the real schedule against the paper account, with `stonks live soak-report` and the kill switch drill (`stonks halts drill`). See [operations.md](operations.md#paper-soak-drills-and-live-tests).
7. **Market data plan.** The free EODHD plan gives end-of-day prices only, one year back. Fundamentals, calendars, news and the EODHD websockets for intraday need a paid plan (the planned choice is All-in-one). Quotes for the live preview, the pre-open gap check and the IBKR streaming source need IBKR market data subscriptions for each market you trade.
8. **Wiki.** The docs workflow syncs the API and MCP references to the wiki on the merge. The guides and glossary on the wiki live outside this repository and still need a manual read against this release. Later releases check them with `uv run python -m tools.docs_check --wiki FOLDER`, an item on the [release checklist](../CONTRIBUTING.md#releases-owner).
9. **Real money** waits for each stage gate (`stonks live stage report`), roadmap 19.12.
10. **Margin, later.** Margin accounts are off, and the first live account is a cash account. Once the cash account runs well, and only if you want longs and shorts on margin:
    1. Ask IBKR to upgrade the account to Reg T margin, and allow short selling.
    2. In the server settings, set `[production.risk.rules.account_rules] margin_accounts = true` (with `enabled = true`), `[production.risk.rules.margin_call] enabled = true`, and `account_type = "margin"` on the gateway under `[brokers.ibkr.gateways.<name>]`. Restart the API and the scheduler.
    3. Run the live contract test on the paper account first, to see which account value IBKR sends for the margin type (`STONKS_RUN_LIVE_TESTS=1 uv run pytest -m live -k margin_type`).
    4. In Live settings, set the account profile to Margin, tick the risks and save with a fresh code. Stonks refuses it unless IBKR reports a margin account.
    5. Check the Buying power and margin panel, and that the `live_margin` job runs. See [operations.md](operations.md#margin-accounts).
11. **Live options** (roadmap 17.8) ship off. Turn them on only once live stock trading is stable:
    1. Buy the IBKR options market data add-on (OPRA, US options) for the live account, and ask IBKR for the options trading level you want.
    2. Set up the Flex statement (`STONKS_IBKR_FLEX_TOKEN` and a query with the "Option Exercises, Assignments and Expirations" section), so assignments reach the ledger.
    3. Leave `[production.options] live` at true. Set it to false only to stop new option positions for everyone.
    4. On the Real-money settings page of a portfolio at `live_small` or higher, its own trader sets the options approval level, at or below what IBKR granted. It shows "Real-money options: on" once everything holds.
    5. Every option order waits on the Tickets page. See [operations.md](operations.md#live-options).

## Could not be checked here

- `docker compose config` and the image build (no Docker on this machine). Both run in CI and passed on 2026-12-05.
- Terraform (not installed). CI runs it.
- The release and deploy workflows themselves before the tag. The release ran green on the tag. The deploy failed for lack of secrets and now skips.
- The wiki guides (outside the repository).
