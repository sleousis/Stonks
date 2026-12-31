"""Where a run spends its time: reading, scoring, building orders, filling
and reporting (REQ-LEAD-SPEED-6).

A run opens a clock with :func:`measure` and marks its parts with
:func:`timed` (a ``with`` block or a decorator) or :func:`begin`. A part
inside another is counted once: a lake read while a strategy scores counts
as ``reading``, not as ``scoring``. Time in no part is ``other`` (fitting a
model, statistics).

A measured run inside another adds its split to the outer one, so a lab run
sums the backtests it ran. A worker process measures its own tasks and the
parent adds them with :func:`merge`, while :func:`waiting` keeps the wait for
them out. The split of a run on several workers is therefore work seconds
over all of them, more than the clock on the wall.

Outside :func:`measure` every call here is a no-op, and a thread that did
not open the clock never writes to it. Timing never changes a result.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Generator, Mapping
from contextlib import ContextDecorator, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, fields
from typing import Any, Literal, get_args

TimePart = Literal["reading", "scoring", "orders", "filling", "reporting", "other"]

#: Every part, in the order a run goes through them.
TIME_PARTS: tuple[TimePart, ...] = get_args(TimePart)

_now = time.perf_counter


@dataclass(frozen=True)
class TimeSplit:
    """Seconds per part of one run."""

    reading: float = 0.0
    scoring: float = 0.0
    orders: float = 0.0
    filling: float = 0.0
    reporting: float = 0.0
    other: float = 0.0

    @property
    def total(self) -> float:
        return sum(self.seconds().values())

    @property
    def slowest(self) -> TimePart | None:
        """The part that took longest, ``None`` when nothing was timed."""
        seconds = self.seconds()
        part = max(TIME_PARTS, key=lambda p: seconds[p])
        return part if seconds[part] > 0 else None

    def seconds(self) -> dict[TimePart, float]:
        return {part: float(getattr(self, part)) for part in TIME_PARTS}

    def __add__(self, more: TimeSplit) -> TimeSplit:
        return TimeSplit(**{p: s + getattr(more, p) for p, s in self.seconds().items()})

    def sentence(self) -> str:
        """The split in words, the slowest part first."""
        parts = sorted(self.seconds().items(), key=lambda p: -p[1])
        shown = [f"{name} {_words(took)}" for name, took in parts if took >= 0.0005]
        return ", ".join([_words(self.total), *shown])

    def to_dict(self) -> dict[str, float]:
        """Seconds to the millisecond, for a stored run."""
        return {part: round(seconds, 3) for part, seconds in self.seconds().items()}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> TimeSplit | None:
        """A stored split, ``None`` for one that is missing or not a split."""
        if not data:
            return None
        try:
            return cls(**{f.name: float(data[f.name]) for f in fields(cls) if f.name in data})
        except (TypeError, ValueError):
            return None


def _words(seconds: float) -> str:
    return f"{seconds * 1000:.0f} ms" if seconds < 1 else f"{seconds:.1f} s"


class RunClock:
    """The seconds of one measured run. Read it with :meth:`split`."""

    def __init__(self) -> None:
        self._seconds: dict[TimePart, float] = dict.fromkeys(TIME_PARTS, 0.0)
        #: The open parts, innermost last (``None``: waiting, not counted).
        self._open: list[TimePart | None] = ["other"]
        self._since = _now()
        self._thread = threading.get_ident()

    @property
    def mine(self) -> bool:
        return threading.get_ident() == self._thread

    def lap(self) -> None:
        """Book the time since the last lap to the innermost open part."""
        now = _now()
        part = self._open[-1]
        if part is not None:
            self._seconds[part] += now - self._since
        self._since = now

    def push(self, part: TimePart | None) -> int:
        """Open ``part``; returns the depth :meth:`pop` goes back to."""
        self.lap()
        self._open.append(part)
        return len(self._open) - 1

    def pop(self, depth: int) -> None:
        """Close every part opened since ``depth`` (an error may have left
        some open)."""
        if len(self._open) > depth:
            self.lap()
            del self._open[depth:]

    def add(self, split: TimeSplit) -> None:
        for part, seconds in split.seconds().items():
            self._seconds[part] += seconds

    def split(self) -> TimeSplit:
        return TimeSplit(**self._seconds)


_CLOCK: ContextVar[RunClock | None] = ContextVar("stonks_run_clock", default=None)


def _current() -> RunClock | None:
    clock = _CLOCK.get()
    return clock if clock is not None and clock.mine else None


@contextmanager
def measure() -> Generator[RunClock]:
    """Time the block as one run. Its split is final when the block ends, and
    is then added to the run around it, if any."""
    outer = _current()
    depth = outer.push(None) if outer is not None else 0
    clock = RunClock()
    token = _CLOCK.set(clock)
    try:
        yield clock
    finally:
        clock.lap()
        _CLOCK.reset(token)
        if outer is not None:
            outer.pop(depth)
            outer.add(clock.split())


class Stretch:
    """A part opened by :func:`begin`, until :meth:`end`."""

    __slots__ = ("_clock", "_depth")

    def __init__(self, clock: RunClock | None, part: TimePart) -> None:
        self._clock = clock
        self._depth = clock.push(part) if clock is not None else 0

    def end(self) -> None:
        if self._clock is not None:
            self._clock.pop(self._depth)
            self._clock = None


def begin(part: TimePart) -> Stretch:
    """Open ``part`` until its ``end()``, for a stretch of code that is no
    block of its own. The part around it closes it when an error skips the
    ``end()``."""
    return Stretch(_current(), part)


class timed(ContextDecorator):
    """``with timed("reading"):`` or ``@timed("reading")``."""

    def __init__(self, part: TimePart) -> None:
        self._part: TimePart = part
        self._stretch: Stretch | None = None

    def _recreate_cm(self) -> timed:
        return timed(self._part)  # one per call, so a function may recurse

    def __enter__(self) -> timed:
        self._stretch = begin(self._part)
        return self

    def __exit__(self, *exc_info: object) -> None:
        if self._stretch is not None:
            self._stretch.end()
            self._stretch = None


@contextmanager
def waiting() -> Generator[None]:
    """Leave the block out of the run's split: the run waits for work that
    is measured where it happens."""
    clock = _current()
    depth = clock.push(None) if clock is not None else 0
    try:
        yield
    finally:
        if clock is not None:
            clock.pop(depth)


def merge(split: TimeSplit) -> None:
    """Add work measured elsewhere (a worker process) to the current run."""
    clock = _current()
    if clock is not None:
        clock.add(split)
