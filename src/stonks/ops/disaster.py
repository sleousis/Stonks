"""Disaster restore from an off-server snapshot (TO-01).

``deploy/backup/restore.sh`` restores a restic snapshot into a scratch
folder and then calls :func:`restore_snapshot` to bring it into the data
folder. ``deploy/backup/restore-test.sh`` does the same into a throwaway
folder and calls :func:`check_restored`. Keeping the logic here means it is
tested without Docker or restic.

A restic snapshot holds one of two layouts:

- **app backups**: ``.../backups/stonks-<id>/`` folders made by
  :mod:`stonks.ops.backup`. The newest one is restored with
  :func:`stonks.ops.restore.restore_backup`.
- **a stopped-volume copy**: ``lake.duckdb``, ``state.sqlite``,
  ``artifacts/`` and ``bars/`` straight in one folder.

Both go through the same body as every restore
(:func:`stonks.ops.restore.put_in_place`), with its checks and its safety
steps. Either way the state DB, the artifacts and the lake come back together. A
snapshot that lacks the state DB or the lake (or the artifacts while the
state lists strategies) is refused before anything is touched. Data already
in the target is moved aside to ``<name>.pre-restore-<stamp>``, never
deleted.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from stonks.core.progress import counted
from stonks.logging import get_logger
from stonks.ops.after_restore import AfterRestore
from stonks.ops.backup import _ID_RE, MANIFEST, DataPaths, backup_id_order, read_manifest
from stonks.ops.restore import (
    RestoreError,
    RestoreResult,
    RestoreSource,
    place_file,
    place_tree,
    put_in_place,
    refuse_while_engine_runs,
    restore_backup,
)
from stonks.store.lake import DuckDBLake

#: State tables whose row counts prove a restore kept the accounts, the
#: strategies and the ledger.
CHECKED_TABLES: tuple[str, ...] = ("users", "strategies", "orders")

_log = get_logger("stonks.ops.disaster")


class DisasterRestoreError(RuntimeError):
    """The snapshot cannot be restored. Nothing in the target was changed."""


@dataclass(frozen=True)
class Snapshot:
    kind: Literal["app_backup", "volume"]
    path: Path


@dataclass
class DisasterRestoreResult:
    snapshot: Snapshot
    expected: dict[str, int]
    moved_aside: list[Path] = field(default_factory=list)
    #: Sessions ended, deletions replayed and books halted.
    secured: AfterRestore = field(default_factory=AfterRestore)
    #: Things the person restoring should check.
    warnings: list[str] = field(default_factory=list)


def find_snapshot(root: str | Path) -> Snapshot:
    """The data to restore from a ``restic restore`` tree: the newest app
    backup, else the folder holding a stopped-volume copy."""
    root = Path(root)
    backups = [
        p.parent for p in root.rglob(MANIFEST) if p.parent.is_dir() and _ID_RE.match(p.parent.name)
    ]
    if backups:
        return Snapshot("app_backup", max(backups, key=lambda p: backup_id_order(p.name)))
    folders = {p.parent for name in ("state.sqlite", "lake.duckdb") for p in root.rglob(name)}
    if not folders:
        raise DisasterRestoreError(f"no Stonks data (app backup, lake or state) under {root}")
    return Snapshot("volume", min(folders, key=lambda p: (len(p.parts), str(p))))


def expected_counts(snapshot: Snapshot) -> dict[str, int]:
    """Row counts of :data:`CHECKED_TABLES` in the snapshot. Raises
    :class:`DisasterRestoreError` when it has no usable state DB."""
    if snapshot.kind == "app_backup":
        state = read_manifest(snapshot.path).get("state")
        if not state:
            raise DisasterRestoreError(f"backup {snapshot.path} has no state DB")
        counts = state.get("row_counts", {})
        missing = [t for t in CHECKED_TABLES if t not in counts]
        if missing:
            raise DisasterRestoreError(
                f"backup {snapshot.path} state DB has no {', '.join(missing)} table"
            )
        return {t: int(counts[t]) for t in CHECKED_TABLES}
    state_path = DataPaths.under(snapshot.path).state
    problem = _state_file_problem(state_path)
    if problem:
        raise DisasterRestoreError(f"snapshot {snapshot.path}: {problem}")
    counts, missing = _read_counts(state_path, CHECKED_TABLES)
    if missing:
        raise DisasterRestoreError(
            f"snapshot {snapshot.path} state DB has no {', '.join(missing)} table"
        )
    return counts


def restore_snapshot(
    root: str | Path,
    data_dir: str | Path,
    *,
    now: datetime | None = None,
    settings: Any | None = None,
) -> DisasterRestoreResult:
    """Restore the state DB, the artifacts and the lake from ``root`` into
    ``data_dir``, run migrations, and check the row counts came back.
    ``settings``: those of the install the data is for. A restore into another
    folder than theirs (the monthly test) runs beside a live engine."""
    snapshot = find_snapshot(root)
    expected = expected_counts(snapshot)
    _check_complete(snapshot, expected)
    target = DataPaths.under(data_dir)
    live = Path(settings.state.path) if settings is not None else None
    beside = live is not None and live.resolve() != target.state.resolve()
    try:
        if snapshot.kind == "app_backup":
            restored = restore_backup(
                snapshot.path,
                target,
                force=True,
                now=now,
                deletions_from=live,
                settings=settings,
                beside_live=beside,
            )
        else:
            restored = _restore_volume(snapshot.path, target, now, live, settings, beside)
    except RestoreError as exc:
        raise DisasterRestoreError(str(exc)) from exc
    moved = restored.moved_aside
    result = DisasterRestoreResult(
        snapshot=snapshot,
        expected=expected,
        moved_aside=moved,
        secured=restored.secured,
        warnings=restored.warnings,
    )
    problems = check_restored(data_dir, expected)
    if problems:
        raise DisasterRestoreError(
            "restored data failed the check (the old data is kept at "
            + ", ".join(str(p) for p in moved)
            + "): "
            + "; ".join(problems)
        )
    _log.info(
        "disaster.restore.done",
        snapshot=str(snapshot.path),
        kind=snapshot.kind,
        expected=expected,
        moved_aside=[str(p) for p in moved],
    )
    return result


def check_restored(data_dir: str | Path, expected: Mapping[str, int]) -> list[str]:
    """Problems with a restored data folder; empty when it is good. The
    state DB must exist, be non-empty and hold at least ``expected`` rows
    per table; the lake must exist; the artifacts must exist when the
    state lists strategies."""
    paths = DataPaths.under(data_dir)
    problems: list[str] = []
    problem = _state_file_problem(paths.state)
    if problem:
        problems.append(problem)
    else:
        counts, missing = _read_counts(paths.state, tuple(expected))
        problems += [f"state table {t} is missing" for t in missing]
        for table, want in expected.items():
            got = counts.get(table)
            if got is not None and got < want:
                problems.append(f"{table}: {counted(got, 'row')}, the snapshot has {want}")
        if counts.get("strategies", 0) > 0 and not _has_files(paths.artifacts):
            problems.append(f"artifacts folder {paths.artifacts} is missing or empty")
    if not paths.lake.is_file() or paths.lake.stat().st_size == 0:
        problems.append(f"lake {paths.lake} is missing or empty")
    return problems


# ---- internals ---------------------------------------------------------------


def _check_complete(snapshot: Snapshot, expected: Mapping[str, int]) -> None:
    """Refuse a snapshot that would restore only part of the data."""
    if snapshot.kind == "app_backup":
        manifest = read_manifest(snapshot.path)
        has_lake = bool(manifest.get("lake"))
        has_artifacts = bool(manifest.get("artifacts"))
    else:
        source = DataPaths.under(snapshot.path)
        has_lake = source.lake.is_file() and source.lake.stat().st_size > 0
        has_artifacts = source.artifacts.is_dir()
    if not has_lake:
        raise DisasterRestoreError(f"snapshot {snapshot.path} has no lake; nothing was changed")
    if expected.get("strategies", 0) > 0 and not has_artifacts:
        raise DisasterRestoreError(
            f"snapshot {snapshot.path} lists strategies but has no artifacts; nothing was changed"
        )


def _restore_volume(
    folder: Path,
    target: DataPaths,
    now: datetime | None,
    live: Path | None,
    settings: Any | None,
    beside_live: bool,
) -> RestoreResult:
    refuse_while_engine_runs(None if beside_live else settings, target)
    source = DataPaths.under(folder)

    def place_data(into: DataPaths) -> None:
        _place_db(source.lake, into.lake, (".wal",))
        if source.bars_root.is_dir():
            place_tree(source.bars_root, into.bars_root)
        if source.artifacts.is_dir():
            place_tree(source.artifacts, into.artifacts)

    return put_in_place(
        RestoreSource(
            path=folder,
            backup_id=folder.name,
            lake=_lake_schema(source.lake),
            state=_state_schema(source.state),
            place_data=place_data,
            place_state=lambda dst: _place_db(source.state, dst, ("-wal", "-shm")),
        ),
        target,
        force=True,
        now=now,
        deletions_from=live,
        settings=settings,
    )


def _place_db(db: Path, dst: Path, suffixes: tuple[str, ...]) -> None:
    """A stopped database with the files that hold its last writes."""
    for suffix in suffixes:
        companion = db.with_name(db.name + suffix)
        if companion.is_file():
            place_file(companion, dst.with_name(dst.name + suffix))
    place_file(db, dst)


def _lake_schema(path: Path) -> dict[str, Any]:
    """The migrations the copy holds. It has no manifest to say so."""
    try:
        with DuckDBLake(path, read_only=True) as lake:
            known = "schema_migrations" in lake.tables()
            return {"schema_versions": lake.applied_migrations() if known else []}
    except Exception as exc:
        raise DisasterRestoreError(f"the lake {path} cannot be read: {exc}") from exc


def _state_schema(path: Path) -> dict[str, Any]:
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT version FROM schema_migrations").fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise DisasterRestoreError(f"the state DB {path} cannot be read: {exc}") from exc
        rows = []
    finally:
        con.close()
    return {"schema_versions": [int(r[0]) for r in rows]}


def _state_file_problem(path: Path) -> str | None:
    if not path.is_file():
        return f"state DB {path.name} is missing ({path})"
    if path.stat().st_size == 0:
        return f"state DB {path.name} is empty ({path})"
    return None


def _read_counts(path: Path, tables: tuple[str, ...]) -> tuple[dict[str, int], list[str]]:
    """Row counts per table, read-only, and the tables that do not exist."""
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        present = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        counts = {
            t: int(con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
            for t in tables
            if t in present
        }
    except sqlite3.DatabaseError as exc:
        return {}, [f"{t} (unreadable: {exc})" for t in tables]
    finally:
        with contextlib.suppress(sqlite3.Error):
            con.close()
    return counts, [t for t in tables if t not in present]


def _has_files(folder: Path) -> bool:
    return folder.is_dir() and any(p.is_file() for p in folder.rglob("*"))
