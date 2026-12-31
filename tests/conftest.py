"""Keep default test runs isolated from the developer's environment.

- The developer ``.env`` is loaded into the process environment only for
  live runs (``STONKS_RUN_LIVE_TESTS=1``, exported or set in ``.env``), and
  before any test module is imported: the live-API gates read ``os.environ``
  at module-decoration time.
- Every test not marked ``live`` runs with ``STONKS_*``, ``ALPACA_*`` and
  ``EODHD_API_KEY`` removed and ``dotenv.load_dotenv`` disabled (the CLI
  and API server call it themselves), so an absolute ``STONKS_DATA_DIR`` or
  a real broker key can never reach a hermetic test. Tests that need one
  set it with ``monkeypatch.setenv``.
- No network (TT-05): ``pytest-socket`` lets sockets connect only to
  loopback (``--allow-hosts`` in ``pyproject.toml``). Tests marked ``live``
  get the network back.
- Flaky tests listed in ``tests/quarantine.toml`` still run, but as
  non-strict ``xfail``, so they cannot fail a run (REQ-QUAL-TEST-11).
- A finished async test lets go of its event loop and fixtures
  (``tests/fixtures/closed_loops.py``), so a long run does not grow.
- CLI output is plain text everywhere. Typer forces colored output when it
  sees ``GITHUB_ACTIONS`` and decides at import time, so colors are turned
  off here, before any test imports the CLI.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import dotenv
import pytest

from stonks.ops.disk import DiskSpace
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.strategies._wrapping import TRUSTED_INNER_PREFIXES
from tests.fixtures.closed_loops import pytest_runtest_teardown  # noqa: F401 (a hook)
from tests.fixtures.db_templates import copy_migrated_lake, fast_lake_migrate, fast_state_migrate
from tools import quarantine

# Test modules define stub inner strategies for the wrappers; the app only
# trusts the catalog and registered user strategies (REQ-STRAT-CAT-7).
TRUSTED_INNER_PREFIXES.add("tests.")

_LIVE_FLAG = "STONKS_RUN_LIVE_TESTS"

# Plain CLI output on every machine, including CI (see module docstring).
os.environ["_TYPER_FORCE_DISABLE_TERMINAL"] = "1"
os.environ["NO_COLOR"] = "1"

# The .env at the repo root, relative to this conftest (tests/conftest.py).
_ENV = Path(__file__).parent.parent / ".env"
if _ENV.is_file() and "1" in (
    os.environ.get(_LIVE_FLAG),
    dotenv.dotenv_values(_ENV).get(_LIVE_FLAG),
):
    dotenv.load_dotenv(_ENV, override=False)


def enable_network_for_live_tests(items) -> None:
    """Give tests marked ``live`` the network; every other test may only
    connect to loopback."""
    for item in items:
        if item.get_closest_marker("live") is not None:
            item.add_marker(pytest.mark.enable_socket)


@pytest.fixture
def lake(tmp_path: Path) -> Iterator[DuckDBLake]:
    """An empty, migrated lake in the test's temp folder (TT-09). A test
    module that needs seeded data or another bar backend overrides it."""
    copy_migrated_lake(tmp_path / "lake.duckdb")
    db = DuckDBLake(tmp_path / "lake.duckdb")
    db.migrate()
    yield db
    db.close()


@pytest.fixture
def state(tmp_path: Path) -> Iterator[SqliteState]:
    """An empty, migrated state DB in the test's temp folder (TT-09,
    BE-25). A module that needs seeded rows overrides it."""
    db = SqliteState(tmp_path / "state.sqlite")
    db.migrate()
    yield db
    db.close()


#: Test modules that check the migrations themselves run them for real on
#: every DB; everything else copies a migrated template into a new lake or
#: state DB (tests/fixtures/db_templates.py, performance plan row 6). A test
#: elsewhere that must migrate from empty is marked ``real_migrations``.
_REAL_MIGRATION_MODULES = ("migration", "state_roundtrip", "state_transactions", "db_templates")


@pytest.fixture(autouse=True)
def _fast_migrations(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    name = request.node.path.name if request.node.path else ""
    if any(part in name for part in _REAL_MIGRATION_MODULES):
        return
    if request.node.get_closest_marker("real_migrations") is not None:
        return
    monkeypatch.setattr(SqliteState, "migrate", fast_state_migrate)
    monkeypatch.setattr(DuckDBLake, "migrate", fast_lake_migrate)


@pytest.fixture(autouse=True)
def _code_strategies_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Python strategies can be turned on only on Linux
    (``stonks.sandbox.boundary``). Their tests run on every machine."""
    from stonks.sandbox import boundary

    monkeypatch.setattr(boundary, "PLATFORM", "linux")


@pytest.fixture(autouse=True)
def _no_disk_questions(monkeypatch: pytest.MonkeyPatch) -> None:
    """A health report must not ask Windows about this PC's disks."""
    monkeypatch.setattr("stonks.ops.disk_encryption.read_disk", lambda _path: None)


@pytest.fixture(autouse=True)
def _forget_log_secrets() -> Iterator[None]:
    """A test that configures logging with its settings' secrets (some are
    short words such as ``test``) must not scrub them from the next test's
    lines on the same worker."""
    import stonks.logging as stonks_logging

    kept = stonks_logging._SECRETS
    yield
    stonks_logging._SECRETS = kept


# Test-run switches, not app settings: they must survive the isolation.
_TEST_SWITCHES = frozenset({"STONKS_UPDATE_GOLDEN", "STONKS_RUN_LIVE_TESTS", "STONKS_UX_SHOTS"})


@pytest.fixture(autouse=True)
def _wait_for_app_startup(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The app serves before its startup work ends (REQ-QUAL-RES-1). HTTP
    requests wait for it by themselves, but many tests use the services
    straight after entering a ``TestClient``, so entering waits here too.
    Mark a test ``startup_unwaited`` to see the app as it starts."""
    if request.node.get_closest_marker("startup_unwaited"):
        return
    from starlette.testclient import TestClient

    enter = TestClient.__enter__

    def enter_and_wait(self: TestClient) -> TestClient:
        client = enter(self)
        state = getattr(getattr(self, "app", None), "state", None)
        gate = getattr(state, "startup", None)
        if gate is not None:
            gate.wait(60)
        return client

    monkeypatch.setattr(TestClient, "__enter__", enter_and_wait)


def _is_isolated_var(name: str) -> bool:
    if name in _TEST_SWITCHES:
        return False
    return name.startswith(("STONKS_", "ALPACA_")) or name == "EODHD_API_KEY"


@pytest.fixture(autouse=True)
def _isolate_environment(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("live") is not None:
        return
    for name in [n for n in os.environ if _is_isolated_var(n)]:
        monkeypatch.delenv(name)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    # A worktree below a folder with a ``.env`` would say so on stderr.
    monkeypatch.setattr("stonks.env_secrets.ignored_env_file", lambda: None)
    # The values the log scrubber removes are process-wide. A CLI test with a
    # fake key must not scrub that word from the lines of a later test.
    monkeypatch.setattr("stonks.logging._SECRETS", ())
    # Lab survival tests run their backtests in-process unless a test asks
    # for a pool (``max_workers=...``): the suite already runs in parallel,
    # and in-process runs keep spy strategies' class-level records visible.
    # (Patched on the module, not through STONKS_LAB_MAX_WORKERS, which the
    # isolation above must strip like every STONKS_ variable.)
    monkeypatch.setattr("stonks.lab.parallel.default_max_workers", lambda: 1)
    # Each test gets its own lab process budget (REQ-LAB-PAR-6): a cap one
    # test's app set never limits the pools of the next test.
    from stonks.lab.parallel import ProcessBudget

    monkeypatch.setattr("stonks.lab.parallel.PROCESS_BUDGET", ProcessBudget())
    # ``stonks serve`` delivers alerts on its own thread by default. API
    # tests keep the deliveries they queued unless they ask for it.
    monkeypatch.setattr("stonks.scheduling.delivery.SERVE_DELIVERY_ENABLED", False)
    # It also runs real-time prices by default (REQ-LEAD-LIVE-1). An API test has
    # no data key, so its app would only tell the admin that prices are end
    # of day.
    monkeypatch.setattr("stonks.app.stream_host.SERVE_STREAM_ENABLED", False)
    # A command run in process scrubs its configured secrets from every log
    # line from then on. Each test starts with none, so a short test token
    # ("test") never masks the next test's own log lines.
    monkeypatch.setattr("stonks.logging._SECRETS", ())
    # The lockbox (REQ-LAB-DATA-12) keeps the last 12 months before today
    # from lab runs; most test windows are recent. It is off unless a test
    # is marked ``lockbox``.
    if request.node.get_closest_marker("lockbox") is None:
        monkeypatch.setattr("stonks.app.lab_lockbox.LabLockbox.start", lambda self: None)
    # Free disk space is the machine's, not the test's: the health report
    # (REQ-OPS-HLT-9) and the backup's space check (REQ-OPS-BAK-21) see a
    # roomy disk unless a test sets its own.
    monkeypatch.setattr("stonks.ops.disk.disk_space", _roomy_disk)
    # The clock check (REQ-OPS-DEP-22) never asks a real time server: the
    # clock is right unless a test injects its own source.
    monkeypatch.setattr("stonks.ops.clock_check.clock_offset", lambda server: 0.0)
    monkeypatch.setattr("stonks.ops.clock_check._cache", {})


def _roomy_disk(path: object) -> DiskSpace:
    return DiskSpace(total=4 * 10**12, free=2 * 10**12)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Live tests get the network back (TT-05). Browser journeys (``e2e``)
    run only when the marker expression names them (``-m e2e``), so the
    default run stays fast and needs no browser. Quarantined flaky tests
    (``tests/quarantine.toml``, REQ-QUAL-TEST-11) run as non-strict xfail."""
    enable_network_for_live_tests(items)
    quarantine.mark_items(items, quarantine.load(quarantine.ROOT / quarantine.QUARANTINE_FILE))
    # The long paper soak (``soak``) is opt in the same way (-m soak).
    markexpr = config.option.markexpr or ""
    opt_in = [m for m in ("e2e", "soak") if m not in markexpr]
    if not opt_in:
        return
    selected, deselected = [], []
    for item in items:
        skip = any(item.get_closest_marker(m) for m in opt_in)
        (deselected if skip else selected).append(item)
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = selected
