"""Pick the browser journeys a pull request can affect.

The E2E workflow runs every journey under ``tests/e2e`` on each push to
main, every night and by hand. A pull request runs only the journeys its
changes can reach:

1. Docs, requirements, unit and integration tests, console unit specs
   (``*.spec.ts``), deploy files and other tools run no journey.
2. Shared code runs every journey: the console's ``core``, ``shared`` and
   ``shell`` folders, its app wiring, generated client, styles and build
   files, the API app wiring, ``app``, ``auth``, ``core``, ``store`` and the
   settings on the server side, the e2e conftest and stack, the workflows,
   this file and the locked dependencies. See ``RUN_ALL``.
3. A file in a known area runs that area's journeys (``AREAS``). Areas are
   named by console page folders, console API services, API routers and
   server packages. A console change also runs the smoke set (``SMOKE``):
   the shell, sign-in, the kill switch and the money keys.
4. A changed journey or e2e helper runs itself and every journey that
   imports it.
5. Anything else runs every journey. When unsure, run it all.

A selection of every journey is reported as ``all``.

    uv run python -m tools.affected_e2e --base origin/main     # this branch
    uv run python -m tools.affected_e2e --files changed.txt --github-output "$GITHUB_OUTPUT"

The tool uses only the standard library, so CI can run it before
installing anything.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from tools.affected_tests import git_changes, parse_changes, shard_count
from tools.ci_shards import find_test_files, load_durations, weights

#: Where the journeys live, relative to the repo root.
E2E_DIR = "tests/e2e"

#: Parallel shards of a full run (``E2E_SHARDS`` in ``e2e.yml``).
MAX_SHARDS = 3

#: Journeys every console change runs: the shell and kill switch, sign-in,
#: and the money keys (ticket approval).
SMOKE: tuple[str, ...] = (
    "tests/e2e/test_journeys_account.py",
    "tests/e2e/test_journeys_money_keys.py",
    "tests/e2e/test_journeys_ux_shell.py",
)

#: Changed paths that run no journey, as regular expressions over the
#: repo-relative POSIX path. Checked first.
RUN_NONE_FIRST: tuple[str, ...] = (
    r"^web/.*\.spec\.ts$",
    # A What's new note is text that the unit tests check.
    r"^src/stonks/whats_new/notes/",
)

#: Changed paths that run every journey, as (pattern, why).
RUN_ALL: tuple[tuple[str, str], ...] = (
    (r"^web/src/app/(core|shared|shell)/", "shared console code"),
    (r"^web/src/app/app\.[^/]*$", "the console's app wiring"),
    (r"^web/src/app/api/(generated/|provide-api|api-call|models|auth\.service)", "the API client"),
    (r"^web/(?!src/app/(pages|api)/)", "a console build or wiring file"),
    (r"^src/stonks/api/(?!routers/|agui\.py$)", "the API app wiring"),
    (r"^src/stonks/api/routers/(__init__|_jobs_common|auth)\.py$", "shared API routing"),
    (
        r"^src/stonks/(app|auth|core|store|security|config_overrides)/",
        "shared server code",
    ),
    (r"^src/stonks/(__init__|config|logging|cli|env_secrets)\.py$", "server start-up"),
    (r"^config/", "the shipped settings"),
    (r"^(pyproject\.toml|uv\.lock)$", "the dependencies"),
    (r"(^|/)conftest\.py$", "a conftest file"),
    (r"^tests/(fixtures|fakes)/", "a shared fixture"),
    (r"^tests/e2e/(stack|serve|perf_check|__init__)\.py$", "the e2e stack"),
    (r"^\.github/workflows/", "a workflow"),
    (r"^tools/(affected_e2e|affected_tests|ci_shards)\.py$", "the CI tooling"),
)

#: Changed paths that run no journey, checked after the areas.
RUN_NONE: tuple[str, ...] = (
    r"^docs/",
    r"^(?!src/|web/|tests/e2e/)[^\s]*\.md$",
    r"^tests/(?!e2e/)",
    r"^(deploy|infra)/",
    r"^\.github/",
    r"^tools/",
    r"^(Dockerfile|\.dockerignore|\.gitignore|\.gitattributes|cliff\.toml|LICENSE[^/]*)$",
    r"^src/stonks/cli_[a-z_]+\.py$",
)

#: Server files whose change stops ``stonks serve`` from starting when they
#: break, so they run the smoke set.
SMOKE_ONLY: tuple[str, ...] = (r"^src/stonks/cli_[a-z_]+\.py$",)


@dataclass(frozen=True)
class Area:
    """One part of the product and the journeys that drive it.

    ``pages`` are folders under ``web/src/app/pages``, ``services`` stems of
    ``web/src/app/api/<stem>.service.ts``, ``routers`` modules under
    ``src/stonks/api/routers``, ``packages`` packages or modules under
    ``src/stonks``. ``folders`` are any other folders, from the repo root.
    ``tests`` are file name patterns under ``tests/e2e``.
    """

    name: str
    tests: tuple[str, ...]
    pages: tuple[str, ...] = ()
    services: tuple[str, ...] = ()
    routers: tuple[str, ...] = ()
    packages: tuple[str, ...] = ()
    folders: tuple[str, ...] = ()

    def matches(self, path: str) -> bool:
        p = PurePosixPath(path)
        parts = p.parts
        if path.startswith(tuple(f"{folder}/" for folder in self.folders)):
            return True
        if len(parts) >= 5 and parts[:4] == ("web", "src", "app", "pages"):
            return parts[4] in self.pages
        if len(parts) == 5 and parts[:4] == ("web", "src", "app", "api"):
            return p.name.removesuffix(".ts").removesuffix(".service") in self.services
        if len(parts) == 5 and parts[:4] == ("src", "stonks", "api", "routers"):
            return p.stem in self.routers
        if path == "src/stonks/api/agui.py":
            return "agui" in self.routers
        if len(parts) >= 3 and parts[:2] == ("src", "stonks"):
            return parts[2] in self.packages or parts[2].removesuffix(".py") in self.packages
        return False


AREAS: tuple[Area, ...] = (
    Area("docs site", tests=("test_docs_site.py",), folders=("docs/site",)),
    Area(
        "assistant",
        tests=("test_achat_*.py", "test_chat_*.py", "test_journeys_assistant.py"),
        pages=("assistant",),
        services=(
            "assistant",
            "assistant-attachments",
            "assistant-chat",
            "assistant-conversations",
            "assistant-events",
            "assistant-keys",
            "assistant-models",
            "assistant-prefs",
            "assistant-skills",
            "assistant-stream",
        ),
        routers=("assistant", "assistant_chat", "agui"),
        packages=("assistant", "mcp"),
    ),
    Area(
        "strategies",
        tests=(
            "test_phone_rules.py",
            "test_journeys.py",
            "test_journeys_strategies.py",
            "test_journeys_subscribe.py",
            "test_journeys_newer_version.py",
            "test_journeys_ux_lab.py",
            "test_journeys_no_broker.py",
            "test_accessibility*.py",
        ),
        pages=("strategies", "going-live"),
        services=(
            "strategies",
            "shadow",
            "signals",
            "model-versions",
            "retirement-choices",
            "decisions",
        ),
        routers=(
            "strategies",
            "catalog",
            "golive",
            "model_versions",
            "shadow",
            "signals",
            "retirement_choices",
            "decisions",
            "starter",
        ),
        packages=("registry", "lifecycle", "starter", "strategies"),
    ),
    Area(
        "research",
        tests=(
            "test_journeys_build_and_research.py",
            "test_journeys_lockbox.py",
            "test_journeys_progress.py",
            "test_journeys_research.py",
            "test_journeys_running_jobs.py",
            "test_journeys_ux_lab.py",
            "test_journeys_ticker_field.py",
            "test_journeys_strategies.py",
            "test_journeys_studio_flow.py",
        ),
        pages=("lab", "studio"),
        services=("lab", "lab-choices", "studio", "factors", "research", "jobs-api"),
        routers=("lab", "lab_verify", "lab_worker", "studio", "factors", "jobs", "requests"),
        packages=("lab", "backtest", "factors", "stats", "strategies", "features", "breadth"),
    ),
    Area(
        "data",
        tests=(
            "test_phone_rules.py",
            "test_journeys_data.py",
            "test_journeys_empty_install.py",
            "test_journeys_universes.py",
            "test_journeys_ticker_field.py",
            "test_journeys_research.py",
        ),
        pages=("universes", "data", "ticker-settle.ts"),
        services=("universes", "ingest", "search", "market"),
        routers=("universes", "sources", "ingest", "statements", "data_rules", "market"),
        packages=("universes", "ingest", "funds", "quotas"),
    ),
    Area(
        "screener",
        tests=(
            "test_phone_rules.py",
            "test_journeys_calendar_screener.py",
            "test_journeys_comforts.py",
            "test_journeys_workspace.py",
            "test_journeys_ticker_field.py",
            "test_accessibility*.py",
        ),
        pages=("screener", "calendar", "watchlists"),
        services=("screener", "calendars", "watchlists"),
        routers=("screener", "screen_alerts", "calendars", "watchlists"),
        packages=("screener", "calendars"),
    ),
    Area(
        "orders",
        tests=(
            "test_phone_rules.py",
            "test_journeys.py",
            "test_journeys_manual.py",
            "test_journeys_money_keys.py",
            "test_journeys_ux_today.py",
            "test_journeys_ux_shell.py",
            "test_journeys_no_broker.py",
            "test_journeys_portfolio.py",
            "test_chat_journeys.py",
        ),
        pages=("orders", "tickets", "trades"),
        services=(
            "orders",
            "manual-orders",
            "order-drafts",
            "tickets",
            "ticks",
            "execution",
            "tca",
            "price-alerts",
        ),
        routers=(
            "orders",
            "manual_orders",
            "order_drafts",
            "tickets",
            "ticks",
            "execution",
            "tca",
            "reconcile",
            "ledger",
            "price_alerts",
        ),
        packages=("execution", "production", "portfolio", "price_alerts", "engine"),
    ),
    Area(
        "today",
        tests=(
            "test_journeys.py",
            "test_journeys_ux_today.py",
            "test_journeys_workspace.py",
            "test_web_vitals.py",
        ),
        pages=("home",),
        services=("briefings",),
        routers=("first_screen",),
    ),
    Area(
        "portfolios",
        tests=(
            "test_phone_rules.py",
            "test_journeys.py",
            "test_journeys_portfolio.py",
            "test_journeys_plans.py",
            "test_journeys_live.py",
            "test_journeys_live_stages.py",
            "test_journeys_stream.py",
            "test_journeys_subscribe.py",
            "test_journeys_ux_shell.py",
            "test_journeys_money_keys.py",
        ),
        pages=("portfolios", "plans", "live", "going-live"),
        services=(
            "portfolio",
            "portfolios",
            "plans",
            "live",
            "halts",
            "risk",
            "subscriptions",
            "cash-flows",
            "stream",
        ),
        routers=(
            "portfolio",
            "portfolios",
            "plans",
            "live",
            "halts",
            "risk",
            "pnl",
            "cash_flows",
            "stream",
            "brokers",
            "golive",
        ),
        packages=("accounts", "plans", "production", "streaming", "engine", "fx"),
    ),
    Area(
        "account",
        tests=(
            "test_journeys_account.py",
            "test_journeys_signup.py",
            "test_journeys_onboarding.py",
            "test_journeys_language.py",
            "test_journeys_workspace.py",
            "test_journeys_comforts.py",
        ),
        pages=(
            "login",
            "password",
            "signup",
            "profile",
            "settings",
            "welcome",
            "landing",
            "legal",
            "no-access.page.ts",
            "not-found.page.ts",
            "entry-state.scss",
            "entry-state.ts",
            "whats-new",
        ),
        services=("account", "onboarding", "platform", "whats-new"),
        routers=("account", "onboarding", "platform", "whats_new"),
        packages=("signup", "whats_new"),
    ),
    Area(
        "notifications",
        tests=(
            "test_journeys_no_broker.py",
            "test_journeys_manual.py",
            "test_journeys_account.py",
            "test_journeys_calendar_screener.py",
        ),
        pages=("notifications",),
        services=("notifications", "alerts", "telegram"),
        routers=("notifications", "alerts", "telegram", "console_events"),
        packages=("notify", "telegram", "platform_alerts"),
    ),
    Area(
        "connections",
        tests=(
            "test_journeys_comforts.py",
            "test_journeys_portfolio.py",
            "test_journeys_broker_route_phone.py",
        ),
        pages=("connections",),
        services=("connections", "statement-imports"),
        routers=("connections", "statement_imports", "brokers"),
        packages=("connections",),
    ),
    Area(
        "admin",
        tests=(
            "test_phone_rules.py",
            "test_journeys_admin.py",
            "test_journeys_progress.py",
            "test_journeys_running_jobs.py",
            "test_journeys_account.py",
            "test_web_vitals.py",
        ),
        pages=("admin-audit", "admin-users", "ops", "health", "help"),
        services=(
            "audit",
            "users",
            "deploys",
            "operations",
            "schedule",
            "system",
            "health",
            "controls-review",
        ),
        routers=(
            "audit",
            "backups",
            "deploys",
            "schedule",
            "system_settings",
            "health",
            "status",
            "ops_drain",
            "controls_review",
        ),
        packages=(
            "ops",
            "scheduling",
            "platform_monitor",
            "platform_view",
            "status_board",
            "autodeploy",
            "retention",
            "processes",
        ),
    ),
    Area(
        "insights",
        tests=(
            "test_books_pages.py",
            "test_phone_rules.py",
            "test_journeys_insights.py",
            "test_journeys_options.py",
            "test_journeys_workspace.py",
            "test_journeys_assistant.py",
            "test_accessibility*.py",
        ),
        pages=("insights", "journal", "charts", "options"),
        services=("insights", "journal", "charts", "options", "tax", "exports"),
        routers=("insights", "journal", "charts", "options", "tax", "exports", "live_prices"),
        packages=("insights", "journal", "options", "tax", "reporting", "fx"),
    ),
    Area(
        "demo",
        tests=("test_journeys_comforts.py", "test_journeys_workspace.py"),
        pages=("demo",),
        services=("demo",),
        routers=("demo",),
        packages=("sandbox",),
    ),
)

Mode = Literal["all", "none", "some"]


@dataclass(frozen=True)
class Selection:
    """What to run: ``all`` journeys, ``none`` of them, or ``some``."""

    mode: Mode
    tests: tuple[str, ...] = ()
    reason: str = ""


# ---- The e2e helpers ------------------------------------------------------------


def _importers(root: Path, extra: Iterable[str] = ()) -> dict[str, set[str]]:
    """Module stem -> the stems of the e2e modules that import it.

    ``extra`` names stems that may no longer exist (a deleted helper), so
    the journeys that still import them are found."""
    folder = root / E2E_DIR
    texts = {p.stem: p.read_text(encoding="utf-8") for p in folder.glob("*.py")}
    names = set(texts) | set(extra)
    out: dict[str, set[str]] = {stem: set() for stem in names}
    for stem, text in texts.items():
        for other in names:
            if other == stem:
                continue
            dotted = re.search(rf"\btests\.e2e\.{re.escape(other)}\b", text)
            named = re.search(rf"from tests\.e2e import [^\n]*\b{re.escape(other)}\b", text)
            if dotted or named:
                out[other].add(stem)
    return out


def _reaching(stem: str, importers: dict[str, set[str]]) -> set[str]:
    """``stem`` and every e2e module that imports it, directly or not."""
    seen = {stem}
    todo = [stem]
    while todo:
        for user in importers.get(todo.pop(), ()):
            if user not in seen:
                seen.add(user)
                todo.append(user)
    return seen


# ---- Selection ------------------------------------------------------------------


def _expand(patterns: Iterable[str], journeys: Sequence[str]) -> set[str]:
    out: set[str] = set()
    for pattern in patterns:
        out.update(j for j in journeys if PurePosixPath(j).match(pattern))
    return out


def select(paths: Iterable[str], root: Path) -> Selection:
    """The journeys the changed ``paths`` (repo-relative POSIX) can reach."""
    paths = [raw.strip().replace("\\", "/") for raw in paths]
    journeys = find_test_files(root / E2E_DIR, root)
    chosen: set[str] = set()
    importers: dict[str, set[str]] | None = None
    for path in paths:
        if not path:
            continue
        if any(re.search(p, path) for p in RUN_NONE_FIRST):
            continue
        for pattern, why in RUN_ALL:
            if re.search(pattern, path):
                return Selection("all", reason=f"{path} is {why}")
        if path.startswith(E2E_DIR + "/"):
            p = PurePosixPath(path)
            if p.suffix != ".py" or len(p.parts) != 3:
                return Selection("all", reason=f"{path} is an e2e file the selector cannot place")
            if importers is None:
                importers = _importers(
                    root, (PurePosixPath(q).stem for q in paths if q.startswith(E2E_DIR + "/"))
                )
            if importers and "conftest" in _reaching(p.stem, importers):
                return Selection("all", reason=f"the e2e conftest imports {path}")
            reached = {f"{E2E_DIR}/{s}.py" for s in _reaching(p.stem, importers)} & set(journeys)
            exists = (root / path).is_file()
            if not reached and exists and not p.stem.startswith("test_"):
                return Selection("all", reason=f"no journey imports the e2e helper {path}")
            chosen |= reached
            continue
        areas = [a for a in AREAS if a.matches(path)]
        if areas:
            for area in areas:
                chosen |= _expand(area.tests, journeys)
            if path.startswith("web/"):
                chosen |= set(SMOKE)
            continue
        if any(re.search(p, path) for p in SMOKE_ONLY):
            chosen |= set(SMOKE)
            continue
        if any(re.search(p, path) for p in RUN_NONE):
            continue
        return Selection("all", reason=f"no rule covers {path}, so every journey runs")
    chosen &= set(journeys)
    if not chosen:
        return Selection("none", reason="no journey reaches the changed files")
    if chosen == set(journeys):
        return Selection("all", reason="the changes reach every journey")
    return Selection("some", tuple(sorted(chosen)), f"{len(chosen)} journeys reach the changes")


def shards_for(
    tests: Sequence[str], root: Path, max_shards: int, durations: dict[str, float] | None = None
) -> int:
    """Shards for ``tests``, so none is slower than a shard of a full run."""
    folder = root / E2E_DIR
    if durations is None:
        durations = load_durations(root)
    cost = weights(find_test_files(folder, root), root, durations, tests=folder)
    total = sum(cost.values())
    return shard_count(sum(cost.get(t, 0.0) for t in tests), total, max_shards)


# ---- Command line ---------------------------------------------------------------


def _paths(text: str) -> list[str]:
    out: list[str] = []
    for change in parse_changes(text):
        out.append(change.path)
        if change.old:
            out.append(change.old)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.affected_e2e", description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--base", help="git ref to diff against (merge base to HEAD)")
    source.add_argument("--files", help="file of changed paths or name-status lines ('-' = stdin)")
    parser.add_argument("--max-shards", type=int, default=MAX_SHARDS)
    parser.add_argument("--github-output", help="append run=, tests=, shards=, selection= here")
    args = parser.parse_args(argv)
    root = Path(".")

    try:
        if args.files:
            text = (
                sys.stdin.read()
                if args.files == "-"
                else Path(args.files).read_text(encoding="utf-8")
            )
            paths = _paths(text)
        else:
            changes = git_changes(root, args.base or "origin/main")
            paths = [c.path for c in changes] + [c.old for c in changes if c.old]
        selection = select(paths, root)
    except (OSError, ValueError, re.error, subprocess.CalledProcessError) as exc:
        selection = Selection("all", reason=f"could not decide ({exc}), running every journey")

    if selection.mode == "some":
        try:
            shards = shards_for(selection.tests, root, args.max_shards)
        except (OSError, ValueError):
            shards = args.max_shards
    else:
        shards = args.max_shards
    report = {
        "mode": selection.mode,
        "reason": selection.reason,
        "tests": list(selection.tests),
        "shards": shards,
    }
    print(json.dumps(report, indent=2))
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as out:
            out.write(f"run={'false' if selection.mode == 'none' else 'true'}\n")
            out.write(f"tests={selection.mode}\n")
            out.write(f"shards={json.dumps(list(range(1, shards + 1)), separators=(',', ':'))}\n")
            out.write(f"shard_count={shards}\n")
            out.write(f"selection={json.dumps(list(selection.tests), separators=(',', ':'))}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
