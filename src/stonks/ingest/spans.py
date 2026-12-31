"""Date ranges cut to what one vendor request may span.

A source says how many days one intraday request may cover
(:meth:`~stonks.ingest.sources.base.DataSource.intraday_span_days`). The
ensure and the ingest pipeline both cut longer ranges here, so neither asks
for more than the vendor answers.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta

from stonks.core.interval import Interval
from stonks.ingest.sources.base import DataSource

DateRange = tuple[date, date]


def split_ranges(ranges: Iterable[DateRange], days: int) -> list[DateRange]:
    """``ranges`` cut into pieces of at most ``days`` calendar days each
    (both ends included), in order and without holes."""
    out: list[DateRange] = []
    for since, until in ranges:
        while since <= until:
            end = min(until, since + timedelta(days=days - 1))
            out.append((since, end))
            since = end + timedelta(days=1)
    return out


def intraday_ranges(
    source: DataSource, interval: Interval, ranges: Iterable[DateRange]
) -> list[DateRange]:
    """``ranges`` as ``source`` can be asked for them, one request each."""
    span = source.intraday_span_days(interval)
    return split_ranges(ranges, span) if span else list(ranges)


def intraday_requests(
    source: DataSource, interval: Interval, since: date | None, until: date | None, today: date
) -> list[tuple[date | None, date | None]]:
    """The requests that cover ``[since, until]``, oldest first. A range with
    no end runs to ``today``: a vendor counts the days of an open request up
    to now. With no start the vendor picks its own, so nothing is cut."""
    if since is None or source.intraday_span_days(interval) is None:
        return [(since, until)]
    return [*intraday_ranges(source, interval, [(since, until or today)])] or [(since, until)]
