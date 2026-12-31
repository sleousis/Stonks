"""Restore a backup made by :mod:`stonks.ops.backup` (roadmap 12.4).

The restore:

1. verifies the backup (checksums, row counts) and refuses a bad one;
2. refuses a backup whose schema is newer than this code's migrations;
3. refuses a target that already holds data (lake file, Parquet bars,
   state DB and its WAL files, a non-empty artifacts dir) unless
   ``force``; with ``force`` that data is moved aside to
   ``<name>.pre-restore-<timestamp>``, never deleted;
4. copies each store in under a temporary name, the lake, the bars and the
   artifacts first and the state DB last, and renames it into place;
5. runs both stores' migrations, so an older backup comes up on the
   current schema.
6. makes the restored state safe to start on, before it gets its live name
   (:func:`stonks.ops.after_restore.secure_restored_state`): every session
   ends, account deletions and token revocations recorded in the state it
   replaces are replayed, each person is told which API tokens still work,
   and every book at a broker is halted until a reconcile passes.
   ``deletions_from`` names that state DB for a restore into a new folder.
   With ``force`` the state moved aside is read.

:func:`put_in_place` does steps 2 to 6 for every restore, also the disaster
restore of :mod:`stonks.ops.disaster`. While it works,
``restore-in-progress.json`` lies beside the state DB
(:mod:`stonks.ops.restore_marker`). A restore that was cut off leaves it
there: Stonks does not start on that folder, and :func:`undo_restore` or the
next restore with ``force`` first puts the old data back. So the deletions
are always read from the data people really used last.

A restore never rewrites a lake row: ``known_at`` and every ``_versions``
row come back exactly as they were backed up (P12, REQ-OPS-BAK-19). It adds
one row that says the lake was restored (``store/restore_marks.py``), which
later lab runs and ticks record (REQ-DATA-GOV-7).

Stop every Stonks process (server, scheduler, CLI) before restoring: the
restore replaces files underneath them. A restore refuses to start while
the intraday engine runs, on the live data or on the target
(REQ-ADV-PROC-11): its ledger and runs would change under it.

The backup copies the whole state DB and lake, so the engine's state
(``engine_runs``, ``engine_status``, ``engine_events``, the orders and
fills) and the option tables come back with it. :data:`ENGINE_TABLES` and
:data:`OPTION_TABLES` name them for the checks.
"""

from __future__ import annotations

import contextlib
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from stonks.logging import get_logger
from stonks.ops import restore_marker
from stonks.ops.after_restore import AfterRestore, secure_restored_state
from stonks.ops.backup import (
    ARTIFACTS,
    LAKE_BARS,
    LAKE_FILE,
    STATE_FILE,
    DataPaths,
    copy_gap,
    read_manifest,
    verify_backup,
)
from stonks.ops.one_at_a_time import OperationBusyError, exclusive
from stonks.ops.restore_marker import UnfinishedRestore, unfinished_restore
from stonks.store import lake as lake_module
from stonks.store import state as state_module
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

_log = get_logger("stonks.ops.restore")


#: The engine's state in the state DB. A backup carries them all.
ENGINE_TABLES: tuple[str, ...] = ("engine_runs", "engine_status", "engine_events")
#: Option research tables in the lake, and live option events in state.
OPTION_TABLES: dict[str, tuple[str, ...]] = {
    "lake": ("option_contracts", "option_quotes"),
    "state": (
        "option_approvals",
        "option_events",
        "option_strategy_runs",
        "option_strategy_days",
        "option_strategy_combos",
        "option_backtests",
        "option_documents",
    ),
}


class RestoreError(RuntimeError):
    """The restore was refused or failed; the target is left as it was
    unless the message says otherwise."""


class RestoreBusyError(RestoreError, OperationBusyError):
    """Another backup or restore runs in the backups folder
    (REQ-OPS-BAK-22). ``running`` names it."""


#: A restore warns when the state DB and the lake of a backup were copied
#: further apart than this (REQ-OPS-BAK-24).
COPY_GAP_WARN_SECONDS = 5 * 60


def copy_gap_warning(manifest: dict[str, Any]) -> str | None:
    """The warning a restore gives when the backup's two stores were
    copied more than :data:`COPY_GAP_WARN_SECONDS` apart, else ``None``."""
    gap = copy_gap(manifest)
    if gap is None or gap <= COPY_GAP_WARN_SECONDS:
        return None
    minutes = gap / 60
    return (
        f"the state DB and the lake in this backup were copied {minutes:.0f} minutes apart, "
        "so orders and runs in the state may point at bars the lake does not have yet. "
        "Check the latest orders against their bars after the restore."
    )


@dataclass
class RestoreResult:
    backup: Path
    target: DataPaths
    moved_aside: list[Path] = field(default_factory=list)
    lake_migrations_applied: list[int] = field(default_factory=list)
    state_migrations_applied: list[int] = field(default_factory=list)
    #: Sessions ended, deletions replayed and books halted.
    secured: AfterRestore = field(default_factory=AfterRestore)
    #: Things the person restoring should check (REQ-OPS-BAK-24).
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RestoreSource:
    """What a restore brings back, and how each part is copied in."""

    path: Path
    #: Named in the halts, the notices and the lake's mark.
    backup_id: str
    #: The newest-schema facts of each store, ``None`` when it holds none.
    lake: dict[str, Any] | None
    state: dict[str, Any] | None
    #: Copies the lake, the bars and the artifacts into the target.
    place_data: Callable[[DataPaths], None]
    #: Copies the state DB to the path it is given.
    place_state: Callable[[Path], None]
    #: When the copy was taken, ``None`` when it does not say.
    taken_at: datetime | None = None


def restore_backup(
    backup: str | Path,
    target: DataPaths,
    *,
    force: bool = False,
    now: datetime | None = None,
    deletions_from: Path | None = None,
    settings: Any | None = None,
    keep_purged_chats: bool = False,
    beside_live: bool = False,
) -> RestoreResult:
    """``beside_live``: a throwaway restore while Stonks runs. Only an engine
    on the target itself refuses it."""
    backup = Path(backup)
    refuse_while_engine_runs(None if beside_live else settings, target)
    with exclusive(backup.parent, "restore", backup.name, busy=RestoreBusyError, now=now):
        return _restore(backup, target, force, now, deletions_from, settings, keep_purged_chats)


def _restore(
    backup: Path,
    target: DataPaths,
    force: bool,
    now: datetime | None,
    deletions_from: Path | None,
    settings: Any | None,
    keep_purged_chats: bool,
) -> RestoreResult:
    report = verify_backup(backup)
    if not report.ok:
        raise RestoreError("backup failed verification: " + "; ".join(report.problems[:5]))
    manifest = read_manifest(backup)
    source = RestoreSource(
        path=backup,
        backup_id=backup.name,
        lake=manifest.get("lake"),
        state=manifest.get("state"),
        place_data=lambda into: _place_data(backup, manifest, into),
        place_state=lambda dst: _place_state(backup, manifest, dst),
        taken_at=_taken_at(manifest),
    )
    result = put_in_place(
        source,
        target,
        force=force,
        now=now,
        deletions_from=deletions_from,
        settings=settings,
        keep_purged_chats=keep_purged_chats,
        locked=backup.parent,
    )
    warning = copy_gap_warning(manifest)
    if warning:
        result.warnings.append(warning)
        _log.warning("restore.copy_gap", backup=str(backup), gap_seconds=copy_gap(manifest))
    return result


def put_in_place(
    source: RestoreSource,
    target: DataPaths,
    *,
    force: bool = False,
    now: datetime | None = None,
    deletions_from: Path | None = None,
    settings: Any | None = None,
    keep_purged_chats: bool = False,
    locked: Path | None = None,
) -> RestoreResult:
    """The body of every restore: refuse a newer schema and an occupied
    target, move the old data aside, copy ``source`` in, migrate it and make
    the state safe before it is the live one. ``locked``: the folder whose
    :func:`exclusive` lock the caller holds already."""
    _check_schema("lake", source.lake, lake_module.MIGRATIONS_DIR)
    _check_schema("state", source.state, state_module.MIGRATIONS_DIR)
    with _alone_in(target, source.backup_id, now=now, locked=locked):
        unfinished = unfinished_restore(target.state)
        if unfinished is not None:
            if not force:
                raise RestoreError(unfinished.sentence())
            _undo(unfinished)
        return _put_in_place(
            source, target, force, now, deletions_from, settings, keep_purged_chats
        )


def _put_in_place(
    source: RestoreSource,
    target: DataPaths,
    force: bool,
    now: datetime | None,
    deletions_from: Path | None,
    settings: Any | None,
    keep_purged_chats: bool,
) -> RestoreResult:
    occupied = occupied_paths(target)
    if occupied and not force:
        raise RestoreError(
            "the target is not empty: "
            + ", ".join(str(p) for p in occupied)
            + ". Restore into an empty data dir, or pass --force to move this data aside."
        )
    stamped = (now or datetime.now(UTC)).astimezone(UTC)
    moved = _aside_names(occupied, target, stamped.strftime("%Y%m%dT%H%M%SZ"))
    result = RestoreResult(backup=source.path, target=target)
    try:
        restore_marker.begin(target, source.backup_id, moved, stamped)
    except OSError as exc:
        raise RestoreError(f"nothing was changed: the restore cannot start: {exc}") from exc
    try:
        for path, aside in moved:
            path.rename(aside)
        _remove(_leftovers(target))
        source.place_data(target)
        with DuckDBLake(target.lake) as lake:
            before = set(lake.applied_migrations()) if source.lake else set()
            lake.migrate()
            result.lake_migrations_applied = sorted(set(lake.applied_migrations()) - before)
            if source.lake:
                lake.record_restore(
                    source.backup_id, restored_at=stamped, backup_at=source.taken_at
                )
        # The state DB comes last, and is safe before it has its live name.
        staged = _staged(target.state)
        source.place_state(staged)
        with SqliteState(staged) as state:
            before = set(state.applied_migrations())
            state.migrate()
            result.state_migrations_applied = sorted(set(state.applied_migrations()) - before)
            result.secured = secure_restored_state(
                state,
                backup_id=source.backup_id,
                deletions_from=_deletions_source(target, moved, deletions_from),
                settings=settings,
                data_dir=target.lake.parent,
                now=now,
                backup_at=source.taken_at,
                keep_purged_chats=keep_purged_chats,
            )
            # Everything into the one file: only that one gets the live name.
            state.sql("PRAGMA wal_checkpoint(TRUNCATE)")
        os.replace(staged, target.state)
    except Exception as exc:
        problems = _put_back(target, moved)
        if problems:
            raise RestoreError(
                f"restore failed: {exc}. The old data could not all be put back"
                f" ({'; '.join(problems)}). Stonks does not start on {target.state.parent}"
                " until this works: stonks backup undo-restore"
            ) from exc
        raise RestoreError(f"restore failed and was rolled back: {exc}") from exc
    except KeyboardInterrupt:  # Ctrl+C: the data from before comes back too
        _put_back(target, moved)
        raise
    _remove(_leftovers(target))
    restore_marker.finish(target.state)
    result.moved_aside = [aside for _, aside in moved]
    _log.info(
        "restore.done",
        backup=str(source.path),
        moved_aside=[str(p) for p in result.moved_aside],
        lake_migrations=result.lake_migrations_applied,
        state_migrations=result.state_migrations_applied,
        sessions_ended=result.secured.sessions_ended,
        deletions_replayed=len(result.secured.deletions_replayed),
        halted=[h.portfolio_id for h in result.secured.halted],
    )
    return result


def undo_restore(target: DataPaths, *, settings: Any | None = None) -> UnfinishedRestore:
    """Put back the data a restore that did not finish had moved aside, and
    remove what it had copied. Raises :class:`RestoreError` when there is
    none, when one still runs, or when a file cannot be moved. It can be run
    again."""
    refuse_while_engine_runs(settings, target)
    none = RestoreError(f"there is no unfinished restore in {target.state.parent}")
    if unfinished_restore(target.state) is None:
        raise none
    with _alone_in(target, "undo"):
        unfinished = unfinished_restore(target.state)
        if unfinished is None:  # it finished while this waited to look
            raise none
        _undo(unfinished)
    return unfinished


def _undo(unfinished: UnfinishedRestore) -> None:
    if unfinished.target is None:
        raise RestoreError(unfinished.sentence())
    problems = _put_back(unfinished.target, unfinished.moved)
    if problems:
        raise RestoreError(
            "the data from before the unfinished restore could not all be put back: "
            + "; ".join(problems)
        )
    _log.warning(
        "restore.undone",
        backup_id=unfinished.backup_id,
        put_back=[str(original) for original, _ in unfinished.moved],
    )


def _alone_in(
    target: DataPaths, ident: str, *, now: datetime | None = None, locked: Path | None = None
) -> contextlib.AbstractContextManager[None]:
    """One restore at a time into ``target``, from whatever backups folder."""
    folder = target.state.parent
    if locked is not None and locked.resolve() == folder.resolve():
        return contextlib.nullcontext()
    return exclusive(folder, "restore", ident, busy=RestoreBusyError, now=now)


def _taken_at(manifest: dict[str, Any]) -> datetime | None:
    """When the backup was taken, ``None`` when its manifest does not say."""
    try:
        at = datetime.fromisoformat(str(manifest.get("created_at")))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def engine_running(settings: Any | None, target: DataPaths) -> list[Path]:
    """Control folders whose engine holds its lock now: the live one from
    ``settings`` and the target's own (``engine`` beside its state DB)."""
    from stonks.engine.control import EngineControl
    from stonks.engine.settings import control_dir_for

    folders: list[Path] = [Path(target.state).parent / "engine"]
    if settings is not None:
        folders.insert(0, control_dir_for(settings.engine, settings.state.path))
    running: list[Path] = []
    for folder in dict.fromkeys(f.resolve() for f in folders):
        try:
            if EngineControl(folder).running():
                running.append(folder)
        except OSError as exc:  # unreadable: refuse rather than guess
            _log.warning("restore.engine_check_failed", folder=str(folder), error=str(exc))
            running.append(folder)
    return running


def refuse_while_engine_runs(settings: Any | None, target: DataPaths) -> None:
    running = engine_running(settings, target)
    if running:
        raise RestoreError(
            "the intraday engine runs ("
            + ", ".join(str(p) for p in running)
            + "). Stop it first: python -m stonks.engine stop, or Stop engine in the console."
        )


def _deletions_source(
    target: DataPaths, moved: list[tuple[Path, Path]], given: Path | None
) -> Path | None:
    """The state DB whose deletions are replayed: the one moved aside,
    else ``given`` unless it is the restored file itself."""
    for original, aside in moved:
        if original == target.state:
            return aside
    if given is not None and Path(given).resolve() != target.state.resolve():
        return Path(given)
    return None


def occupied_paths(target: DataPaths) -> list[Path]:
    """Existing data a restore into ``target`` would replace."""
    candidates = [
        target.lake,
        target.lake.with_name(target.lake.name + ".wal"),
        target.bars_root,
        target.state,
        target.state.with_name(target.state.name + "-wal"),
        target.state.with_name(target.state.name + "-shm"),
    ]
    out = [p for p in candidates if p.exists()]
    if (target.artifacts.is_dir() and any(target.artifacts.iterdir())) or (
        target.artifacts.exists() and not target.artifacts.is_dir()
    ):
        out.append(target.artifacts)
    return out


def _aside_names(paths: list[Path], target: DataPaths, stamp: str) -> list[tuple[Path, Path]]:
    """Each path with the name it is moved to. No name is taken yet: an aside
    that exists is how :func:`_put_back` knows its original was moved."""
    tries = 1
    while True:
        mark = stamp if tries == 1 else f"{stamp}-{tries}"
        pairs = [(path, _aside_name(path, target, mark)) for path in paths]
        if not any(aside.exists() for _, aside in pairs):
            return pairs
        tries += 1


def _aside_name(path: Path, target: DataPaths, stamp: str) -> Path:
    """``<name>.pre-restore-<stamp>``, keeping a database's WAL companions
    paired with it (SQLite looks for ``<db>-wal``, DuckDB for ``<db>.wal``),
    so the set-aside copy still opens with its uncheckpointed writes."""
    for db in (target.state, target.lake):
        if path != db and path.name.startswith(db.name) and path.parent == db.parent:
            suffix = path.name[len(db.name) :]
            return path.with_name(f"{db.name}.pre-restore-{stamp}{suffix}")
    return path.with_name(f"{path.name}.pre-restore-{stamp}")


def _check_schema(name: str, facts: dict | None, migrations_dir: Path) -> None:
    if not facts or not facts.get("schema_versions"):
        return
    known = max(int(p.stem.split("_", 1)[0]) for p in migrations_dir.glob("*.sql"))
    newest = max(facts["schema_versions"])
    if newest > known:
        raise RestoreError(
            f"the backup's {name} schema (migration {newest}) is newer than this code "
            f"(migration {known}); restore with the version of Stonks that made it"
        )


def _place_data(backup: Path, manifest: dict, target: DataPaths) -> None:
    if manifest.get("lake"):
        place_file(backup / LAKE_FILE, target.lake)
        if (backup / LAKE_BARS).is_dir():
            place_tree(backup / LAKE_BARS, target.bars_root)
    if manifest.get("artifacts"):
        place_tree(backup / ARTIFACTS, target.artifacts)


def _place_state(backup: Path, manifest: dict, dst: Path) -> None:
    if manifest.get("state"):
        place_file(backup / STATE_FILE, dst)


def _put_back(target: DataPaths, moved: list[tuple[Path, Path]]) -> list[str]:
    """Undo a restore that failed or was cut off: remove what it copied in,
    move the old data back, then drop the marker. A path of ``moved`` whose
    aside does not exist was not moved (or is back already) and is left
    alone, so this can run again after it was cut off itself. So are the WAL
    files of such a database: they hold its last writes, also when they came
    after the restore looked. Returns what went wrong, and then the marker
    stays."""
    original = {_same(path) for path, aside in moved if not aside.exists()}
    for db, suffixes in ((target.lake, (".wal",)), (target.state, ("-wal", "-shm"))):
        if _same(db) in original:
            original |= {_same(db.with_name(db.name + suffix)) for suffix in suffixes}
    copied = [p for p in occupied_paths(target) if _same(p) not in original]
    problems = _remove([*copied, *_leftovers(target)])
    for path, aside in reversed(moved):
        if not aside.exists():
            continue
        try:
            if path.is_dir() and not any(path.iterdir()):
                path.rmdir()
            if path.exists():
                raise FileExistsError(f"{path} is still there")
            aside.rename(path)
        except OSError as exc:
            problems.append(f"{aside.name}: {exc}")
    if not problems:
        restore_marker.finish(target.state)
    return problems


def _same(path: Path) -> str:
    return os.path.normcase(os.path.realpath(path))


def _remove(paths: list[Path]) -> list[str]:
    problems = []
    for path in paths:
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        except OSError as exc:
            problems.append(f"{path.name}: {exc}")
    return problems


def _staged(path: Path) -> Path:
    return path.with_name(path.name + ".restoring")


def _leftovers(target: DataPaths) -> list[Path]:
    """The temporary names of a restore, with the WAL files of a staged DB."""
    paths = (target.lake, target.bars_root, target.state, target.artifacts)
    return [
        p
        for path in paths
        if path.parent.is_dir()
        for p in path.parent.iterdir()
        if p.name.startswith(_staged(path).name)
    ]


def place_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = _staged(dst)
    shutil.copyfile(src, tmp)
    os.replace(tmp, dst)


def place_tree(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = _staged(dst)
    if tmp.exists():
        shutil.rmtree(tmp)
    # Plain copies, not hard links: the restored store must not share
    # files with the backup it came from.
    shutil.copytree(src, tmp)
    if dst.exists():
        # Only an empty artifacts dir can be here (anything else was
        # refused or moved aside above).
        dst.rmdir()
    tmp.rename(dst)
