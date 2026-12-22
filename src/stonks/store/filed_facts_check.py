"""The load check of stored filed figures (REQ-LEAD-HIST-10).

Compares the versions in ``filed_fact_versions`` with a reference that
holds the same filings' figures, the SEC's own financial statement data
sets (:mod:`stonks.ingest.sources.sec_data_sets`). Both come from the same
filings, so the check proves the loading, not better data.

A stored version is in scope when the reference covers its filing. It
matches when the reference holds a figure of the same filing, element,
unit, period end (rounded to the nearest month end, as the data sets do)
and length in quarters, within ``tolerance`` (0.5%) of the stored value.
The check passes at ``min_match_rate`` (99%) of the versions in scope and
lists every miss.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import pandas as pd

__all__ = ["FiledFactsCheck", "check_filed_facts", "nearest_month_end"]

#: Days in an average quarter, to turn a period's length into quarters.
_QUARTER_DAYS = 365.25 / 4
_MISS_COLUMNS = (
    "ticker",
    "line_item",
    "concept",
    "unit",
    "period_start",
    "period_end",
    "accession_number",
    "value",
    "reference_value",
    "reason",
)


@dataclass(frozen=True)
class FiledFactsCheck:
    compared: int
    matched: int
    min_match_rate: float
    #: One row per miss: ``reason`` is ``absent`` (no such figure in the
    #: reference) or ``differs`` (``reference_value`` is the nearest one).
    misses: pd.DataFrame

    @property
    def match_rate(self) -> float:
        return self.matched / self.compared if self.compared else 0.0

    @property
    def passed(self) -> bool:
        return self.compared > 0 and self.match_rate >= self.min_match_rate


def nearest_month_end(day: date) -> date:
    """``day`` rounded to the nearest month end (the data sets' ``ddate``)."""
    this_end = day.replace(day=calendar.monthrange(day.year, day.month)[1])
    last_end = day.replace(day=1) - timedelta(days=1)
    return this_end if (this_end - day) <= (day - last_end) else last_end


def _unit(text: Any) -> str:
    return "".join(ch for ch in str(text).lower() if ch.isalnum())


def _as_date(value: Any) -> date:
    return value if type(value) is date else date.fromisoformat(str(value)[:10])


def _quarters(start: Any, end: Any) -> int:
    if start is None or pd.isna(start):
        return 0
    return round((pd.Timestamp(end) - pd.Timestamp(start)).days / _QUARTER_DAYS)


def check_filed_facts(
    stored: pd.DataFrame,
    reference: Any,
    *,
    tolerance: float = 0.005,
    min_match_rate: float = 0.99,
) -> FiledFactsCheck:
    """Check ``stored`` (rows of ``filed_fact_versions``) against
    ``reference`` (a :class:`~stonks.ingest.sources.sec_data_sets.SecDataSet`
    or anything with ``filings`` and ``figures``)."""
    figures: dict[tuple[Any, ...], list[float]] = {}
    for row in reference.figures.itertuples(index=False):
        key = (
            row.accession_number,
            row.concept,
            _unit(row.unit),
            row.period_end,
            int(row.quarters),
        )
        figures.setdefault(key, []).append(float(row.value))
    scope = pd.DataFrame(stored[stored["accession_number"].isin(reference.filings)])
    matched = 0
    misses: list[dict[str, Any]] = []
    for row in scope.to_dict(orient="records"):
        key = (
            row["accession_number"],
            row["concept"],
            _unit(row["unit"]),
            nearest_month_end(_as_date(row["period_end"])),
            _quarters(row["period_start"], row["period_end"]),
        )
        value = float(row["value"])
        found = figures.get(key, [])
        if any(abs(value - ref) <= tolerance * abs(ref) for ref in found):
            matched += 1
            continue
        nearest = min(found, key=lambda ref: abs(value - ref)) if found else None
        miss = {c: row.get(c) for c in _MISS_COLUMNS}
        miss.update(reference_value=nearest, reason="differs" if found else "absent")
        misses.append(miss)
    return FiledFactsCheck(
        compared=len(scope),
        matched=matched,
        min_match_rate=min_match_rate,
        misses=pd.DataFrame(misses, columns=list(_MISS_COLUMNS)),
    )
