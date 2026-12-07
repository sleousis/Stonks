"""Migration files: one file per number, refused at load time otherwise.

Two files once shared number 072 (the gateway stage and the assistant chat
merged the same day). The runners keyed by number, so a fresh state DB
failed with ``UNIQUE constraint failed: schema_migrations.version`` and an
existing one silently skipped the second file."""

from __future__ import annotations

from pathlib import Path

import pytest

import stonks.store as store
from stonks.store import lake as lake_mod
from stonks.store import state as state_mod
from stonks.store.migration_files import DuplicateMigrationError, migration_files
from stonks.store.state import SqliteState

STORE = Path(store.__file__).parent


@pytest.mark.parametrize("folder", ["migrations_sqlite", "migrations_duckdb"])
def test_every_shipped_migration_has_its_own_number(folder):
    files = migration_files(STORE / folder)
    numbers = [n for n, _ in files]
    assert len(numbers) == len(set(numbers)), folder
    assert numbers == sorted(numbers)


def test_two_files_with_one_number_are_refused_by_name(tmp_path):
    (tmp_path / "001_a.sql").write_text("SELECT 1;")
    (tmp_path / "002_b.sql").write_text("SELECT 1;")
    (tmp_path / "002_c.sql").write_text("SELECT 1;")
    with pytest.raises(DuplicateMigrationError, match=r"002.*002_b\.sql.*002_c\.sql"):
        migration_files(tmp_path)


def test_state_migrate_refuses_a_duplicate_before_applying_anything(tmp_path, monkeypatch):
    migs = tmp_path / "migs"
    migs.mkdir()
    (migs / "001_a.sql").write_text("CREATE TABLE a (x INTEGER);")
    (migs / "002_b.sql").write_text("CREATE TABLE b (x INTEGER);")
    (migs / "002_c.sql").write_text("CREATE TABLE c (x INTEGER);")
    monkeypatch.setattr(state_mod, "MIGRATIONS_DIR", migs)
    with SqliteState(tmp_path / "state.sqlite") as s:
        with pytest.raises(DuplicateMigrationError):
            s.migrate()
        assert s.applied_migrations() == []
        assert "a" not in s.tables()


def test_lake_migrate_refuses_a_duplicate(tmp_path, monkeypatch):
    migs = tmp_path / "migs"
    migs.mkdir()
    (migs / "001_a.sql").write_text("CREATE TABLE a (x INTEGER);")
    (migs / "001_b.sql").write_text("CREATE TABLE b (x INTEGER);")
    monkeypatch.setattr(lake_mod, "MIGRATIONS_DIR", migs)
    lake = lake_mod.DuckDBLake(tmp_path / "lake.duckdb")
    try:
        with pytest.raises(DuplicateMigrationError):
            lake.migrate()
    finally:
        lake.close()


def test_a_fresh_state_db_applies_every_migration(tmp_path):
    numbers = [n for n, _ in migration_files(state_mod.MIGRATIONS_DIR)]
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        assert s.applied_migrations() == numbers
        s.migrate()  # idempotent
        assert s.applied_migrations() == numbers
