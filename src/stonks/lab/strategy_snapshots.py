"""Kept lake snapshots of promoted strategies (REQ-LAB-REPRO-9, owner LAB5).

When a strategy turns active, a job copies the lake into a read-only
snapshot kept for that strategy, so ``stonks lab verify --snapshot`` can
rescore its lab result on the data as it was, after a vendor restated
bars or statements in the live lake:

    <root>/<strategy folder>/<stamp>/lake.duckdb   every table and view
    <root>/<strategy folder>/<stamp>/bars/...      Parquet bars, hard-linked
    <root>/<strategy folder>/<stamp>/kept.json     written last: the snapshot is whole

One snapshot is kept per strategy: a new one replaces the older. The store
uses at most ``max_bytes`` (``[lab.verify] snapshot_max_gb``, 50 GB by
default). When it is over, :meth:`StrategySnapshots.prune` removes the
snapshots of retired strategies (and of strategies no longer registered),
oldest first. An active strategy's snapshot is never removed. A file
hard-linked several times counts once.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from stonks.core.clock import SYSTEM_CLOCK
from stonks.lab.offload.snapshot import LAKE_FILE, lake_fingerprint
from stonks.logging import get_logger
from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.lab.strategy_snapshots")

__all__ = ["KEPT_FILE", "KeptSnapshot", "StrategySnapshots"]

#: Written last, so a folder without it is an unfinished copy and is ignored.
KEPT_FILE = "kept.json"
_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]+")
#: Statuses whose snapshots :meth:`StrategySnapshots.prune` keeps.
_KEPT_STATUSES = frozenset({"active", "shadow"})


@dataclass(frozen=True)
class KeptSnapshot:
    strategy_id: str
    #: The snapshot folder's name (a UTC stamp).
    name: str
    #: The snapshot's lake file (open it with :meth:`open`).
    path: Path
    created_at: datetime
    #: :func:`stonks.lab.offload.snapshot.lake_fingerprint` when it was taken.
    fingerprint: str

    @property
    def directory(self) -> Path:
        return self.path.parent

    def open(self) -> DuckDBLake:
        return DuckDBLake(self.path, read_only=True)


class StrategySnapshots:
    def __init__(
        self,
        root: str | Path,
        *,
        max_bytes: int,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.root = Path(root)
        self.max_bytes = int(max_bytes)
        self._clock = clock or SYSTEM_CLOCK.now
        self._lock = threading.Lock()

    # ---- reads ---------------------------------------------------------------

    def all(self) -> list[KeptSnapshot]:
        """Every whole snapshot, oldest first."""
        found = [k for k in self._scan() if k is not None]
        return sorted(found, key=lambda k: (k.created_at, k.name))

    def latest(self, strategy_id: str) -> KeptSnapshot | None:
        """The newest whole snapshot of ``strategy_id``, or ``None``."""
        folder = self.root / _folder(strategy_id)
        if not folder.is_dir():
            return None
        found = [
            k
            for k in (_read(d) for d in folder.iterdir() if d.is_dir())
            if k is not None and k.strategy_id == strategy_id
        ]
        return max(found, key=lambda k: (k.created_at, k.name), default=None)

    def usage_bytes(self) -> int:
        """Bytes under the root, each hard-linked file counted once."""
        if not self.root.is_dir():
            return 0
        seen: set[tuple[int, int]] = set()
        total = 0
        for path in self.root.rglob("*"):
            try:
                st = path.stat()
            except OSError:  # removed while counting
                continue
            if not path.is_file():
                continue
            key = (st.st_dev, st.st_ino)
            if st.st_ino and key in seen:
                continue
            seen.add(key)
            total += st.st_size
        return total

    # ---- writes --------------------------------------------------------------

    def take(self, strategy_id: str, lake: DuckDBLake) -> KeptSnapshot:
        """Copy ``lake`` into a new snapshot of ``strategy_id`` and drop its
        older one. The copy is made under a hidden name and renamed when
        whole, so a crash never leaves a snapshot that reads as complete."""
        with self._lock:
            started = time.perf_counter()
            now = self._clock()
            folder = self.root / _folder(strategy_id)
            folder.mkdir(parents=True, exist_ok=True)
            name = now.strftime("%Y%m%dT%H%M%S%fZ")
            suffix = 0
            while (folder / name).exists() or (folder / f".{name}").exists():
                suffix += 1
                name = f"{now.strftime('%Y%m%dT%H%M%S%fZ')}-{suffix}"
            work = folder / f".{name}"
            try:
                fingerprint = lake_fingerprint(lake)
                lake.export_database(work / LAKE_FILE)
                meta = {
                    "strategy_id": strategy_id,
                    "created_at": now.isoformat(),
                    "fingerprint": fingerprint,
                }
                (work / KEPT_FILE).write_text(json.dumps(meta), encoding="utf-8")
                os.replace(work, folder / name)
            except BaseException:
                shutil.rmtree(work, ignore_errors=True)
                raise
            kept = KeptSnapshot(
                strategy_id=strategy_id,
                name=name,
                path=folder / name / LAKE_FILE,
                created_at=now,
                fingerprint=fingerprint,
            )
            for other in folder.iterdir():
                if other.is_dir() and other.name != name and not other.name.startswith("."):
                    shutil.rmtree(other, ignore_errors=True)
            _log.info(
                "lab.strategy_snapshot.taken",
                strategy_id=strategy_id,
                snapshot=name,
                seconds=round(time.perf_counter() - started, 3),
            )
            return kept

    def prune(self, statuses: Mapping[str, str]) -> list[KeptSnapshot]:
        """While the store is over ``max_bytes``, remove the snapshots of
        strategies that are retired or no longer registered (``statuses``
        maps every registered strategy id to its status), oldest first.
        Active and shadow strategies keep theirs. The removed snapshots."""
        removed: list[KeptSnapshot] = []
        with self._lock:
            candidates = [
                k for k in self.all() if statuses.get(k.strategy_id) not in _KEPT_STATUSES
            ]
            for kept in candidates:
                if self.usage_bytes() <= self.max_bytes:
                    break
                shutil.rmtree(kept.directory, ignore_errors=True)
                if kept.directory.exists():  # a file still open (Windows): next time
                    continue
                removed.append(kept)
                _log.info(
                    "lab.strategy_snapshot.pruned",
                    strategy_id=kept.strategy_id,
                    snapshot=kept.name,
                )
                parent = kept.directory.parent
                if parent.is_dir() and not any(parent.iterdir()):
                    parent.rmdir()
        return removed

    def _scan(self) -> Iterator[KeptSnapshot | None]:
        if not self.root.is_dir():
            return
        for folder in self.root.iterdir():
            if folder.is_dir():
                for directory in folder.iterdir():
                    if directory.is_dir() and not directory.name.startswith("."):
                        yield _read(directory)


def _folder(strategy_id: str) -> str:
    """A folder name for ``strategy_id``: its safe characters plus a short
    hash, so two ids never share a folder and none can leave the root."""
    slug = _UNSAFE.sub("_", strategy_id).strip("._")[:60] or "strategy"
    digest = hashlib.sha256(strategy_id.encode("utf-8")).hexdigest()[:10]
    return f"{slug}-{digest}"


def _read(directory: Path) -> KeptSnapshot | None:
    try:
        meta = json.loads((directory / KEPT_FILE).read_text(encoding="utf-8"))
        created_at = datetime.fromisoformat(str(meta["created_at"]))
        strategy_id = str(meta["strategy_id"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    path = directory / LAKE_FILE
    if not path.is_file():
        return None
    return KeptSnapshot(
        strategy_id=strategy_id,
        name=directory.name,
        path=path,
        created_at=created_at,
        fingerprint=str(meta.get("fingerprint", "")),
    )
