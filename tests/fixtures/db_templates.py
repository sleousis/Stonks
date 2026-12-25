"""Migrated database templates, built once and copied (performance plan
row 6).

Migrating an empty state DB runs every SQL migration, about 0.7 s, and an
empty lake about 0.3 to 0.9 s. Thousands of tests start from exactly that
state, so the real ``migrate()`` runs once per set of migration files, and
every test gets a copy:

- :func:`shared_template` keeps a template folder under the system temp
  folder, named by :func:`migrations_key`: a hash of the migration files,
  the store code that runs them and the database library versions. Every
  test worker and every later run on the same files reuses it, and a
  branch with other migrations gets its own. A folder appears only once
  it is complete (built aside, then renamed), so a worker never copies a
  half-built template.
- :func:`fast_state_migrate` makes ``SqliteState.migrate`` on a brand-new,
  empty state DB copy the migrated template in with SQLite's backup API
  (about 20 ms).
- :func:`fast_lake_migrate` makes ``DuckDBLake.migrate`` on a brand-new,
  empty lake file put the migrated template file in its place and reopen
  it (a few ms), then finish with the real ``migrate()``, which finds
  nothing left to apply.
- :func:`copy_migrated_lake` copies the migrated, empty lake file.
- :func:`cached_workspace` copies a whole workspace (lake, state,
  artifacts) that a builder made once in this process.

Any DB that already has a table, an in-memory lake, a read-only lake, and
any test that points ``MIGRATIONS_DIR`` or ``migration_files`` elsewhere run
the real migrations.
``tests/conftest.py`` installs both switches for every test except the
modules that test the migrations themselves and tests marked
``real_migrations``.

The copies are byte for byte what the real code wrote, so a test sees the
same schema and rows; only the migration timestamps are from the build.
"""

from __future__ import annotations

import atexit
import contextlib
import hashlib
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import duckdb

import stonks.store.lake as lake_mod
import stonks.store.migration_files as migration_files_mod
import stonks.store.state as state_mod
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

REAL_STATE_MIGRATE = SqliteState.migrate
REAL_LAKE_MIGRATE = DuckDBLake.migrate
_REAL_STATE_MIGRATIONS_DIR = state_mod.MIGRATIONS_DIR
_REAL_LAKE_MIGRATIONS_DIR = lake_mod.MIGRATIONS_DIR
_REAL_LAKE_MIGRATION_FILES = lake_mod.migration_files
_REAL_STATE_MIGRATION_FILES = state_mod.migration_files
_LOCK = threading.RLock()
_root: Path | None = None
_built: dict[str, tuple[Path, Any]] = {}
#: Shared templates this process already found: (kind, key) -> folder.
_shared: dict[tuple[str, str], Path] = {}
#: A shared template of another key unused this long is deleted.
_PRUNE_AFTER_SECONDS = 7 * 86400


# ---- shared templates, keyed by the migration files ---------------------------------


def migrations_key(folder: Path, *code: Path) -> str:
    """A hash of every ``*.sql`` file in ``folder`` (name and bytes), the
    ``code`` files that run them, and the DuckDB and SQLite versions."""
    digest = hashlib.sha256()
    for path in [*sorted(Path(folder).glob("*.sql")), *code]:
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    digest.update(f"duckdb {duckdb.__version__} sqlite {sqlite3.sqlite_version}".encode())
    return digest.hexdigest()[:20]


def _shared_root() -> Path:
    return Path(tempfile.gettempdir()) / "stonks-test-templates"


def shared_template(kind: str, key: str, build: Callable[[Path], object]) -> Path:
    """The folder of template ``kind`` for ``key``, built by ``build`` when
    no process made it yet. ``build`` fills an empty folder that is renamed
    into place only once it returns."""
    with _LOCK:
        known = _shared.get((kind, key))
        if known is not None and known.is_dir():
            return known
        root = _shared_root()
        final = root / f"{kind}-{key}"
        if final.is_dir():
            with contextlib.suppress(OSError):  # in use: keep it from the prune
                os.utime(final)
        else:
            root.mkdir(parents=True, exist_ok=True)
            work = root / f".build-{kind}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
            work.mkdir()
            try:
                build(work)
                with contextlib.suppress(OSError):  # another worker won the race
                    os.rename(work, final)
            finally:
                shutil.rmtree(work, ignore_errors=True)
            _prune(root, keep=final)
        _shared[(kind, key)] = final
        return final


def _prune(root: Path, *, keep: Path) -> None:
    """Delete templates (and dead builds) nobody touched for a week."""
    cutoff = time.time() - _PRUNE_AFTER_SECONDS
    for folder in root.iterdir():
        if folder == keep or not folder.is_dir():
            continue
        with contextlib.suppress(OSError):
            if folder.stat().st_mtime < cutoff:
                shutil.rmtree(folder, ignore_errors=True)


def _lake_key() -> str:
    return migrations_key(
        _REAL_LAKE_MIGRATIONS_DIR, Path(lake_mod.__file__), Path(migration_files_mod.__file__)
    )


def _state_key() -> str:
    return migrations_key(
        _REAL_STATE_MIGRATIONS_DIR, Path(state_mod.__file__), Path(migration_files_mod.__file__)
    )


def _build_state(folder: Path) -> None:
    db = SqliteState(folder / "state.sqlite")
    try:
        REAL_STATE_MIGRATE(db)
        # One file and no -wal or -shm, so readers in other processes never
        # write next to it.
        db.con.execute("PRAGMA journal_mode=DELETE")
    finally:
        db.close()


def _build_lake(folder: Path) -> None:
    lake = DuckDBLake(folder / "lake.duckdb")
    try:
        REAL_LAKE_MIGRATE(lake)
        lake.con.execute("CHECKPOINT")
    finally:
        lake.close()


def _state_template() -> Path:
    return shared_template("state", _state_key(), _build_state) / "state.sqlite"


def _lake_template() -> Path:
    return shared_template("lake", _lake_key(), _build_lake) / "lake.duckdb"


# ---- the switches ---------------------------------------------------------------------


def _is_empty(con: sqlite3.Connection) -> bool:
    return con.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0


def fast_state_migrate(self: SqliteState) -> None:
    """``SqliteState.migrate`` that copies the migrated template into a
    brand-new DB and runs the real migrations everywhere else."""
    if (
        state_mod.MIGRATIONS_DIR != _REAL_STATE_MIGRATIONS_DIR
        or state_mod.migration_files is not _REAL_STATE_MIGRATION_FILES
        or not _is_empty(self.con)
    ):
        REAL_STATE_MIGRATE(self)
        return
    source = sqlite3.connect(_state_template().as_uri() + "?mode=ro", uri=True)
    try:
        source.backup(self.con)
    finally:
        source.close()
    # The copy brings the template's journal mode; keep the connection's.
    self.con.execute("PRAGMA journal_mode=WAL")
    self.con.execute("PRAGMA foreign_keys=ON")


def _lake_is_empty(lake: DuckDBLake) -> bool:
    row = lake.con.execute(
        "SELECT (SELECT count(*) FROM duckdb_tables() WHERE database_name = current_database())"
        " + (SELECT count(*) FROM duckdb_views()"
        "    WHERE database_name = current_database() AND NOT internal)"
    ).fetchone()
    return row is not None and row[0] == 0


def fast_lake_migrate(self: DuckDBLake) -> None:
    """``DuckDBLake.migrate`` that puts the migrated template in place of a
    brand-new lake file and runs the real migrations everywhere else."""
    path = self._path
    if (
        lake_mod.MIGRATIONS_DIR != _REAL_LAKE_MIGRATIONS_DIR
        or lake_mod.migration_files is not _REAL_LAKE_MIGRATION_FILES
        or self.read_only
        or str(path) == ":memory:"
        or not _lake_is_empty(self)
    ):
        REAL_LAKE_MIGRATE(self)
        return
    template = _lake_template()
    requested = self._requested_bar_backend
    self.close()
    path.with_name(path.name + ".wal").unlink(missing_ok=True)
    shutil.copyfile(template, path)
    DuckDBLake.__init__(self, path, bar_backend=requested)
    REAL_LAKE_MIGRATE(self)  # nothing to apply: the bar store and its index


def copy_migrated_lake(dest: Path) -> None:
    """Put a migrated, empty lake file at ``dest`` (which must not exist)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_lake_template(), dest)


# ---- workspaces, built once per process -----------------------------------------------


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
