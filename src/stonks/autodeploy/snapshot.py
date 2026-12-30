"""The state snapshot before a deploy that changes only the state DB
(REQ-OPS-CD-18).

A full backup links every Parquet bar file: on the home PC's lake (4.3
million files) it takes hours, so a deploy behind it would hold the app
drained for hours. Most releases change no store, and most of the rest
change only ``state.sqlite``. So the deploy backs up what its migrations
can change:

- ``none``: the release adds no migration. Rolling back is starting the
  previous release on the same stores.
- ``state``: only state migrations. The deployer copies ``state.sqlite``
  with SQLite's backup API while the app is stopped (after its drained
  exit, before the new release starts): seconds, one self-contained file.
- ``full``: a lake migration, or stores it cannot compare. The app's own
  verified backup, as before.

A snapshot is put back only by the owner (``stonks-deploy rollback --restore
state-<deploy id>``). The copy goes through the safety step of every restore
before it is the live file, and the data it replaces is moved aside, never
deleted. Standard library only, like the rest of the deployer.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from stonks.autodeploy.contract import Migrations

BackupScope = Literal["none", "state", "full"]
SNAPSHOT_PREFIX = "state-"
_STATE = "state.sqlite"
_META = "snapshot.json"


class SnapshotFailed(RuntimeError):
    pass


@dataclass(frozen=True)
class StateSnapshot:
    id: str
    path: Path
    size: int


def _numbers(names: list[str]) -> set[int]:
    out: set[int] = set()
    for name in names:
        head = str(name).split("_", 1)[0]
        if head.isdigit():
            out.add(int(head))
    return out


def backup_scope(release: Migrations, stored: Migrations | None) -> BackupScope:
    """What the deploy must back up before ``release`` migrates stores that
    hold ``stored`` (None: unknown, so everything)."""
    if stored is None:
        return "full"
    new_lake = _numbers(release.lake) - _numbers(stored.lake)
    new_state = _numbers(release.state) - _numbers(stored.state)
    if new_lake:
        return "full"
    if new_state:
        return "state"
    return "none"


def is_state_snapshot(backup_id: str | None) -> bool:
    return bool(backup_id) and str(backup_id).startswith(SNAPSHOT_PREFIX)


def take_state_snapshot(state: Path, root: Path, deploy_id: str, now: datetime) -> StateSnapshot:
    """Copy ``state`` (with whatever its WAL holds) into ``root/state-<deploy
    id>/state.sqlite`` and check it. Call it only while the app is stopped."""
    snap_id = f"{SNAPSHOT_PREFIX}{deploy_id}"
    if not state.is_file():
        raise SnapshotFailed(f"no state DB at {state}")
    folder = root / snap_id
    staging = root / f"{snap_id}.partial"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    target = staging / _STATE
    try:
        source = sqlite3.connect(f"file:{state.as_posix()}?mode=ro", uri=True, timeout=30)
        try:
            copy = sqlite3.connect(target)
            try:
                source.backup(copy)
                copy.execute("PRAGMA journal_mode=DELETE")
                ok = copy.execute("PRAGMA quick_check").fetchone()[0]
            finally:
                copy.close()
        finally:
            source.close()
        if ok != "ok":
            raise SnapshotFailed(f"the copy of {state} failed its check: {ok}")
        size = target.stat().st_size
        (staging / _META).write_text(
            json.dumps(
                {"id": snap_id, "created_at": now.isoformat(), "source": str(state), "size": size}
            ),
            encoding="utf-8",
        )
        shutil.rmtree(folder, ignore_errors=True)
        staging.rename(folder)
    except (sqlite3.Error, OSError) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise SnapshotFailed(f"the state snapshot failed: {exc}") from None
    except SnapshotFailed:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return StateSnapshot(snap_id, folder / _STATE, size)


def restore_state_snapshot(
    root: Path, snap_id: str, state: Path, now: datetime, *, secure: Callable[[Path], None]
) -> list[Path]:
    """Put snapshot ``snap_id`` back as ``state``; the current file and its
    ``-wal`` and ``-shm`` are moved aside to ``.pre-restore-<stamp>``. Returns
    the moved paths. Only while the app is stopped.

    ``secure`` makes the copy at the path it gets safe to start on, while
    ``state`` is still the live file. When it raises, ``state`` stays."""
    source = root / snap_id / _STATE
    if not source.is_file():
        raise SnapshotFailed(f"no snapshot {snap_id} under {root}")
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    tmp = state.with_name(state.name + ".restoring")
    _remove_copy(tmp)  # an old log beside it would be replayed over the new copy
    try:
        shutil.copyfile(source, tmp)
        secure(tmp)
        log = tmp.with_name(tmp.name + "-wal")
        if log.exists() and log.stat().st_size:
            raise SnapshotFailed(f"{tmp} is still in use")
    except BaseException:
        with contextlib.suppress(OSError):
            _remove_copy(tmp)
        raise
    moved: list[Path] = []
    for suffix in ("-wal", "-shm", ""):
        path = state.with_name(state.name + suffix)
        if path.exists():
            aside = state.with_name(f"{state.name}.pre-restore-{stamp}{suffix}")
            path.rename(aside)
            moved.append(aside)
    os.replace(tmp, state)
    with contextlib.suppress(OSError):  # it is in place, a leftover goes next time
        _remove_copy(tmp)
    return moved


def _remove_copy(path: Path) -> None:
    for suffix in ("-wal", "-shm", ""):
        path.with_name(path.name + suffix).unlink(missing_ok=True)


def prune_snapshots(root: Path, *, keep: int, protect: set[str]) -> list[str]:
    """Remove all but the ``keep`` newest snapshots (and never ``protect``)."""
    if not root.is_dir():
        return []
    found = sorted(
        (p for p in root.iterdir() if p.is_dir() and p.name.startswith(SNAPSHOT_PREFIX)),
        key=lambda p: (p.stat().st_mtime, p.name),
    )
    found = [p for p in found if not p.name.endswith(".partial")]
    older = found[: max(0, len(found) - keep)]
    gone: list[str] = []
    for path in (p for p in older if p.name not in protect):
        shutil.rmtree(path, ignore_errors=True)
        gone.append(path.name)
    return gone
