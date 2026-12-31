"""Owners of ``ingest_runs`` rows, and recovery of rows a dead process left.

The ingest pipeline closes its row in a ``finally``. A process killed hard
(task manager, an out-of-memory kill, a native crash) never gets there, so
its row stayed ``running`` for ever: the stuck data updates check failed
on every health run and its operational halt blocked every buy (seen on
2026-12-06 with 94 such rows).

Every row now names its owner (``"<host>:<pid>@<start>"``, lake migration
029; see :mod:`stonks.processes`) and
carries a heartbeat the pipeline moves as it makes progress. A row is an
orphan when its owner is gone:

- it names no owner (written before owners were recorded);
- its owner is a process on this host that no longer runs (or whose pid
  now belongs to a process that started later);
- its owner is this process, which no longer runs it;
- its owner is another host and the row is older than
  :data:`FOREIGN_RUN_MAX_AGE`.

:func:`recover_interrupted_ingest_runs` closes orphans as ``interrupted``.
DuckDB lets one process write a lake file at a time, so the caller (the
process holding the write connection) can never close a live run of
another process: no other process can be writing.
"""

from __future__ import annotations

import os
import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.processes import owner_alive, parse_owner

if TYPE_CHECKING:
    from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.store.ingest_runs")

#: ``ingest_runs.status`` of a row closed by recovery.
INTERRUPTED_STATUS = "interrupted"
#: A running row owned by another host is taken for dead after this long.
FOREIGN_RUN_MAX_AGE = timedelta(hours=12)

#: ``(lake file, run id)`` of the runs this process has open right now.
_LIVE: set[tuple[str, int]] = set()
_LIVE_LOCK = threading.Lock()


def _key(lake_path: Any, run_id: int) -> tuple[str, int]:
    # one spelling per file, however a caller wrote the path
    return (os.path.normcase(os.path.abspath(str(lake_path))), int(run_id))


def mark_live(lake_path: Any, run_id: int) -> None:
    with _LIVE_LOCK:
        _LIVE.add(_key(lake_path, run_id))


def mark_done(lake_path: Any, run_id: int) -> None:
    with _LIVE_LOCK:
        _LIVE.discard(_key(lake_path, run_id))


def is_live_here(lake_path: Any, run_id: int) -> bool:
    with _LIVE_LOCK:
        return _key(lake_path, run_id) in _LIVE


def _utc(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        stamp = value.to_pydatetime() if hasattr(value, "to_pydatetime") else value
    except (TypeError, ValueError):
        return None
    if not isinstance(stamp, datetime):
        return None
    return stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp


def owner_gone(
    lake_path: Any,
    run_id: int,
    owner: str | None,
    started_at: Any,
    now: datetime,
) -> bool:
    """Whether the process that opened a running row no longer runs it."""
    parsed = parse_owner(owner if isinstance(owner, str) else None)
    if parsed is None:
        return True
    alive = owner_alive(owner if isinstance(owner, str) else None)
    if alive is not None:  # an owner on this host
        if alive and parsed[1] == os.getpid():
            return not is_live_here(lake_path, run_id)
        return not alive
    started = _utc(started_at)
    return started is None or now - started > FOREIGN_RUN_MAX_AGE


def _interrupted_error(owner: str | None, heartbeat: datetime | None) -> str:
    parsed = parse_owner(owner)
    who = f"process {parsed[1]}" if parsed else "the process that ran it"
    last = f", last progress {heartbeat:%Y-%m-%d %H:%M} UTC" if heartbeat else ""
    return f"interrupted: {who} stopped before the data update finished{last}"


def recover_interrupted_ingest_runs(lake: DuckDBLake, *, now: datetime | None = None) -> list[int]:
    """Close every ``running`` row whose owner is gone as ``interrupted``.

    Safe to call at any time from the process holding the lake for
    writing: at start, and as a sweep before the health checks. A no-op
    on a read-only lake. Returns the closed ids."""
    if getattr(lake, "read_only", False):
        return []
    clock = now or SYSTEM_CLOCK.now()
    rows = lake.con.execute(
        "SELECT id, owner, started_at, heartbeat_at FROM ingest_runs"
        " WHERE status = 'running' ORDER BY id"
    ).fetchall()
    path = lake.path
    closed: list[int] = []
    for run_id, owner, started_at, heartbeat_at in rows:
        if not owner_gone(path, run_id, owner, started_at, clock):
            continue
        lake.con.execute(
            "UPDATE ingest_runs SET status = ?, finished_at = ?, error = ?"
            " WHERE id = ? AND status = 'running'",
            [
                INTERRUPTED_STATUS,
                clock,
                _interrupted_error(owner, _utc(heartbeat_at) or _utc(started_at)),
                run_id,
            ],
        )
        closed.append(int(run_id))
    if closed:
        _log.warning("ingest.recovered_interrupted", run_ids=closed, count=len(closed))
    return closed
