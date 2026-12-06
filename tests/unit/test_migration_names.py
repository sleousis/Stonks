"""Applied migrations are recorded by name, so the deployer can compare
two releases' schemas and refuse a downgrade (auto-deploy findings 5, 6)."""

from __future__ import annotations

import sqlite3

import pytest

from stonks.store.lake import DuckDBLake
from stonks.store.migration_names import MigrationMismatch
from stonks.store.state import SqliteState


def test_state_records_every_migration_by_name(tmp_path):
    with SqliteState(tmp_path / "s.sqlite") as state:
        state.migrate()
        names = state.applied_migration_names()
    assert names[0].startswith("001_")
    assert "076_drain" in names
    assert names == sorted(names)


def test_lake_records_every_migration_by_name(tmp_path):
    with DuckDBLake(tmp_path / "l.duckdb") as lake:
        lake.migrate()
        names = lake.applied_migration_names()
    assert names and names[0].startswith("001_")


def test_an_old_state_file_gets_its_names_filled(tmp_path):
    path = tmp_path / "s.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    con = sqlite3.connect(path)
    con.execute("UPDATE schema_migrations SET name = NULL")
    con.commit()
    con.close()
    with SqliteState(path) as state:
        state.migrate()
        assert "076_drain" in state.applied_migration_names()


def test_a_number_that_names_another_file_is_refused(tmp_path):
    path = tmp_path / "s.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    con = sqlite3.connect(path)
    con.execute("UPDATE schema_migrations SET name = '076_something_else' WHERE version = 76")
    con.commit()
    con.close()
    with SqliteState(path) as state, pytest.raises(MigrationMismatch, match="076"):
        state.migrate()
