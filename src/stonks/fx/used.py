"""Which days' exchange rates a converted figure rests on (REQ-BOOKS-X-12).

A sum over a year converts each line at its own day's rate, so one date
cannot describe it. :class:`RatesUsed` converts like
:class:`~stonks.fx.rates.FxRates` and remembers the first and last stored
day it read, so the figure can be shown with both.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from stonks.fx.rates import FxRates


def day_range(days: Iterable[date | None]) -> tuple[date | None, date | None]:
    """The first and last of ``days``, skipping the empty ones."""
    known = [d for d in days if d is not None]
    return (min(known), max(known)) if known else (None, None)


class RatesUsed:
    def __init__(self, fx: FxRates) -> None:
        self._fx = fx
        self.first: date | None = None
        self.last: date | None = None

    def convert(self, amount: float, source: str, target: str, day: date) -> float | None:
        """:meth:`FxRates.convert`, remembering the rate's day."""
        value = self._fx.convert(amount, source, target, day)
        if value is not None:
            self.first, self.last = day_range(
                (self.first, self.last, self._fx.rate_day(source, target, day))
            )
        return value
