"""A time bound for one piece of work that a blocking call can hold.

::

    with time_limit(2.0, lake.interrupt):
        run_screen(lake, ...)          # raises TimeLimitExceeded after 2 s

A watchdog thread calls ``interrupt`` (for a lake: stop the running query)
once the time is up, and again every :data:`INTERRUPT_EVERY` seconds until
the block ends, because an interrupt that lands between two queries stops
nothing. Pure Python work inside the block is not stopped by the interrupt,
so a block that comes back late raises too: a caller never takes a late or
cut-off answer for a complete one. Standard library only.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager

__all__ = ["INTERRUPT_EVERY", "TimeLimitExceeded", "time_limit"]

#: Seconds between two interrupts of a block that is over its time.
INTERRUPT_EVERY = 0.05


class TimeLimitExceeded(Exception):
    """The block did not finish within ``seconds``."""

    def __init__(self, seconds: float) -> None:
        super().__init__(f"it did not finish within {seconds:g} seconds")
        self.seconds = seconds


@contextmanager
def time_limit(seconds: float, interrupt: Callable[[], None]) -> Generator[None]:
    """Stop the block after ``seconds`` and raise :class:`TimeLimitExceeded`.
    An error the block raised before its time was up passes unchanged, and
    so does a ``BaseException`` (a cancelled job). ``interrupt`` is never
    called after the block. The clock says whether the block was late, not
    the watchdog: on a busy machine its thread can wake after the block ends."""
    done = threading.Event()
    deadline = time.monotonic() + seconds

    def watch() -> None:
        if done.wait(seconds):
            return
        while not done.is_set():
            interrupt()
            done.wait(INTERRUPT_EVERY)

    dog = threading.Thread(target=watch, name="stonks-time-limit", daemon=True)
    dog.start()
    try:
        yield
    except Exception as exc:
        if time.monotonic() >= deadline:
            raise TimeLimitExceeded(seconds) from exc
        raise
    else:
        late = time.monotonic() >= deadline
    finally:
        done.set()
        dog.join()
    if late:
        raise TimeLimitExceeded(seconds)
