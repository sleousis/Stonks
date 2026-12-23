"""Every migration runs from an empty database (REQ-OPS-CI-16).

The other path, from a copy of the previous release's schema and data, is
``tests/integration/test_upgrade_from_releases.py``. A change to any migration
runs the whole suite on its pull request (``tools/affected_tests.py``), and
main runs it on every push, so CI fails when either path errors."""

from __future__ import annotations

from pathlib import Path

from stonks.store import lake as lake_mod
from stonks.store import state as state_mod
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tools.affected_tests import run_all_reason


def _all(folder: Path) -> list[int]:
    return sorted(int(p.stem.split("_", 1)[0]) for p in folder.glob("*.sql"))


def test_the_state_database_migrates_from_empty(tmp_path):
    path = tmp_path / "state.sqlite"
    assert not path.exists()
    with SqliteState(path) as state:
        state.migrate()
        assert state.applied_migrations() == _all(state_mod.MIGRATIONS_DIR)
        assert [tuple(r) for r in state.sql("PRAGMA integrity_check")] == [("ok",)]
        assert list(state.sql("PRAGMA foreign_key_check")) == []
        state.migrate()  # a second start applies nothing
        assert state.applied_migrations() == _all(state_mod.MIGRATIONS_DIR)


def test_the_lake_migrates_from_empty(tmp_path):
    path = tmp_path / "lake.duckdb"
    assert not path.exists()
    lake = DuckDBLake(path)
    try:
        lake.migrate()
        assert lake.applied_migrations() == _all(lake_mod.MIGRATIONS_DIR)
        lake.migrate()
        assert lake.applied_migrations() == _all(lake_mod.MIGRATIONS_DIR)
    finally:
        lake.close()


def test_a_migration_change_runs_both_paths_on_its_pull_request():
    assert run_all_reason("src/stonks/store/migrations_sqlite/200_new.sql")
    assert run_all_reason("src/stonks/store/migrations_duckdb/090_new.sql")
