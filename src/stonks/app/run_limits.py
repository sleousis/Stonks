"""The time limit of a whole backtest or lab run of a code strategy
(REQ-STRAT-CODE-6, P49).

One call into the sandbox has its own limit, but a run makes thousands of
them, so a slow strategy could hold a job worker for days. Inside
:func:`code_run_limit`:

- the sandbox call in progress when the limit passes is stopped there
  (:func:`stonks.sandbox.limits.run_deadline`);
- the job is aborted like the memory guard does it: a lake query is
  interrupted, the next checkpoint (every bar, trial and test) stops the
  run, and the job ends ``failed`` with a plain sentence.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from stonks.app.errors import AppError
from stonks.core.cancel import cancellation
from stonks.logging import get_logger
from stonks.sandbox.limits import run_deadline

__all__ = ["RunTimedOut", "code_run_limit", "time_limit_message"]

_log = get_logger("stonks.app.run_limits")


class RunTimedOut(AppError):
    """A code strategy's run passed its time limit and was stopped."""


def time_limit_message(what: str, seconds: float) -> str:
    if seconds >= 3600:
        amount, unit = seconds / 3600, "hour"
    elif seconds >= 60:
        amount, unit = seconds / 60, "minute"
    else:
        amount, unit = seconds, "second"
    plural = "" if amount == 1 else "s"
    return (
        f"The {what} passed its time limit of {amount:.3g} {unit}{plural} and was stopped. "
        "Make the strategy faster, or use fewer tickers or a shorter window."
    )


@contextmanager
def code_run_limit(what: str, seconds: float, job: Any = None) -> Generator[None]:
    """Stop the block after ``seconds`` (module doc). ``job`` is the
    :class:`~stonks.app.jobs.JobContext` it runs under, if any."""
    reason = time_limit_message(what, seconds)
    deadline = time.monotonic() + seconds
    timer: threading.Timer | None = None

    def check() -> None:
        if time.monotonic() >= deadline:
            raise RunTimedOut(reason)

    if job is not None:
        timer = threading.Timer(seconds, job.request_abort, [reason])
        timer.daemon = True
        timer.start()
    try:
        with run_deadline(seconds):
            if job is None:
                with cancellation(check):
                    yield
            else:
                yield
    except Exception as exc:
        if isinstance(exc, RunTimedOut) or time.monotonic() < deadline:
            raise
        _log.warning("run.time_limit", what=what, seconds=seconds, error=str(exc))
        raise RunTimedOut(reason) from exc
    finally:
        if timer is not None:
            timer.cancel()
