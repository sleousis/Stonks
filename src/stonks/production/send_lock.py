"""One sender per portfolio at a time.

Every order goes out under its portfolio's send lock
(:func:`stonks.execution.send.send_one`). The submit pass holds it for the
whole pass, so two passes (the scheduled ``live_submit`` and a console "send
due tickets", say) never work the same tickets at once. The kill switch takes the same lock after its
first sweep: it waits for a send in flight to end, then sweeps again, so an
order that left during the press is cancelled too. Reconciliation leaves a
``pending`` row alone while another holder is sending for its portfolio.

The lock is a lease row in ``send_locks`` (state migration 127), so it holds
across processes. A lease ends at ``expires_at``: a holder that died frees it
by itself, and the holder renews it before each send. Taking the lock never
waits longer than asked (P49). Re-entrant inside one thread or task.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.send_lock")

#: How long a lease lasts unless renewed. A send renews it first.
LEASE = timedelta(minutes=5)
#: How long the kill switch waits for a send in flight before it sweeps
#: anyway and leaves what is left to the ``halt_cancels`` job.
KILL_WAIT_SECONDS = 30.0
#: How long one order waits for another sender of its portfolio.
SEND_WAIT_SECONDS = 10.0
#: How often a waiting taker looks again.
POLL_SECONDS = 0.1

#: The leases this thread or task holds: portfolio id to holder token.
_held: ContextVar[dict[str, str] | None] = ContextVar("send_locks_held", default=None)


def _now() -> datetime:
    return SYSTEM_CLOCK.now()


def _iso(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="microseconds")


def _try_take(state: SqliteState, portfolio_id: str, token: str, lease: timedelta) -> bool:
    now = _now()
    with state.transaction():
        state.execute(
            "DELETE FROM send_locks WHERE portfolio_id = ? AND expires_at < ?",
            [portfolio_id, _iso(now)],
        )
        cur = state.execute(
            "INSERT OR IGNORE INTO send_locks (portfolio_id, holder, acquired_at, expires_at)"
            " VALUES (?, ?, ?, ?)",
            [portfolio_id, token, _iso(now), _iso(now + lease)],
        )
    return cur.rowcount == 1


def _release(state: SqliteState, portfolio_id: str, token: str) -> None:
    try:
        with state.transaction():
            state.execute(
                "DELETE FROM send_locks WHERE portfolio_id = ? AND holder = ?",
                [portfolio_id, token],
            )
    except Exception as exc:  # the lease runs out by itself
        _log.warning("send_lock.release_failed", portfolio_id=portfolio_id, error=str(exc))


@contextmanager
def send_lock(
    state: SqliteState,
    portfolio_id: str,
    *,
    wait: float = 0.0,
    lease: timedelta = LEASE,
) -> Iterator[bool]:
    """Hold ``portfolio_id``'s send lock for the block. Yields whether it
    was taken: ``False`` once ``wait`` seconds passed with another holder,
    and the block then runs without it. Never raises for the lock itself."""
    held = _held.get() or {}
    if portfolio_id in held:
        yield True
        return
    token = uuid.uuid4().hex
    deadline = time.monotonic() + max(wait, 0.0)
    taken = False
    while True:
        try:
            taken = _try_take(state, portfolio_id, token, lease)
        except Exception as exc:
            _log.warning("send_lock.take_failed", portfolio_id=portfolio_id, error=str(exc))
            taken = False
        if taken or time.monotonic() >= deadline:
            break
        time.sleep(POLL_SECONDS)
    if not taken:
        _log.warning("send_lock.busy", portfolio_id=portfolio_id, waited=wait)
        yield False
        return
    reset = _held.set({**held, portfolio_id: token})
    try:
        yield True
    finally:
        _held.reset(reset)
        _release(state, portfolio_id, token)


def renew(state: SqliteState, portfolio_id: str, *, lease: timedelta = LEASE) -> None:
    """Push the lease this context holds on ``portfolio_id`` forward (before
    each send). A no-op when it holds none. Never raises."""
    token = (_held.get() or {}).get(portfolio_id)
    if token is None:
        return
    try:
        with state.transaction():
            state.execute(
                "UPDATE send_locks SET expires_at = ? WHERE portfolio_id = ? AND holder = ?",
                [_iso(_now() + lease), portfolio_id, token],
            )
    except Exception as exc:
        _log.warning("send_lock.renew_failed", portfolio_id=portfolio_id, error=str(exc))


def sending_elsewhere(state: SqliteState, portfolio_id: str | None) -> bool:
    """Another holder than this context has a live lease on
    ``portfolio_id``: a send may be in flight there."""
    if portfolio_id is None:
        return False
    try:
        rows = state.sql(
            "SELECT holder FROM send_locks WHERE portfolio_id = ? AND expires_at >= ?",
            [portfolio_id, _iso(_now())],
        )
    except Exception:  # a state store before migration 127
        return False
    if not rows:
        return False
    return rows[0]["holder"] != (_held.get() or {}).get(portfolio_id)
