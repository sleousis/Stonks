"""Consistent backups of the lake, the state DB and the artifacts dir
(roadmap 12.4).

A backup is one folder, ``stonks-<UTC timestamp>Z``::

    manifest.json            what is inside: sizes, SHA-256s, schema versions,
                             row counts, git sha, stonks version
    state/state.sqlite       SQLite online-backup API copy (one consistent
                             snapshot even while the tick writes)
    lake/lake.duckdb         ``COPY FROM DATABASE`` of the lake: one statement,
                             so one transaction snapshot even under writes
    lake/bars/...            Parquet bar store only: partitions hard-linked
                             (copied across file systems). Writers never
                             modify a partition in place (they ``os.replace``
                             it) and each series is taken under its writer
                             lock, so every file is whole and every series
                             is from one moment.
    lake/bars.index.tsv.gz   the bar files by path and size (the manifest
                             lists this index with its SHA-256, not the
                             millions of bar files)
    artifacts/...            copy of the registry's artifact bundles

It is built as ``<id>.partial`` and renamed when complete, so a crash never
leaves something that looks like a backup. A failed or cancelled backup and
a pruned one are renamed ``<id>.deleting`` first and removed on a background
thread, so nobody waits for it (REQ-OPS-CD-18); the next run goes on with
any ``.deleting`` folder left behind.

A big Parquet store holds millions of small files (4.3 million on
2026-12-07, when hashing them and counting their rows kept a backup running
for over ten hours). Bar files are therefore never read: the index records
each one's size, verify compares sizes in one directory walk, and the bar
row count is left out of the manifest. Every loop calls ``cancel`` (a job's
``check_cancelled``) and reports progress through :mod:`stonks.core.progress`
(P49).

Linking them took most of an hour too, so a backup reuses links that are
still right. The bars of the last pruned backup stay as ``bars.spare``; the
next backup takes that folder, compares it with the live store and links only
the series written since (:mod:`stonks.store.bars_mirror`). The result is the
same complete folder, and it stands alone: no backup needs another one.
:func:`prepare_backup` brings the spare up to date, or makes it, beside the
running app, so the backup a deploy takes while the app is drained is short.

The three stores are
snapshotted one after the other, not atomically together; they are not
transactionally coupled in normal operation either.

DuckDB lets one process hold a lake for writing. A backup from another
process opens the lake read-only and fails with :class:`BackupError` while
a writer (``stonks serve``) holds it; the in-process path (``lake=``, for
a scheduled job inside the server) copies through the open lake instead.

Where backups end up is a :class:`BackupTarget`: the local file system
today; off-server targets (restic, S3; roadmap 14.5) implement the same
four methods.
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Callable, Collection, Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

import duckdb

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.progress import counted
from stonks.core.progress import step as progress_step
from stonks.logging import get_logger
from stonks.ops import disk
from stonks.ops.config import BackupRetention
from stonks.ops.one_at_a_time import OperationBusyError, exclusive
from stonks.store.bars import ParquetBarStore, is_damaged
from stonks.store.bars_mirror import BarFile, MirrorResult, mirror_partitions
from stonks.store.duck import connect_memory
from stonks.store.filelock import FileLock
from stonks.store.lake import DuckDBLake
from stonks.store.queries import fetch_scalar

FORMAT_VERSION = 1
MANIFEST = "manifest.json"
PARTIAL_SUFFIX = ".partial"
DELETING_SUFFIX = ".deleting"
STATE_FILE = "state/state.sqlite"
LAKE_FILE = "lake/lake.duckdb"
LAKE_BARS = "lake/bars"
BARS_INDEX = "lake/bars.index.tsv.gz"
ARTIFACTS = "artifacts"
#: The links of a pruned backup, kept for the next one to start from.
SPARE_BARS = "bars.spare"
#: Held by the one backup, or preparation, that works in the folder.
WORK_LOCK = ".backup.lock"
_ID_RE = re.compile(r"^stonks-\d{8}T\d{6}Z(-\d+)?$")


def backup_id_order(backup_id: str) -> tuple[str, int]:
    """Sort key of a backup id: its timestamp, then its same-second counter
    as a number (by name ``-10`` would sort before ``-9``)."""
    stamp, _, counter = backup_id.partition("Z-")
    return (stamp.rstrip("Z"), int(counter) if counter.isdigit() else 0)


_CHUNK = 1 << 20
#: Bar series linked or listed at once (file-system bound, so threads).
_LINK_WORKERS = min(8, os.cpu_count() or 1)
#: Series folders one thread lists per task while the bar files are checked.
_WALK_CHUNK = 32
#: Bar files between two progress updates of a walk.
_PROGRESS_EVERY = 5000
#: About how many bar files verify opens (:func:`_damaged_bars`).
_BAR_SAMPLE = 500
#: Bar problems verify lists before it only counts the rest.
_MAX_BAR_PROBLEMS = 50

#: A cancel checkpoint: returns, or raises to stop (``JobContext.check_cancelled``).
Cancel = Callable[[], None]

_log = get_logger("stonks.ops.backup")


class BackupError(RuntimeError):
    """A backup could not be taken, stored or found."""


class BackupBusyError(BackupError, OperationBusyError):
    """Another backup or restore runs in the backups folder
    (REQ-OPS-BAK-22). ``running`` names it."""


@dataclass(frozen=True)
class DataPaths:
    """Where one Stonks install keeps its data."""

    lake: Path
    state: Path
    artifacts: Path

    @property
    def bars_root(self) -> Path:
        """The Parquet bar store's folder (``DuckDBLake.bars_root``)."""
        return self.lake.parent / "bars"

    @classmethod
    def under(cls, data_dir: str | Path) -> DataPaths:
        """The default layout inside one folder (``STONKS_DATA_DIR``)."""
        base = Path(data_dir)
        return cls(base / "lake.duckdb", base / "state.sqlite", base / "artifacts")

    @classmethod
    def from_settings(cls, settings: Any) -> DataPaths:
        return cls(
            lake=Path(settings.lake.path),
            state=Path(settings.state.path),
            artifacts=Path(settings.registry.artifacts_dir),
        )


@dataclass(frozen=True)
class BackupRef:
    id: str
    created_at: datetime


@dataclass
class VerifyReport:
    backup: Path
    problems: list[str] = field(default_factory=list)
    #: Bar files (of the ones looked at) whose content cannot be decoded. The
    #: live store holds the same file, so refusing the whole backup, or a
    #: restore from it, over one of them would only lose more.
    damaged_bars: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """The backup is complete and what was written: it can be stored,
        sent and restored."""
        return not self.problems

    @property
    def findings(self) -> list[str]:
        """Everything a person who asks for a check should read."""
        return [*self.problems, *(f"{f}: damaged, its bars are lost" for f in self.damaged_bars)]


# ---- targets ---------------------------------------------------------------------


class BackupTarget(ABC):
    """Where finished backups are kept. ``list`` returns newest first."""

    @abstractmethod
    def put(self, local: Path) -> BackupRef: ...

    @abstractmethod
    def list(self) -> list[BackupRef]: ...

    @abstractmethod
    def fetch(self, backup_id: str, workdir: Path | None = None) -> Path:
        """A local folder holding the backup (downloaded into ``workdir``
        by remote targets)."""

    @abstractmethod
    def delete(self, backup_id: str, *, cancel: Cancel | None = None) -> None: ...

    def retire(self, backup_id: str, *, cancel: Cancel | None = None) -> bool:
        """Take a pruned backup out of the listing; whether that worked. A
        target may finish the removal later, so that nobody waits for it."""
        self.delete(backup_id, cancel=cancel)
        return True

    def staging_dir(self) -> Path | None:
        """Where :func:`run_backup` should build a backup before ``put``
        (the same file system makes ``put`` a rename and lets Parquet bars
        be hard-linked); ``None`` for a temporary folder."""
        return None


class LocalFilesystemTarget(BackupTarget):
    """Backups as folders under ``root``."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def staging_dir(self) -> Path:
        return self.root

    def put(self, local: Path) -> BackupRef:
        local = Path(local)
        manifest = read_manifest(local)
        dest = self.root / local.name
        if local.resolve() != dest.resolve():
            if dest.exists():
                raise BackupError(f"backup {dest} already exists")
            self.root.mkdir(parents=True, exist_ok=True)
            shutil.move(str(local), str(dest))
        return _ref(manifest)

    def list(self) -> list[BackupRef]:
        if not self.root.is_dir():
            return []
        refs = []
        for path in self.root.iterdir():
            if not path.is_dir() or not _ID_RE.match(path.name):
                continue
            try:
                refs.append(_ref(read_manifest(path)))
            except BackupError:
                continue
        return sorted(refs, key=lambda r: (r.created_at, r.id), reverse=True)

    def fetch(self, backup_id: str, workdir: Path | None = None) -> Path:
        path = self._path(backup_id)
        if not (path / MANIFEST).is_file():
            raise BackupError(f"no backup {backup_id!r} under {self.root}")
        return path

    def delete(self, backup_id: str, *, cancel: Cancel | None = None) -> None:
        """Rename the backup out of the listing (one step), then remove it.
        A cancel stops the removal; :func:`sweep_deleted` finishes it."""
        path = self._path(backup_id)
        gone = self.root / f"{backup_id}{DELETING_SUFFIX}"
        if gone.exists():
            _remove_tree(gone, cancel)
        path.rename(gone)
        _remove_tree(gone, cancel)

    def retire(self, backup_id: str, *, cancel: Cancel | None = None) -> bool:
        """Rename the backup out of the listing, keep its bar links as the
        spare when there is none, and remove the rest in the background. One
        that cannot be renamed now (a file in it is open) stays whole, and
        the next run prunes it."""
        try:
            gone = _set_aside(self._path(backup_id))
        except OSError as exc:
            _log.warning("backup.prune_put_off", backup_id=backup_id, error=str(exc))
            return False
        _keep_spare(gone, self.root / SPARE_BARS)
        _remove_later(gone)
        return True

    def _path(self, backup_id: str) -> Path:
        if not _ID_RE.match(backup_id):
            raise BackupError(f"not a backup id: {backup_id!r}")
        return self.root / backup_id


# ---- create ----------------------------------------------------------------------


def create_backup(
    paths: DataPaths,
    dest_root: str | Path,
    *,
    lake: DuckDBLake | None = None,
    now: datetime | None = None,
    cancel: Cancel | None = None,
    spare: Path | None = None,
    backup_id: str | None = None,
) -> Path:
    """Snapshot ``paths`` into a new folder under ``dest_root`` and return
    it. Pass the process's open ``lake`` when it holds the lake for
    writing; otherwise the lake is opened read-only (and a writer in
    another process makes this raise :class:`BackupError`). Missing
    stores are skipped and recorded as ``null`` in the manifest.
    ``cancel`` is called between steps and inside every per-file loop; what
    it raises stops the backup and discards the half-made folder. ``spare``
    names a folder of bar links to start from, if it is there: it is moved
    into the backup. A stopped backup leaves its links there for the next."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    dest_root = Path(dest_root)
    if not dest_root.exists():
        dest_root.mkdir(parents=True)
        _owner_only(dest_root, 0o700)
    backup_id = backup_id or _new_id(dest_root, now)
    staging = dest_root / f"{backup_id}{PARTIAL_SUFFIX}"
    staging.mkdir(mode=0o700)
    _owner_only(staging, 0o700)
    log = _log.bind(backup_id=backup_id)
    check = cancel or _no_cancel
    copied_at: dict[str, str | None] = {"state": None, "lake": None}
    try:
        state = None
        if paths.state.exists():
            with progress_step("state", "Copying the state DB"):
                copied_at["state"] = _clock_now().isoformat()
                state = _backup_state(paths.state, staging / STATE_FILE)
        check()
        lake_facts = None
        if lake is not None or paths.lake.exists():
            with progress_step("lake", "Copying the lake"):
                copied_at["lake"] = _clock_now().isoformat()
                lake_facts = _backup_lake(paths, staging, lake, check, spare)
        check()
        artifacts = None
        if paths.artifacts.is_dir():
            with progress_step("artifacts", "Copying the artifacts"):
                shutil.copytree(
                    paths.artifacts, staging / ARTIFACTS, ignore=shutil.ignore_patterns("*.tmp")
                )
            artifacts = {
                "files": sum(1 for p in (staging / ARTIFACTS).rglob("*") if p.is_file()),
                "unreadable_json": _settle_json(paths.artifacts, staging / ARTIFACTS),
            }
            if artifacts["unreadable_json"]:
                log.warning("backup.artifacts.unreadable_json", files=artifacts["unreadable_json"])
        check()
        with progress_step("manifest", "Writing the manifest"):
            files = _file_entries(staging, cancel=check)
            _restrict_tree(staging, check)
        manifest = {
            "format": FORMAT_VERSION,
            "id": backup_id,
            "created_at": now.isoformat(),
            # When each store was copied: the two are taken one after the
            # other, and a restore warns when they lie far apart (REQ-OPS-BAK-24).
            "copied_at": copied_at,
            "stonks_version": _stonks_version(),
            "git_sha": _git_sha(),
            "host": platform.node(),
            "sources": {
                "lake": str(paths.lake),
                "state": str(paths.state),
                "artifacts": str(paths.artifacts),
            },
            "state": state,
            "lake": lake_facts,
            "artifacts": artifacts,
            "files": files,
        }
        (staging / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        _owner_only(staging / MANIFEST, 0o600)
        final = dest_root / backup_id
        staging.rename(final)
    except BaseException:
        discard(staging, spare=spare)
        raise
    log.info(
        "backup.created",
        path=str(final),
        files=len(manifest["files"]),
        bytes=sum(f["size"] for f in manifest["files"]),
    )
    return final


def _backup_state(src: Path, dst: Path) -> dict[str, Any]:
    dst.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(src)
    try:
        target = sqlite3.connect(dst)
        try:
            source.backup(target)
            # One self-contained file: no -wal/-shm siblings to carry.
            target.execute("PRAGMA journal_mode=DELETE")
        finally:
            target.close()
    finally:
        source.close()
    return _state_facts(dst)


def _backup_lake(
    paths: DataPaths,
    staging: Path,
    lake: DuckDBLake | None,
    cancel: Cancel,
    spare: Path | None,
) -> dict[str, Any]:
    dst = staging / LAKE_FILE
    dst.parent.mkdir(parents=True, exist_ok=True)
    alias = f"stonks_backup_{uuid.uuid4().hex[:12]}"
    if lake is not None:
        # A cursor is a separate connection to the same database: its own
        # transaction, so the copy never joins one the owner has open.
        con = lake.con.cursor()
        source = fetch_scalar(con, "SELECT current_database()")
    else:
        con = connect_memory()
        source = f"stonks_src_{uuid.uuid4().hex[:12]}"
        try:
            con.execute(f"ATTACH {_lit(paths.lake)} AS {source} (READ_ONLY)")
        except duckdb.Error as exc:
            con.close()
            raise BackupError(
                f"the lake {paths.lake} is in use by another process or connection ({exc}). "
                "Stop the writer (stonks serve) or run the backup inside it (lake=...)."
            ) from exc
    try:
        con.execute(f"ATTACH {_lit(dst)} AS {alias}")
        try:
            # One statement, one transaction: a consistent snapshot.
            con.execute(f'COPY FROM DATABASE "{source}" TO {alias}')
            con.execute(f"CHECKPOINT {alias}")
            backend = _bar_backend(con, source)
        finally:
            con.execute(f"DETACH {alias}")
    finally:
        con.close()
    bars = None
    if backend == "parquet":
        cancel()
        bars = _backup_bars(paths, staging, cancel, spare)
    cancel()
    with progress_step("facts", "Counting the lake's rows"):
        facts = _lake_facts(dst)
    if bars is not None:
        facts["bars"] = bars
    return facts


def _backup_bars(
    paths: DataPaths, staging: Path, cancel: Cancel, spare: Path | None
) -> dict[str, Any]:
    """Link the bar files into the backup and write :data:`BARS_INDEX`
    (``path<TAB>size`` per file, in path order); returns the manifest's
    ``lake.bars`` entry. The sizes are those of the live files, so verify
    compares the backup with its source. No bar file is opened."""
    if spare is not None and spare.is_dir() and not spare.is_symlink():
        try:
            spare.rename(staging / LAKE_BARS)
        except OSError as exc:  # a file in it is open: link everything instead
            _log.warning("backup.spare_not_used", error=str(exc))
    with gzip.open(staging / BARS_INDEX, "wt", encoding="utf-8", compresslevel=1) as index:

        def write(files: list[BarFile]) -> None:
            index.writelines(f"{rel}\t{size}\n" for rel, size in files)

        result = _link_bars(paths.bars_root, staging / LAKE_BARS, cancel, write)
    return {"index": BARS_INDEX, "files": result.files, "bytes": result.bytes}


def _link_bars(
    bars_root: Path,
    target: Path,
    cancel: Cancel,
    on_files: Callable[[list[BarFile]], None] | None = None,
) -> MirrorResult:
    reader = connect_memory()
    try:
        store = ParquetBarStore(bars_root, reader, read_only=True)
        with progress_step("bars", "Linking the bar files", unit="series") as linking:

            def on_progress(done: int, total: int) -> None:
                linking.update(done=done, total=total)
                cancel()

            result = mirror_partitions(
                store, target, on_files=on_files, on_progress=on_progress, workers=_LINK_WORKERS
            )
    finally:
        reader.close()
    _log.info(
        "backup.bars_linked", series=result.series, files=result.files, changed=result.changed
    )
    return result


def _settle_json(
    src_root: Path, dst_root: Path, *, attempts: int = 3, delay: float = 0.2
) -> list[str]:
    """Re-copy JSON files that do not parse in the copy.

    The registry rewrites ``meta.json`` in place (status changes), so a
    copy can catch it half-written. Each unparsable copy is re-copied up to
    ``attempts`` times; files still unparsable (broken at the source too)
    are returned as relative paths for the manifest."""
    pending = [p for p in sorted(dst_root.rglob("*.json")) if not _parses(p)]
    for _ in range(attempts):
        if not pending:
            break
        time.sleep(delay)
        still = []
        for copy in pending:
            source = src_root / copy.relative_to(dst_root)
            with contextlib.suppress(OSError):
                shutil.copyfile(source, copy)
            if not _parses(copy):
                still.append(copy)
        pending = still
    return [p.relative_to(dst_root).as_posix() for p in pending]


def _parses(path: Path) -> bool:
    try:
        json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return True


def _bar_backend(con: duckdb.DuckDBPyConnection, database: str) -> str:
    has_settings = fetch_scalar(
        con,
        "SELECT COUNT(*) FROM duckdb_tables() WHERE database_name = ? AND table_name = "
        "'lake_settings'",
        [database],
    )
    if not has_settings:
        return "duckdb"
    row = con.execute(
        f"SELECT value FROM \"{database}\".lake_settings WHERE key = 'bars_backend'"
    ).fetchone()
    return row[0] if row else "duckdb"


# ---- facts, checksums, verify -------------------------------------------------------


def _state_facts(path: Path) -> dict[str, Any]:
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        tables = [
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        counts = {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
        versions = (
            [r[0] for r in con.execute("SELECT version FROM schema_migrations ORDER BY version")]
            if "schema_migrations" in tables
            else []
        )
    finally:
        con.close()
    return {"schema_versions": versions, "row_counts": counts}


def _lake_facts(path: Path, *, count_bars: bool | None = None) -> dict[str, Any]:
    """Schema versions and row counts of a lake copy. ``bars`` is counted
    for the DuckDB backend only (``count_bars=None``): on the Parquet
    backend it would open every partition file, and the bar index checks
    those files instead."""
    with DuckDBLake(path, read_only=True) as lake:
        tables = [
            r[0]
            for r in lake.con.execute(
                "SELECT table_name FROM duckdb_tables() "
                "WHERE database_name = current_database() AND schema_name = 'main' "
                "ORDER BY table_name"
            ).fetchall()
        ]
        counts = {
            t: int(fetch_scalar(lake.con, f'SELECT COUNT(*) FROM main."{t}"')) for t in tables
        }
        backend = lake.bar_backend
        if count_bars is None:
            count_bars = backend != "parquet"
        if count_bars:
            counts["bars"] = int(fetch_scalar(lake.con, "SELECT COUNT(*) FROM bars"))
        versions = lake.applied_migrations() if "schema_migrations" in tables else []
    return {"bar_backend": backend, "schema_versions": versions, "row_counts": counts}


def _file_entries(
    root: Path, *, skip_bars: bool = True, cancel: Cancel | None = None
) -> list[dict[str, Any]]:
    """Every file of a backup with its size and SHA-256, the manifest
    excepted; the bar files are left to the bar index (``skip_bars``)."""
    check = cancel or _no_cancel
    skip = root / LAKE_BARS if skip_bars else None
    out = []
    for path, size in _walk_files(root, skip=skip, cancel=check):
        rel = _rel(root, path)
        if rel == MANIFEST:
            continue
        check()
        out.append({"path": rel, "size": size, "sha256": _sha256(Path(path))})
    return out


def _walk_files(
    root: Path, *, skip: Path | None = None, cancel: Cancel = lambda: None
) -> Iterator[tuple[str, int]]:
    """``(path, size)`` of every file under ``root``, ``skip`` (a folder)
    left out. Depth first with each folder's names sorted, so paths come
    in the order of their parts (:func:`_parts`). One ``os.scandir`` per
    folder, whose entries carry the size on Windows, and a ``cancel``
    check per folder. Links to folders (junctions too) are not followed."""
    skipped = os.path.normcase(str(skip)) if skip is not None else None

    def walk(folder: str) -> Iterator[tuple[str, int]]:
        cancel()
        for entry in _sorted_entries(folder):
            if _is_folder(entry):
                if skipped is None or os.path.normcase(entry.path) != skipped:
                    yield from walk(entry.path)
            elif entry.is_file(follow_symlinks=False):
                yield entry.path, entry.stat(follow_symlinks=False).st_size

    if root.is_dir():
        yield from walk(str(root))


def _sorted_entries(folder: str) -> list[os.DirEntry[str]]:
    with os.scandir(folder) as listing:
        return sorted(listing, key=lambda e: e.name)


def _is_folder(entry: os.DirEntry[str]) -> bool:
    """A real folder: a link to one (a junction too) is not followed."""
    return entry.is_dir(follow_symlinks=False) and not _is_junction(entry)


def _is_junction(entry: os.DirEntry[str]) -> bool:
    is_junction = getattr(entry, "is_junction", None)
    return bool(is_junction()) if is_junction is not None else False


def _rel(root: Path | str, path: str) -> str:
    return path[len(str(root)) + 1 :].replace(os.sep, "/")


def _parts(rel: str) -> list[str]:
    return rel.split("/")


def _walk_bar_files(root: Path, cancel: Cancel) -> Iterator[tuple[str, int]]:
    """:func:`_walk_files` of a backup's bars in the same order, with the
    series folders listed on several threads: there is one folder per year
    of each series, and one thread took minutes over millions of them."""

    def walk(folders: list[str]) -> list[list[tuple[str, int]]]:
        return [list(_walk_files(Path(folder))) for folder in folders]

    def parts() -> Iterator[tuple[str, int] | str]:
        """Files at the top two levels, and the folders below them."""
        for entry in _sorted_entries(str(root)):
            if not _is_folder(entry):
                yield entry.path, entry.stat(follow_symlinks=False).st_size
                continue
            for inner in _sorted_entries(entry.path):
                if _is_folder(inner):
                    yield inner.path
                else:
                    yield inner.path, inner.stat(follow_symlinks=False).st_size

    if not root.is_dir():
        return
    pending: deque[Future[list[list[tuple[str, int]]]] | tuple[str, int]] = deque()
    batch: list[str] = []
    with ThreadPoolExecutor(_LINK_WORKERS, thread_name_prefix="bars-check") as pool:
        try:
            for part in parts():
                if isinstance(part, str):
                    batch.append(part)
                    if len(batch) < _WALK_CHUNK:
                        continue
                if batch:
                    pending.append(pool.submit(walk, batch))
                    batch = []
                if not isinstance(part, str):
                    pending.append(part)
                while len(pending) >= _LINK_WORKERS * 4:
                    cancel()
                    yield from _walked(pending.popleft())
            if batch:
                pending.append(pool.submit(walk, batch))
            while pending:
                cancel()
                yield from _walked(pending.popleft())
        finally:
            for item in pending:
                if isinstance(item, Future):
                    item.cancel()


def _walked(
    item: Future[list[list[tuple[str, int]]]] | tuple[str, int],
) -> Iterator[tuple[str, int]]:
    if isinstance(item, Future):
        for files in item.result():
            yield from files
    else:
        yield item


def _read_bar_index(path: Path) -> Iterator[tuple[str, int]]:
    with gzip.open(path, "rt", encoding="utf-8") as lines:
        for line in lines:
            rel, _, size = line.rstrip("\n").rpartition("\t")
            yield rel, int(size)


def _check_bars(backup: Path, facts: dict[str, Any], cancel: Cancel) -> tuple[list[str], list[str]]:
    """Problems of the bar files against the index (missing, resized or
    unlisted files), and an even sample of the files to open. One merge of
    two sorted streams, so memory stays flat however many files there are."""
    root = backup / LAKE_BARS
    index = backup / facts["index"]
    if not index.is_file():
        return [f"{facts['index']}: missing"], []
    sample: list[str] = []
    every = max(1, int(facts.get("files", 0)) // _BAR_SAMPLE)
    # another part of the store each time, so in the end every file is seen
    offset = secrets.randbelow(every)
    problems: list[str] = []
    more = 0

    def problem(text: str) -> None:
        nonlocal more
        if len(problems) < _MAX_BAR_PROBLEMS:
            problems.append(text)
        else:
            more += 1

    expected = _read_bar_index(index)
    actual = ((_rel(root, p), n) for p, n in _walk_bar_files(root, cancel))
    want, got = next(expected, None), next(actual, None)
    seen = 0
    with progress_step(
        "bar-files", "Checking the bar files", total=int(facts.get("files", 0)), unit="file"
    ) as checking:
        while want is not None or got is not None:
            if got is None or (want is not None and _parts(want[0]) < _parts(got[0])):
                assert want is not None
                problem(f"{LAKE_BARS}/{want[0]}: missing")
                want = next(expected, None)
                continue
            if want is None or _parts(got[0]) < _parts(want[0]):
                problem(f"{LAKE_BARS}/{got[0]}: not in the bar index")
            else:
                if want[1] != got[1]:
                    problem(f"{LAKE_BARS}/{got[0]}: size {got[1]} != {want[1]}")
                elif seen % every == offset:
                    sample.append(got[0])
                want = next(expected, None)
                seen += 1
                if seen % _PROGRESS_EVERY == 0:
                    checking.update(done=seen)
            got = next(actual, None)
        checking.update(done=seen)
    if more:
        problems.append(f"{LAKE_BARS}: {counted(more, 'more bar problem')}")
    return problems, sample


def _damaged_bars(backup: Path, sample: list[str], cancel: Cancel) -> list[str]:
    """Those files of ``sample`` whose content cannot be decoded: names and
    sizes cannot show a file that a power cut filled with zeros."""
    root = backup / LAKE_BARS
    out: list[str] = []
    con = connect_memory()
    try:
        for rel in sample:
            cancel()
            if is_damaged(con, root / rel):
                out.append(f"{LAKE_BARS}/{rel}")
    finally:
        con.close()
    if out:
        _log.error("backup.damaged_bars", backup_id=backup.name, files=out[:_MAX_BAR_PROBLEMS])
    return out


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def read_manifest(backup: str | Path) -> dict[str, Any]:
    path = Path(backup) / MANIFEST
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupError(f"cannot read {path}: {exc}") from exc


def verify_backup(backup: str | Path, *, cancel: Cancel | None = None) -> VerifyReport:
    """Check every file's size and SHA-256 against the manifest (the bar
    files' sizes against the bar index, and the content of a sample of them,
    see :attr:`VerifyReport.damaged_bars`), then open the copies read-only
    (SQLite ``integrity_check``, DuckDB open) and compare schema versions
    and row counts. A component whose files fail the checks is not opened.
    ``cancel`` is called inside every loop and may raise to stop."""
    with progress_step("verify", "Verifying the backup"):
        return _verify(Path(backup), cancel or _no_cancel)


def _verify(backup: Path, check: Cancel) -> VerifyReport:
    report = VerifyReport(backup)
    try:
        manifest = read_manifest(backup)
    except BackupError as exc:
        report.problems.append(str(exc))
        return report
    if manifest.get("format") != FORMAT_VERSION:
        report.problems.append(f"unknown backup format {manifest.get('format')!r}")
        return report
    bad: set[str] = set()
    listed = set()
    entries = manifest.get("files", [])
    with progress_step("files", "Checking checksums", total=len(entries), unit="file") as files:
        for entry in entries:
            check()
            rel = entry["path"]
            listed.add(rel)
            path = backup / rel
            files.advance()
            if not path.is_file():
                report.problems.append(f"{rel}: missing")
            elif path.stat().st_size != entry["size"]:
                report.problems.append(f"{rel}: size {path.stat().st_size} != {entry['size']}")
            elif _sha256(path) != entry["sha256"]:
                report.problems.append(f"{rel}: checksum mismatch")
            else:
                continue
            bad.add(rel.split("/", 1)[0])
    lake = manifest.get("lake") or {}
    bars = lake.get("bars")
    # Backups from before the bar index list every bar file instead.
    skip = backup / LAKE_BARS if bars else None
    for path, _size in _walk_files(backup, skip=skip, cancel=check):
        rel = _rel(backup, path)
        if rel != MANIFEST and rel not in listed:
            report.problems.append(f"{rel}: not in the manifest")
    if bars:
        bar_problems, sample = _check_bars(backup, bars, check)
        report.damaged_bars.extend(_damaged_bars(backup, sample, check))
        report.problems.extend(bar_problems)
        if bar_problems:
            bad.add("lake")
    check()
    if manifest.get("state") and "state" not in bad:
        _check_component(report, "state", manifest["state"], lambda: _state_check(backup))
    check()
    if lake and "lake" not in bad:
        # Count bars only where the manifest did (older and DuckDB backups).
        count_bars = "bars" in lake.get("row_counts", {})
        with progress_step("open", "Opening the lake copy"):
            _check_component(
                report,
                "lake",
                lake,
                lambda: _lake_facts(backup / LAKE_FILE, count_bars=count_bars),
            )
    return report


def _state_check(backup: Path) -> dict[str, Any]:
    path = backup / STATE_FILE
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        result = con.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        con.close()
    if result != "ok":
        raise BackupError(f"integrity_check: {result}")
    return _state_facts(path)


def _check_component(
    report: VerifyReport,
    name: str,
    expected: dict[str, Any],
    actual_facts: Callable[[], dict[str, Any]],
) -> None:
    try:
        actual = actual_facts()
    except Exception as exc:
        report.problems.append(f"{name}: cannot open the copy ({exc})")
        return
    if actual["schema_versions"] != expected["schema_versions"]:
        report.problems.append(
            f"{name}: schema versions {actual['schema_versions']} != {expected['schema_versions']}"
        )
    want, got = expected["row_counts"], actual["row_counts"]
    for table in sorted(set(want) | set(got)):
        if want.get(table) != got.get(table):
            report.problems.append(
                f"{name}.{table}: {counted(got.get(table), 'row')}, manifest says {want.get(table)}"
            )


# ---- retention and the scheduled entry point ------------------------------------------


def expired_backups(
    refs: Iterable[BackupRef], policy: BackupRetention, *, held: Collection[str] = ()
) -> list[BackupRef]:
    """Backups the grandfather-father-son ``policy`` no longer keeps (see
    :class:`BackupRetention`), newest first. ``held`` ids always stay: the
    backups from before an upgrade still on trial (REQ-OPS-DEP-16)."""
    ordered = sorted(refs, key=lambda r: (r.created_at, r.id), reverse=True)
    if not ordered:
        return []
    keep = {ordered[0].id}
    buckets: tuple[tuple[int, Callable[[datetime], Any]], ...] = (
        (policy.daily, lambda t: t.date()),
        (policy.weekly, lambda t: tuple(t.isocalendar())[:2]),
        (policy.monthly, lambda t: (t.year, t.month)),
    )
    for count, bucket in buckets:
        seen: set[Any] = set()
        for ref in ordered:
            key = bucket(ref.created_at.astimezone(UTC))
            if key in seen:
                continue
            if len(seen) >= count:
                break
            seen.add(key)
            keep.add(ref.id)
    return [r for r in ordered if r.id not in keep and r.id not in held]


@dataclass(frozen=True)
class BackupRunResult:
    ref: BackupRef
    pruned: list[str]


def run_backup(
    paths: DataPaths,
    target: BackupTarget,
    retention: BackupRetention | None,
    *,
    lake: DuckDBLake | None = None,
    now: datetime | None = None,
    cancel: Cancel | None = None,
    space_margin_pct: float = 10.0,
    held: Collection[str] = (),
) -> BackupRunResult:
    """Create, verify and store one backup, then prune by ``retention``
    (``None`` keeps everything, ``held`` ids always stay). What a scheduled backup job calls. A
    backup without the state DB or the lake is refused (and nothing is
    pruned): a restore needs both. So is one its disk cannot hold, before
    anything is written (REQ-OPS-BAK-21). ``cancel`` reaches every step; a
    cancel before the backup is stored discards it.

    The call ends when the backup is stored and the pruned ones are out of
    the listing. Their files go on a background thread (REQ-OPS-CD-18): a
    process that ends right after calls :func:`sweep_deleted` to wait."""
    check = cancel or _no_cancel
    staging = target.staging_dir()
    if staging is not None:
        if not staging.exists():
            staging.mkdir(parents=True)
            _owner_only(staging, 0o700)
        planned = _new_id(staging, (now or SYSTEM_CLOCK.now()).astimezone(UTC))
        with (
            exclusive(staging, "backup", planned, busy=BackupBusyError, now=now),
            _working_in(staging, check),
        ):
            spare = staging / SPARE_BARS if disk.same_disk(paths.bars_root, staging) else None
            # Before the space check: what a dead run left behind may be what
            # fills the disk, and a refused backup would never clear it.
            _resume_removals(staging, spare)
            _check_free_space(paths, staging, margin_pct=space_margin_pct, cancel=check)
            return _run_backup(
                paths, target, retention, staging, lake, now, check, held, spare, planned
            )
    _check_free_space(paths, Path(tempfile.gettempdir()), margin_pct=space_margin_pct, cancel=check)
    tmp = Path(tempfile.mkdtemp(prefix="stonks-backup-"))
    try:
        return _run_backup(paths, target, retention, tmp, lake, now, check, held, None, None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _run_backup(
    paths: DataPaths,
    target: BackupTarget,
    retention: BackupRetention | None,
    staging: Path,
    lake: DuckDBLake | None,
    now: datetime | None,
    check: Cancel,
    held: Collection[str],
    spare: Path | None,
    backup_id: str | None,
) -> BackupRunResult:
    local = create_backup(
        paths, staging, lake=lake, now=now, cancel=check, spare=spare, backup_id=backup_id
    )
    report = None
    try:
        report = verify_backup(local, cancel=check)
        if not report.ok:
            raise BackupError("new backup failed verification: " + "; ".join(report.problems[:20]))
        missing = _missing_stores(local, paths)
        if missing:
            # Stored, a backup of nothing would push the good backups out
            # of the retention buckets, one day at a time.
            raise BackupError(
                "nothing to back up: no " + " and no ".join(missing) + ". Check the data "
                "paths (STONKS_DATA_DIR); older backups were kept."
            )
        check()
    except BaseException:
        # The links of a backup that failed its check are not used again.
        discard(local, spare=None if report is not None and not report.ok else spare)
        raise
    # On another disk the spare would be a whole copy of the bars, and without
    # Parquet bars it would keep old files alive: nothing ever takes it.
    reusable = spare is not None and bool((read_manifest(local)["lake"] or {}).get("bars"))
    ref = target.put(local)
    pruned: list[str] = []
    with progress_step("prune", "Removing old backups"):
        if retention is not None:
            for old in expired_backups(target.list(), retention, held=held):
                if old.id == ref.id:
                    continue
                check()
                if target.retire(old.id, cancel=check):
                    pruned.append(old.id)
        if not reusable:
            discard(staging / SPARE_BARS)
    _log.info("backup.stored", backup_id=ref.id, pruned=pruned)
    return BackupRunResult(ref=ref, pruned=pruned)


def prepare_backup(
    bars_root: Path, target: BackupTarget, *, cancel: Cancel | None = None
) -> MirrorResult | None:
    """Bring the spare bar links in line with the live store at ``bars_root``,
    or make them, so that the next backup has little left to link. A deploy
    runs it before it drains the app (REQ-OPS-CD-18). It only adds links
    beside the backups: the live store is read, and writers go on. A stopped
    run is continued by the next one. ``None`` when a backup of these bars
    cannot reuse links (another disk, or a target that is not a folder)."""
    check = cancel or _no_cancel
    root = target.staging_dir()
    if root is None or not bars_root.is_dir() or not disk.same_disk(bars_root, root):
        return None
    with _working_in(root, check):
        spare = root / SPARE_BARS
        _resume_removals(root, spare)
        spare.mkdir(mode=0o700, exist_ok=True)
        _owner_only(spare, 0o700)
        return _link_bars(bars_root, spare, check)


@contextlib.contextmanager
def _working_in(root: Path, cancel: Cancel) -> Iterator[None]:
    """One backup or preparation at a time in ``root``, over all processes:
    they share the spare links. Waits for the other one, which is doing work
    this one needs. The system drops the lock of a process that died."""
    if not root.exists():
        root.mkdir(parents=True)
        _owner_only(root, 0o700)
    lock = FileLock(root / WORK_LOCK, timeout=0.5)
    waiting = False
    while True:
        cancel()
        try:
            lock.acquire()
            break
        except TimeoutError:
            if not waiting:
                waiting = True
                _log.info("backup.waiting_for_another", root=str(root))
    try:
        yield
    finally:
        lock.release()


def _resume_removals(root: Path, spare: Path | None) -> None:
    """Go on removing, in the background, what an earlier run left behind:
    ``.deleting`` folders, and the ``.partial`` folder of a process that died.
    Called under the work lock, so no backup is being made there. Without a
    ``spare`` (the bars are on another disk) no links are kept."""
    if spare is None:
        discard(root / SPARE_BARS)
    for path in sorted(root.iterdir()):
        if not path.is_dir() or path.is_symlink():
            continue
        if path.name.endswith(PARTIAL_SUFFIX) and _ID_RE.match(
            path.name.removesuffix(PARTIAL_SUFFIX)
        ):
            discard(path, spare=spare)
        elif path.name.endswith(DELETING_SUFFIX):
            _remove_later(path)


def backup_space_needed(
    paths: DataPaths, dest: Path, *, margin_pct: float = 10.0, cancel: Cancel | None = None
) -> int:
    """Bytes a backup of ``paths`` into ``dest`` may take: the state DB, the
    lake and their WAL files, the artifacts, and the Parquet bars only when
    they sit on another disk (on the same disk they are hard-linked, which
    takes no room), plus ``margin_pct`` percent."""
    check = cancel or _no_cancel
    total = 0
    stores = (
        paths.state,
        paths.state.with_name(paths.state.name + "-wal"),
        paths.lake,
        paths.lake.with_name(paths.lake.name + ".wal"),
    )
    for path in stores:
        with contextlib.suppress(OSError):
            total += path.stat().st_size if path.is_file() else 0
    total += sum(size for _, size in _walk_files(paths.artifacts, cancel=check))
    bars = paths.bars_root
    if bars.is_dir() and not disk.same_disk(bars, dest):
        total += sum(size for _, size in _walk_files(bars, cancel=check))
    return int(total * (1 + margin_pct / 100))


def _check_free_space(paths: DataPaths, dest: Path, *, margin_pct: float, cancel: Cancel) -> None:
    """Refuse a backup its disk cannot hold, in a plain sentence, before a
    single file is written (REQ-OPS-BAK-21). Nothing is pruned."""
    needed = backup_space_needed(paths, dest, margin_pct=margin_pct, cancel=cancel)
    short = disk.shortage(dest, needed, "the backup disk")
    if short is not None:
        _log.warning("backup.no_space", needed=needed, detail=short)
        raise BackupError(
            f"not enough free space for a backup: {short}. Free some space or point "
            "[backup].dir at a bigger disk; older backups were kept."
        )


def _missing_stores(backup: Path, paths: DataPaths) -> list[str]:
    """The stores a backup lacks that a restore needs (the state DB and the
    lake), as text for the error."""
    manifest = read_manifest(backup)
    out = []
    if not manifest.get("state"):
        out.append(f"state DB at {paths.state}")
    if not manifest.get("lake"):
        out.append(f"lake at {paths.lake}")
    return out


def configured_target(settings: Any, dest: str | Path | None = None) -> LocalFilesystemTarget:
    """``dest``, else ``[backup].dir``, else a ``backups`` folder next to
    the lake: where every entrypoint (CLI, server job, scheduler) backs up."""
    root = dest or settings.backup.dir or Path(settings.lake.path).parent / "backups"
    return LocalFilesystemTarget(root)


def run_configured_backup(
    settings: Any,
    *,
    lake: DuckDBLake | None = None,
    dest: str | Path | None = None,
    prune: bool = True,
    now: datetime | None = None,
    cancel: Cancel | None = None,
) -> BackupRunResult:
    """:func:`run_backup` of the configured stores to the configured target
    with the ``[backup]`` retention (``prune=False`` keeps everything).
    Pass ``lake`` when this process holds it (``stonks serve``)."""
    from stonks.ops.upgrade_hold import held_for_upgrades

    return run_backup(
        DataPaths.from_settings(settings),
        configured_target(settings, dest),
        settings.backup.retention if prune else None,
        lake=lake,
        now=now,
        cancel=cancel,
        space_margin_pct=settings.backup.space_margin_pct,
        held=held_for_upgrades(settings, now=now) if prune else (),
    )


# ---- removal ----------------------------------------------------------------------------


#: Background removals started by :func:`discard`, by folder.
_discarding: dict[str, threading.Thread] = {}
_discarding_guard = threading.Lock()
#: One background removal at a time, so they do not crowd the disk.
_removing_one = threading.Lock()


def discard(path: Path, *, spare: Path | None = None) -> None:
    """Take a half-made, failed or pruned backup out of the way at once:
    rename it ``<id>.deleting`` and remove it on a background thread, so
    nobody is held up by millions of links. What the thread does not finish
    (the process ended) the next run removes. Its bar links become ``spare``
    when that folder is named and not there yet."""
    path = Path(path)
    if not path.exists():
        return
    try:
        gone = _set_aside(path)
    except OSError as exc:
        _log.warning("backup.discard_rename_failed", path=str(path), error=str(exc))
        gone = path
    if spare is not None:
        _keep_spare(gone, spare)
    _remove_later(gone)


def _set_aside(path: Path) -> Path:
    """Rename a backup folder to a free ``<id>.deleting`` name."""
    name = path.name.removesuffix(PARTIAL_SUFFIX)
    gone = path.with_name(f"{name}{DELETING_SUFFIX}")
    n = 0
    while gone.exists():
        n += 1
        gone = path.with_name(f"{name}-{n}{DELETING_SUFFIX}")
    path.rename(gone)
    return gone


def _keep_spare(gone: Path, spare: Path) -> None:
    """Keep the bar links of a backup on its way out, if none are kept yet."""
    bars = gone / LAKE_BARS
    if spare.exists() or not bars.is_dir():
        return
    try:
        bars.rename(spare)
    except OSError as exc:
        _log.warning("backup.spare_not_kept", path=str(bars), error=str(exc))


def _remove_later(path: Path) -> None:
    """Remove ``path`` on a background thread, one folder at a time."""
    key = os.path.normcase(str(path))

    def remove() -> None:
        with _removing_one:
            _remove_tree(path)

    with _discarding_guard:
        running = _discarding.get(key)
        if running is not None and running.is_alive():
            return
        thread = threading.Thread(target=remove, name="backup-discard", daemon=True)
        _discarding[key] = thread
        thread.start()


def sweep_deleted(root: Path, cancel: Cancel | None = None) -> list[str]:
    """Remove every ``*.deleting`` folder under ``root`` (discarded or
    pruned backups) and return their names when they are gone. For a command
    that ends after a backup: a background thread would end with it."""
    root = Path(root)
    if not root.is_dir():
        return []
    swept = []
    for path in sorted(root.iterdir()):
        if path.name.endswith(DELETING_SUFFIX) and path.is_dir() and not path.is_symlink():
            # Let a discard thread of this process finish first: two
            # removers of one folder trip over each other on Windows.
            with _discarding_guard:
                thread = _discarding.pop(os.path.normcase(str(path)), None)
            while thread is not None and thread.is_alive():
                if cancel is not None:
                    cancel()
                thread.join(1.0)
            _remove_tree(path, cancel)
            swept.append(path.name)
    if swept:
        _log.info("backup.swept", folders=swept)
    return swept


def _remove_tree(path: Path, cancel: Cancel | None = None) -> None:
    """Remove a backup folder, calling ``cancel`` per folder. A link to a
    folder (a junction too) is removed itself, never followed into."""
    check = cancel or _no_cancel

    def remove(folder: str) -> None:
        check()
        try:
            with os.scandir(folder) as listing:
                entries = list(listing)
        except FileNotFoundError:
            return
        for entry in entries:
            if entry.is_dir(follow_symlinks=False) and not _is_junction(entry):
                remove(entry.path)
                continue
            try:
                os.unlink(entry.path)
            except FileNotFoundError:
                pass
            except OSError:
                with contextlib.suppress(OSError):
                    os.rmdir(entry.path)  # a junction or folder link on Windows
        with contextlib.suppress(FileNotFoundError):
            os.rmdir(folder)

    try:
        remove(str(path))
    except OSError as exc:
        _log.warning("backup.remove_failed", path=str(path), error=str(exc))


def _clock_now() -> datetime:
    """The wall clock, for the copy times in the manifest (a seam for tests)."""
    return SYSTEM_CLOCK.now()


def copy_gap(manifest: dict[str, Any]) -> float | None:
    """Seconds between the state copy and the lake copy of a backup, or
    ``None`` when the manifest lacks one of them (an older backup, a store
    that was missing)."""
    times = manifest.get("copied_at") or {}
    try:
        state = datetime.fromisoformat(str(times.get("state")))
        lake = datetime.fromisoformat(str(times.get("lake")))
    except ValueError:
        return None
    return abs((lake - state).total_seconds())


def _no_cancel() -> None:
    return None


# ---- helpers ----------------------------------------------------------------------------


def _owner_only(path: Path, mode: int) -> None:
    """``chmod`` where the OS has POSIX modes. On Windows it only sets or
    clears read-only, and 0600 and 0700 both keep the owner's write bit."""
    try:
        os.chmod(path, mode)
    except OSError as exc:  # a filesystem without modes (some mounts)
        _log.warning("backup.chmod_failed", path=str(path), error=str(exc))


def _restrict_tree(root: Path, cancel: Cancel = lambda: None) -> None:
    """Owner-only modes on a backup: folders 0700, files 0600. It holds the
    state DB (users, sealed broker credentials) and the whole lake.

    Inside ``lake/bars`` only that folder is restricted (0700 already
    keeps everyone else out): its files are hard links that share their
    mode with the live store, and there are millions of them."""
    _owner_only(root, 0o700)
    bars = os.path.normcase(str(root / LAKE_BARS))

    def walk(folder: str) -> None:
        cancel()
        with os.scandir(folder) as listing:
            entries = list(listing)
        for entry in entries:
            if entry.is_dir(follow_symlinks=False) and not _is_junction(entry):
                _owner_only(Path(entry.path), 0o700)
                if os.path.normcase(entry.path) != bars:
                    walk(entry.path)
            else:
                _owner_only(Path(entry.path), 0o600)

    walk(str(root))


def _new_id(root: Path, now: datetime) -> str:
    base = f"stonks-{now:%Y%m%dT%H%M%S}Z"
    candidate, n = base, 0
    while (root / candidate).exists() or (root / f"{candidate}{PARTIAL_SUFFIX}").exists():
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def _ref(manifest: dict[str, Any]) -> BackupRef:
    try:
        return BackupRef(
            id=manifest["id"], created_at=datetime.fromisoformat(manifest["created_at"])
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise BackupError(f"malformed manifest: {exc}") from exc


def _lit(path: Path) -> str:
    return "'" + Path(path).as_posix().replace("'", "''") + "'"


def _stonks_version() -> str | None:
    try:
        return metadata.version("stonks")
    except metadata.PackageNotFoundError:
        return None


def _git_sha() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).parent,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    sha = out.stdout.strip()
    return sha if out.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", sha) else None
