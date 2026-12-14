"""One real tick at a time per install (REQ-PORT-TICK-9, P49).

Inside ``stonks serve`` ticks already share the ``tick`` job lane, but the
CLI and the local scheduler call :func:`~stonks.production.tick.run_tick`
in their own processes. This lock covers all of them: it is an operating
system lock on a file next to ``state.sqlite``
(:class:`~stonks.store.filelock.FileLock`), so the system drops it when the
holding process exits or crashes and a killed tick never leaves it stuck.

- A real tick takes it for its whole run and waits at most
  :data:`TICK_LOCK_WAIT_SECONDS` for it. A second start is refused with
  :class:`TickRunningError`, whose message names the running tick.
- A model swap (REQ-STRAT-XA-6) takes it without waiting, so a swap never
  lands inside a running tick: it is refused and the next tick trades it.
- Dry runs never take it: they write no orders and may run beside a tick.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from stonks.store.filelock import FileLock
from stonks.store.state import SqliteState

#: How long a real tick waits for the lock (a model swap holds it briefly).
TICK_LOCK_WAIT_SECONDS = 5.0

_SUFFIX = ".tick.lock"


class TickRunningError(RuntimeError):
    """A real tick (or a model swap) holds the install's tick lock."""


def tick_lock_path(state_path: str | Path) -> Path:
    """The lock file of the install whose state file is ``state_path``."""
    path = Path(state_path)
    return path.with_name(path.name + _SUFFIX)


def running_tick(state: SqliteState) -> dict[str, Any] | None:
    """The newest ``running`` tick row (id, start, host and process), or
    ``None``. Never raises."""
    try:
        rows = state.sql(
            "SELECT id, started_at, summary_json FROM tick_runs WHERE status = 'running'"
            " ORDER BY started_at DESC, rowid DESC LIMIT 1"
        )
    except Exception:
        return None
    if not rows:
        return None
    row = rows[0]
    try:
        owner = json.loads(row["summary_json"] or "{}").get("owner")
    except (TypeError, ValueError):
        owner = None
    out: dict[str, Any] = {"tick_id": row["id"], "started_at": row["started_at"]}
    if isinstance(owner, dict):
        out["host"] = owner.get("host")
        out["pid"] = owner.get("pid")
    return out


def busy_message(state: SqliteState, *, action: str = "a tick") -> str:
    """One plain sentence: what holds the lock and what to do."""
    held = running_tick(state)
    if held is None:
        return (
            f"{action} cannot start: another tick or a model swap is running right now;"
            " try again when it ends"
        )
    where = ""
    if held.get("host") and held.get("pid"):
        where = f" in process {held['pid']} on {held['host']}"
    return (
        f"{action} cannot start: tick {held['tick_id']} is running{where}"
        f" since {held['started_at']}; try again when it ends"
    )


@contextmanager
def tick_lock(
    state: SqliteState, *, wait: float | None = None, action: str = "a tick"
) -> Iterator[None]:
    """Hold the install's tick lock for the block. Raises
    :class:`TickRunningError` (naming the running tick) when it stays held
    for ``wait`` seconds (default :data:`TICK_LOCK_WAIT_SECONDS`)."""
    timeout = TICK_LOCK_WAIT_SECONDS if wait is None else wait
    lock = FileLock(tick_lock_path(state.path), timeout=timeout)
    try:
        lock.acquire()
    except TimeoutError:
        raise TickRunningError(busy_message(state, action=action)) from None
    try:
        yield
    finally:
        lock.release()


def tick_running(state_path: str | Path) -> bool:
    """Whether a real tick (or a swap) holds the lock now. Never waits."""
    path = tick_lock_path(state_path)
    if not path.exists():
        return False
    probe = FileLock(path, timeout=0.0)
    try:
        probe.acquire()
    except TimeoutError:
        return True
    probe.release()
    return False
