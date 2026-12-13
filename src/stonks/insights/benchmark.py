"""A benchmark's return over the dates of a portfolio return
(REQ-BOOKS-PNL-11, P15). Pure.

The benchmark is bought and held from the close that stands behind the
portfolio's first value to the one behind its last. Closes are adjusted, so
dividends are in, like the portfolio's own. A date with no close within
``MAX_AGE_DAYS`` before it gives no return: an old price is never passed off
as that day's.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from stonks.insights.models import PeriodPnl

#: The oldest close that still stands for a date: a long weekend and a holiday.
MAX_AGE_DAYS = 7

Closes = Sequence[tuple[date, float]]


@dataclass(frozen=True)
class BenchmarkReturn:
    start_day: date
    end_day: date
    value: float


def _close_on(closes: Closes, day: date) -> tuple[date, float] | None:
    i = bisect_right(closes, day, key=lambda c: c[0])
    if not i:
        return None
    found = closes[i - 1]
    return found if (day - found[0]).days <= MAX_AGE_DAYS and found[1] > 0 else None


def benchmark_return(closes: Closes, start: date, end: date) -> BenchmarkReturn | None:
    """The return of ``closes`` (oldest first) from ``start`` to ``end``, or
    ``None`` without a recent enough close for either date."""
    first, last = _close_on(closes, start), _close_on(closes, end)
    if first is None or last is None or first[0] >= last[0]:
        return None
    return BenchmarkReturn(first[0], last[0], last[1] / first[1] - 1.0)


def with_benchmark(rows: Sequence[PeriodPnl], closes: Closes) -> list[PeriodPnl]:
    """``rows`` with the benchmark's return over each row's own dates."""
    out: list[PeriodPnl] = []
    for row in rows:
        got = benchmark_return(closes, row.start_day, row.end_day) if row.start_day else None
        if got is None:
            out.append(row)
            continue
        out.append(
            row.model_copy(
                update={
                    "benchmark_return": got.value,
                    "benchmark_start_day": got.start_day,
                    "benchmark_end_day": got.end_day,
                }
            )
        )
    return out
