"""A time limit over a whole run of code strategy calls (REQ-STRAT-CODE-6).

``[sandbox] call_timeout_seconds`` bounds one call into the worker. A run
makes thousands of calls, so a slow strategy could still hold a worker
thread for hours. :func:`run_deadline` binds a deadline for the block:
every sandbox call inside it gets at most the time that is left, so the
call in progress when the deadline passes is stopped there and raises
:class:`~stonks.sandbox.base.SandboxTimeout`. Deadlines nest, the nearest
one wins. Like :mod:`stonks.core.cancel`, the binding is a ``ContextVar``
and does not cross into other threads or processes.
"""

from __future__ import annotations

import time
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

__all__ = ["deadline_passed", "run_deadline", "time_left"]

_DEADLINE: ContextVar[float | None] = ContextVar("stonks_sandbox_deadline", default=None)


@contextmanager
def run_deadline(seconds: float) -> Generator[None]:
    """Every sandbox call in the block ends within ``seconds`` from now."""
    deadline = time.monotonic() + seconds
    outer = _DEADLINE.get()
    token = _DEADLINE.set(deadline if outer is None else min(outer, deadline))
    try:
        yield
    finally:
        _DEADLINE.reset(token)


def time_left() -> float | None:
    """Seconds to the deadline (never below 0), or ``None`` without one."""
    deadline = _DEADLINE.get()
    return None if deadline is None else max(0.0, deadline - time.monotonic())


def deadline_passed() -> bool:
    return time_left() == 0.0
