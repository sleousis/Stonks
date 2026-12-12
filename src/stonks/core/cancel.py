"""Ambient cancellation checkpoints for long work.

The job runner binds the running job's check for the length of its
handler::

    with cancellation(ctx.check_cancelled):   # the job runner does this
        ...
        checkpoint()                          # deep inside: raises once cancelled

Long loops (the backtest bar loop, a sweep's tasks) call
:func:`checkpoint` so a cancel, or the memory guard, stops a running job
within one step instead of only at the next tuning trial. Outside a job it
does nothing. Like :mod:`stonks.core.progress`, the binding is a
``ContextVar`` and does not cross into other threads or processes.
Standard library only.
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar


class Cancelled(BaseException):  # a signal, not an error
    """Raised by a bound check once the work was asked to stop. The job
    runner's ``JobCancelled`` is one. Code that owns a record of the work
    (an ``ingest_runs`` row) catches it to close that record as cancelled,
    then raises it again."""


_CHECK: ContextVar[Callable[[], None] | None] = ContextVar("stonks_cancel_check", default=None)


@contextmanager
def cancellation(check: Callable[[], None]) -> Generator[None]:
    """Bind ``check`` (it raises once the work should stop) for the block."""
    token = _CHECK.set(check)
    try:
        yield
    finally:
        _CHECK.reset(token)


def checkpoint() -> None:
    """Run the bound check: raises when the current job was cancelled."""
    check = _CHECK.get()
    if check is not None:
        check()
