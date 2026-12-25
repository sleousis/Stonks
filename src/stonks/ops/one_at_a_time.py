"""One backup or restore at a time (REQ-OPS-BAK-22).

A backup and a restore both read or write the whole data set, and two at
once would race for the same disk and the same files. :func:`exclusive`
holds an OS lock on ``.ops.lock`` in the backups folder while one runs and
leaves ``.ops.running.json`` beside it, so a second request is refused at
once with the id of the one running instead of waiting behind it.

The lock is an OS byte-range lock (:class:`stonks.store.filelock.FileLock`),
so a process that dies drops it: a crash never leaves the folder locked.
The JSON file is only a note for the refusal message. A stale one is
overwritten by the next run.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.store.filelock import FileLock

_log = get_logger("stonks.ops.one_at_a_time")

#: Held while a backup or a restore runs in the folder.
OPS_LOCK = ".ops.lock"
#: What runs there now, for the refusal message.
OPS_RUNNING = ".ops.running.json"

OperationKind = Literal["backup", "restore"]


@dataclass(frozen=True)
class RunningOperation:
    kind: str
    #: The backup being made or restored.
    id: str
    started_at: datetime | None = None
    pid: int | None = None

    def sentence(self) -> str:
        when = f", started {self.started_at:%Y-%m-%d %H:%M} UTC" if self.started_at else ""
        return f"a {self.kind} is already running ({self.id}{when}); wait for it to finish"


class OperationBusyError(RuntimeError):
    """Another backup or restore runs in the same folder."""

    def __init__(self, running: RunningOperation) -> None:
        super().__init__(running.sentence())
        self.running = running


def running_operation(root: str | Path) -> RunningOperation | None:
    """What the note in ``root`` says runs, or ``None``. Read only: it does
    not prove the lock is held."""
    try:
        data = json.loads((Path(root) / OPS_RUNNING).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        started = datetime.fromisoformat(str(data.get("started_at")))
    except ValueError:
        started = None
    pid = data.get("pid")
    return RunningOperation(
        kind=str(data.get("kind") or "backup"),
        id=str(data.get("id") or "unknown"),
        started_at=started,
        pid=pid if isinstance(pid, int) else None,
    )


@contextlib.contextmanager
def exclusive(
    root: str | Path,
    kind: OperationKind,
    ident: str,
    *,
    busy: type[OperationBusyError] = OperationBusyError,
    now: datetime | None = None,
) -> Iterator[None]:
    """Run the block as the one backup or restore in ``root``. Raises
    ``busy`` at once, naming the running one, when another holds it."""
    root = Path(root)
    lock = FileLock(root / OPS_LOCK, timeout=0)
    try:
        lock.acquire()
    except TimeoutError:
        raise busy(
            running_operation(root) or RunningOperation(kind="backup or restore", id="unknown")
        ) from None
    except OSError as exc:
        # A folder that takes no lock file (a read-only copy to restore
        # from) has no backup running in it either.
        _log.warning("ops.lock_unavailable", root=str(root), error=str(exc))
        yield
        return
    note = root / OPS_RUNNING
    try:
        started = (now or SYSTEM_CLOCK.now()).astimezone(UTC)
        record = {"kind": kind, "id": ident, "started_at": started.isoformat(), "pid": os.getpid()}
        with contextlib.suppress(OSError):  # only a note: never stops the work
            note.write_text(json.dumps(record), encoding="utf-8")
        yield
    finally:
        with contextlib.suppress(OSError):
            note.unlink(missing_ok=True)
        lock.release()
