"""The calendar periods of a portfolio report and the values inside one
(REQ-BOOKS-PNL-13). Pure.

A period is a month (``2026-03``), a quarter (``2026-Q1``) or a year
(``2026``). It opens at the last value before its first day, so a move on
the first trading day counts, and closes at the last value inside it.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

PeriodKind = Literal["month", "quarter", "year"]

#: ``2026``, ``2026-Q1`` or ``2026-03``.
PERIOD_PATTERN = r"^(19|20|21)\d{2}(-(0[1-9]|1[0-2]|Q[1-4]))?$"
_PERIOD = re.compile(PERIOD_PATTERN)


@dataclass(frozen=True)
class ReportPeriod:
    key: str
    kind: PeriodKind
    start: date
    end: date


def parse_period(key: str) -> ReportPeriod:
    """The period ``key`` names. ``ValueError`` for anything else."""
    if not _PERIOD.match(key):
        raise ValueError(f"{key!r} is not a period: use 2026-03, 2026-Q1 or 2026")
    year = int(key[:4])
    part = key[5:]
    if not part:
        return ReportPeriod(key, "year", date(year, 1, 1), date(year, 12, 31))
    if part.startswith("Q"):
        last = int(part[1]) * 3
        return ReportPeriod(
            key, "quarter", date(year, last - 2, 1), date(year, last, monthrange(year, last)[1])
        )
    month = int(part)
    return ReportPeriod(
        key, "month", date(year, month, 1), date(year, month, monthrange(year, month)[1])
    )


def period_points(
    points: Sequence[tuple[date, float]], start: date, end: date
) -> list[tuple[date, float]]:
    """The values that measure ``[start, end]``: the last one before
    ``start`` (when there is one) and every one inside. Empty when the
    period itself holds none."""
    inside = [p for p in points if start <= p[0] <= end]
    if not inside:
        return []
    return [*[p for p in points if p[0] < start][-1:], *inside]
