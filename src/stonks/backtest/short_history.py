"""Which names of a backtest hold too few bars, known before it runs
(REQ-STRAT-CAT-16).

A strategy waits until it has ``required_history_bars`` bars. A name with
fewer bars than that up to the window's end can never trade, and one with
fewer before the window's start spends the first part of it waiting.
:func:`short_history` counts both from one coverage query, so a backtest
job carries the warning from the moment it is queued. The lab run's
preflight (:mod:`stonks.lab.preflight`) checks the same thing for lab runs.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from stonks.backtest.no_trades import required_history, strategy_interval
from stonks.core.interval import Interval

__all__ = ["MAX_CHECKED_NAMES", "ShortHistory", "short_history"]

#: Queueing a job answers at once: a larger universe is not counted.
MAX_CHECKED_NAMES = 1_000
#: Names listed per group. The counts cover all of them.
_LISTED = 5


@dataclass(frozen=True)
class ShortHistory:
    """The names of a run that wait for history, or never have enough."""

    required: int
    interval: str
    start: date
    end: date
    #: Too few bars up to the end: they can never trade in this run.
    never: tuple[str, ...]
    #: Too few bars before the start: they wait inside the window.
    late: tuple[str, ...]

    def as_params(self) -> dict[str, Any]:
        """JSON for the job's parameters."""
        return {
            "required": self.required,
            "interval": self.interval,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "never": list(self.never[:_LISTED]),
            "n_never": len(self.never),
            "late": list(self.late[:_LISTED]),
            "n_late": len(self.late),
        }


def short_history(
    strategy: Any,
    lake: Any,
    universe: Sequence[str],
    interval: Interval,
    start: date,
    end: date,
) -> ShortHistory | None:
    """The names of ``universe`` with too little history for ``strategy``
    over ``start`` to ``end``, ``None`` when every one has enough. A name
    with no bars at all is left out: that is missing data, not a short
    history, and the result says so itself."""
    required = required_history(strategy)
    names = list(dict.fromkeys(universe))
    if required <= 1 or not names or len(names) > MAX_CHECKED_NAMES:
        return None
    reads = strategy_interval(strategy, interval)
    cov = lake.bar_coverage(names, reads, start, end)
    never: list[str] = []
    late: list[str] = []
    for ticker, inside, before in zip(cov["ticker"], cov["n_window"], cov["n_before"], strict=True):
        if int(inside) + int(before) < required:
            never.append(str(ticker))
        elif int(before) + 1 < required:  # the first bar of the window counts too
            late.append(str(ticker))
    if not never and not late:
        return None
    return ShortHistory(required, reads.code, start, end, tuple(never), tuple(late))
