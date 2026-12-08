"""Migrated database templates, built once per test process and copied.

Migrating an empty state DB runs every SQL migration, about 0.7 s, and a
migrated, seeded API workspace takes about 1.5 s. Thousands of tests start
from exactly that state, so each test process builds it once, with the real
``migrate()`` and the real seeding code, and every later test gets a copy:

- :func:`fast_state_migrate` makes ``SqliteState.migrate`` on a brand-new,
  empty state DB copy the migrated template in with SQLite's backup API
  (about 20 ms). Any DB that already has a table, and any test that points
  ``MIGRATIONS_DIR`` elsewhere, runs the real migrations. ``tests/conftest.py``
  installs it for every test except the migration tests themselves.
- :func:`copy_migrated_lake` copies a migrated, empty lake file.
- :func:`cached_workspace` copies a whole workspace (lake, state,
  artifacts) that a builder made once.

The copies are byte for byte what the real code wrote, so a test sees the
same schema and rows; only the migration and seeding timestamps are from
the first build in that process.
"""

from __future__ import annotations

import atexit
import shutil
import sqlite3
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import stonks.store.state as state_mod
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

_REAL_STATE_MIGRATE = SqliteState.migrate
_REAL_STATE_MIGRATIONS_DIR = state_mod.MIGRATIONS_DIR
_LOCK = threading.RLock()
_root: Path | None = None
_built: dict[str, tuple[Path, Any]] = {}


def _templates_root() -> Path:
    global _root
    if _root is None:
        _root = Path(tempfile.mkdtemp(prefix="stonks-test-templates-"))
        atexit.register(shutil.rmtree, _root, True)
    return _root


def _template(name: str, build: Callable[[Path], Any]) -> tuple[Path, Any]:
    """The folder of template ``name`` and what ``build`` returned, building
    it on first use in this process."""
    with _LOCK:
        if name not in _built:
            folder = _templates_root() / name
            if folder.exists():
                shutil.rmtree(folder)
            folder.mkdir(parents=True)
            _built[name] = (folder, build(folder))
        return _built[name]


def _build_state(folder: Path) -> None:
    db = SqliteState(folder / "state.sqlite")
    try:
        _REAL_STATE_MIGRATE(db)
    finally:
        db.close()


def _is_empty(con: sqlite3.Connection) -> bool:
    return con.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0


def fast_state_migrate(self: SqliteState) -> None:
    """``SqliteState.migrate`` that copies the migrated template into a
    brand-new DB and runs the real migrations everywhere else."""
    if state_mod.MIGRATIONS_DIR != _REAL_STATE_MIGRATIONS_DIR or not _is_empty(self.con):
        _REAL_STATE_MIGRATE(self)
        return
    folder, _ = _template("state", _build_state)
    source = sqlite3.connect(str(folder / "state.sqlite"))
    try:
        source.backup(self.con)
    finally:
        source.close()
    # The copy brings the template's journal mode; keep the connection's.
    self.con.execute("PRAGMA journal_mode=WAL")
    self.con.execute("PRAGMA foreign_keys=ON")


def _build_lake(folder: Path) -> None:
    lake = DuckDBLake(folder / "lake.duckdb")
    try:
        lake.migrate()
    finally:
        lake.close()


def copy_migrated_lake(dest: Path) -> None:
    """Put a migrated, empty lake file at ``dest`` (which must not exist)."""
    folder, _ = _template("lake", _build_lake)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(folder / "lake.duckdb", dest)


def cached_workspace[T](
    name: str,
    build: Callable[[Path], T],
    places: dict[str, Path],
) -> T:
    """Copy the workspace template ``name`` into ``places`` and return what
    ``build`` returned when it made the template.

    ``build(folder)`` writes the workspace under ``folder`` once per
    process. ``places`` maps each file or folder name inside the template to
    where the copy goes. Every destination must be absent: the caller falls
    back to building in place otherwise.
    """
    folder, result = _template(name, build)
    for relative, dest in places.items():
        source = folder / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, dest)
        elif source.exists():
            shutil.copyfile(source, dest)
    return result
