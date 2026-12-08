"""Return series split at the move between paper and real money
(REQ-BOOKS-INT-1). Pure.

A portfolio's value history runs across its live stages. A paper result
must never read as a real-money result, so each change that crosses the
real-money line (``sim_paper`` or ``broker_paper`` to ``live_small``, or
back) ends one series and starts the next. Changes within one side
(``live_small`` to ``live_scale``) keep the series.

The change day belongs to both series: it is the last value of the one
that ends and the base of the one that starts, so neither series counts
the other's moves.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, TypeVar

SeriesKind = Literal["paper", "live"]
_REAL_MONEY = frozenset({"live_small", "live_scale"})
T = TypeVar("T")


@dataclass(frozen=True)
class StageEvent:
    day: date
    from_stage: str
    to_stage: str


@dataclass(frozen=True)
class Segment:
    kind: SeriesKind
    #: First day (the change day); ``None``: from the start of the history.
    start: date | None
    #: Last day (the next change day); ``None``: still running.
    end: date | None

    def holds(self, day: date) -> bool:
        """Whether ``day`` belongs to this series (the start day does, the
        end day belongs to the next one)."""
        return (self.start is None or day >= self.start) and (self.end is None or day < self.end)

    def points(self, points: Sequence[tuple[date, T]]) -> list[tuple[date, T]]:
        """The values of this series, the end day's value included as the
        last value."""
        return [
            p
            for p in points
            if (self.start is None or p[0] >= self.start) and (self.end is None or p[0] <= self.end)
        ]


def _kind(stage: str) -> SeriesKind:
    return "live" if stage in _REAL_MONEY else "paper"


def stage_segments(events: Sequence[StageEvent]) -> list[Segment]:
    """The series of a portfolio, oldest first, from its stage changes."""
    ordered = sorted(events, key=lambda e: e.day)
    kind: SeriesKind = _kind(ordered[0].from_stage) if ordered else "paper"
    start: date | None = None
    out: list[Segment] = []
    for e in ordered:
        new = _kind(e.to_stage)
        if new == kind:
            continue
        out.append(Segment(kind, start, e.day))
        kind, start = new, e.day
    out.append(Segment(kind, start, None))
    return out


def series_of(segments: Sequence[Segment], day: date) -> Segment:
    """The series ``day`` belongs to."""
    for s in segments:
        if s.holds(day):
            return s
    return segments[-1]
