"""Which days' exchange rates a converted figure rests on (REQ-BOOKS-X-12).

A sum over a year converts each line at its own day's rate, so one date
cannot describe it. :class:`RatesUsed` converts like
:class:`~stonks.fx.rates.FxRates` and remembers the first and last stored
day it read, so the figure can be shown with both. It also remembers the oldest rate
past its limit, so the figure can say "as of" that day (REQ-BOOKS-ST-3).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta

import numpy as np

from stonks.fx.rates import FxRates

_DAY = timedelta(days=1)

#: A stored rate more than this many business days older than the day it
#: converts is stale (REQ-BOOKS-FX-9).
MAX_RATE_AGE_DAYS = 5


def rate_age(rate_day: date, day: date) -> int:
    """How many business days (Monday to Friday) ``rate_day`` is before
    ``day``. A Friday rate is one day old on Monday and on the weekend
    still none."""
    return max(int(np.busday_count(rate_day + _DAY, day + _DAY)), 0)


def is_stale(rate_day: date | None, day: date) -> bool:
    return rate_day is not None and rate_age(rate_day, day) > MAX_RATE_AGE_DAYS


def stale_rate_day(used: Iterable[tuple[date | None, date]]) -> date | None:
    """The oldest rate day over the limit among ``(rate day, day converted)``
    pairs, or ``None`` when every rate was fresh (or none was needed)."""
    old = [r for r, day in used if r is not None and is_stale(r, day)]
    return min(old, default=None)


def day_range(days: Iterable[date | None]) -> tuple[date | None, date | None]:
    """The first and last of ``days``, skipping the empty ones."""
    known = [d for d in days if d is not None]
    return (min(known), max(known)) if known else (None, None)


class RatesUsed:
    def __init__(self, fx: FxRates) -> None:
        self._fx = fx
        self.first: date | None = None
        self.last: date | None = None
        #: The oldest rate day read past its limit, if any.
        self.stale: date | None = None

    def convert(self, amount: float, source: str, target: str, day: date) -> float | None:
        """:meth:`FxRates.convert`, remembering the rate's day."""
        value = self._fx.convert(amount, source, target, day)
        if value is not None:
            rate_day = self._fx.rate_day(source, target, day)
            self.first, self.last = day_range((self.first, self.last, rate_day))
            self.stale = day_range((self.stale, stale_rate_day([(rate_day, day)])))[0]
        return value
