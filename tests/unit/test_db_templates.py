"""The migrated database templates the test suite copies (performance plan
row 6, ``tests/fixtures/db_templates.py``).

This module's name keeps it on the real migrations (``tests/conftest.py``),
so every comparison here is against a database that really migrated."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import stonks.store.lake as lake_mod
import stonks.store.state as state_mod
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.fixtures import db_templates
from tests.fixtures.db_templates import (
    copy_migrated_lake,
    fast_lake_migrate,
    fast_state_migrate,
    migrations_key,
    shared_template,
)


def _lake_schema(lake: DuckDBLake) -> list[tuple[object, ...]]:
    return lake.con.execute(
        "SELECT table_name, column_name, data_type FROM duckdb_columns() "
        "WHERE database_name = current_database() ORDER BY ALL"
    ).fetchall()


def _lake_versions(lake: DuckDBLake) -> list[tuple[object, ...]]:
    return lake.con.execute("SELECT version, name FROM schema_migrations ORDER BY 1").fetchall()


def _state_schema(state: SqliteState) -> list[tuple[object, ...]]:
    return state.con.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
    ).fetchall()


@pytest.fixture
def shared_root(tmp_path, monkeypatch):
    """A fresh shared folder, and nothing remembered from earlier tests."""
    root = tmp_path / "shared"
    monkeypatch.setattr(db_templates, "_shared_root", lambda: root)
    monkeypatch.setattr(db_templates, "_shared", {})
    return root


# ---- the key --------------------------------------------------------------------------


def test_the_key_changes_with_any_migration_file(tmp_path):
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "001_a.sql").write_text("CREATE TABLE a (x INT);", encoding="utf-8")
    first = migrations_key(folder)
    assert migrations_key(folder) == first
    (folder / "001_a.sql").write_text("CREATE TABLE a (x BIGINT);", encoding="utf-8")
    edited = migrations_key(folder)
    (folder / "002_b.sql").write_text("CREATE TABLE b (y INT);", encoding="utf-8")
    added = migrations_key(folder)
    assert len({first, edited, added}) == 3


def test_the_key_ignores_files_that_are_not_migrations(tmp_path):
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "001_a.sql").write_text("CREATE TABLE a (x INT);", encoding="utf-8")
    before = migrations_key(folder)
    (folder / "README.md").write_text("notes", encoding="utf-8")
    assert migrations_key(folder) == before


# ---- shared templates -----------------------------------------------------------------


def test_a_template_is_built_once_and_found_by_the_next_process(shared_root, monkeypatch):
    builds: list[Path] = []

    def build(folder: Path) -> None:
        builds.append(folder)
        (folder / "db").write_text("built", encoding="utf-8")

    first = shared_template("thing", "k1", build)
    # a new process: nothing remembered, the folder on disk is reused
    monkeypatch.setattr(db_templates, "_shared", {})
    again = shared_template("thing", "k1", build)
    assert first == again and (again / "db").read_text(encoding="utf-8") == "built"
    assert len(builds) == 1
    # another key gets its own folder, so a branch with other migrations
    # never copies this one
    other = shared_template("thing", "k2", build)
    assert other != first and len(builds) == 2


def test_a_half_built_template_is_never_used(shared_root):

    def broken(folder: Path) -> None:
        (folder / "db").write_text("half", encoding="utf-8")
        raise RuntimeError("the build died")

    with pytest.raises(RuntimeError):
        shared_template("thing", "k1", broken)
    leftovers = [p.name for p in shared_root.iterdir()]
    assert not any(name == "thing-k1" for name in leftovers)

    def build(folder: Path) -> None:
        (folder / "db").write_text("whole", encoding="utf-8")

    done = shared_template("thing", "k1", build)
    assert (done / "db").read_text(encoding="utf-8") == "whole"


def test_a_process_that_loses_the_race_uses_the_winners_template(shared_root):

    def build(folder: Path) -> None:
        (folder / "db").write_text("mine", encoding="utf-8")
        # another worker finished first while this one was building
        winner = folder.parent / "thing-k1"
        winner.mkdir()
        (winner / "db").write_text("theirs", encoding="utf-8")

    done = shared_template("thing", "k1", build)
    assert (done / "db").read_text(encoding="utf-8") == "theirs"
    assert [p.name for p in shared_root.iterdir()] == ["thing-k1"]


# ---- the lake -------------------------------------------------------------------------


def test_a_fast_lake_migrate_matches_the_real_one(tmp_path):
    real = DuckDBLake(tmp_path / "real" / "lake.duckdb")
    real.migrate()
    fast = DuckDBLake(tmp_path / "fast" / "lake.duckdb")
    fast_lake_migrate(fast)
    try:
        assert _lake_schema(fast) == _lake_schema(real)
        assert _lake_versions(fast) == _lake_versions(real)
        assert fast.bar_backend == "duckdb"
        # it writes like any lake
        fast.con.execute("INSERT INTO instruments (id, asset_class) VALUES ('A.US', 'equity')")
    finally:
        real.close()
        fast.close()


def test_a_fast_lake_migrate_keeps_a_requested_parquet_store(tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb", bar_backend="parquet")
    try:
        fast_lake_migrate(lake)
        assert lake.bar_backend == "parquet"
        assert (tmp_path / "bars").is_dir()
    finally:
        lake.close()


def test_a_lake_with_tables_runs_the_real_migrations(tmp_path, monkeypatch):
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.con.execute("CREATE TABLE mine (x INT)")
    copied: list[Path] = []
    monkeypatch.setattr(db_templates.shutil, "copyfile", lambda *a: copied.append(a[1]))
    try:
        fast_lake_migrate(lake)
        assert "mine" in lake.tables() and "bars" in lake.tables()
    finally:
        lake.close()
    assert copied == []


def test_an_in_memory_lake_runs_the_real_migrations(monkeypatch):
    copied: list[Path] = []
    monkeypatch.setattr(db_templates.shutil, "copyfile", lambda *a: copied.append(a[1]))
    with DuckDBLake(":memory:") as lake:
        fast_lake_migrate(lake)
        assert "bars" in lake.tables()
    assert copied == []


def test_other_lake_migrations_run_for_real(tmp_path, monkeypatch):
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "001_only.sql").write_text("CREATE TABLE only_one (x INT);", encoding="utf-8")
    monkeypatch.setattr(lake_mod, "MIGRATIONS_DIR", folder)
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        fast_lake_migrate(lake)
        assert "only_one" in lake.tables() and "bars" not in lake.tables()


def test_a_test_that_picks_the_lake_migrations_runs_them_for_real(tmp_path, monkeypatch):
    files = lake_mod.migration_files(lake_mod.MIGRATIONS_DIR)
    monkeypatch.setattr(lake_mod, "migration_files", lambda folder: files[:3])
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        fast_lake_migrate(lake)
        versions = lake.con.execute("SELECT count(*) FROM schema_migrations").fetchone()
        assert versions == (3,)


def test_copy_migrated_lake_gives_a_migrated_file(tmp_path):
    copy_migrated_lake(tmp_path / "copy" / "lake.duckdb")
    with DuckDBLake(tmp_path / "copy" / "lake.duckdb") as lake:
        assert "bars" in lake.tables()


# ---- the state DB ---------------------------------------------------------------------


def test_a_fast_state_migrate_matches_the_real_one(tmp_path):
    real = SqliteState(tmp_path / "real.sqlite")
    real.migrate()
    fast = SqliteState(tmp_path / "fast.sqlite")
    fast_state_migrate(fast)
    try:
        assert _state_schema(fast) == _state_schema(real)
        assert fast.con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert fast.con.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        real.close()
        fast.close()


def test_other_state_migrations_run_for_real(tmp_path, monkeypatch):
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "001_only.sql").write_text("CREATE TABLE only_one (x INT);", encoding="utf-8")
    monkeypatch.setattr(state_mod, "MIGRATIONS_DIR", folder)
    state = SqliteState(tmp_path / "state.sqlite")
    try:
        fast_state_migrate(state)
        names = {r[0] for r in state.con.execute("SELECT name FROM sqlite_master")}
        assert "only_one" in names and "jobs" not in names
    finally:
        state.close()


# ---- the suite's switch ---------------------------------------------------------------


def test_this_module_migrates_for_real():
    """The conftest leaves the migration tests on the real migrations."""
    assert DuckDBLake.migrate is db_templates.REAL_LAKE_MIGRATE
    assert SqliteState.migrate is db_templates.REAL_STATE_MIGRATE


@pytest.mark.real_migrations
def test_the_marker_keeps_any_test_on_the_real_migrations():
    assert DuckDBLake.migrate is db_templates.REAL_LAKE_MIGRATE


def test_templates_left_by_old_runs_are_pruned(shared_root):
    root = shared_root
    old = root / "lake-oldkey"
    old.mkdir(parents=True)
    (old / "lake.duckdb").write_text("x", encoding="utf-8")
    import os
    import time

    stamp = time.time() - 30 * 86400
    os.utime(old, (stamp, stamp))
    fresh = root / "lake-otherbranch"
    fresh.mkdir()
    shared_template("lake", "newkey", lambda folder: (folder / "lake.duckdb").write_text("y"))
    assert not old.exists() and fresh.exists()
    shutil.rmtree(root)
