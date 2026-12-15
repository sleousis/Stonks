"""How much a stored statement value can be trusted (REQ-LEAD-HIST-1, P12).

Every version of a statement row carries one evidence grade:

- ``as_filed``: read from the filing itself (a source that parses the
  filing, not a vendor's restated database);
- ``seen_live``: Stonks stored it within :data:`SEEN_LIVE_DAYS` days of its
  filing date, so a later correction could not be in it yet;
- ``loaded_later``: stored later than that, so it may hold corrected
  values the market did not know on the filing date;
- ``date_assumed``: the row has no filing date, so when it became public
  is assumed.

The first two are point in time. The last two are not.

Pure functions, shared by the lake (which writes the grade on each
version) and the reports that show the mix of grades per year.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal, get_args

__all__ = [
    "EVIDENCE_GRADES",
    "POINT_IN_TIME_GRADES",
    "SEEN_LIVE_DAYS",
    "EvidenceGrade",
    "evidence_grade",
    "grade_sql",
]

EvidenceGrade = Literal["as_filed", "seen_live", "loaded_later", "date_assumed"]
EVIDENCE_GRADES: tuple[EvidenceGrade, ...] = get_args(EvidenceGrade)
#: The grades whose values a decision could have known on the filing date.
POINT_IN_TIME_GRADES: frozenset[str] = frozenset({"as_filed", "seen_live"})
#: A version stored at most this many days after its filing date was seen live.
SEEN_LIVE_DAYS = 7


def evidence_grade(
    known_at: datetime | date | None,
    filing_date: date | datetime | None,
    *,
    as_filed: bool = False,
) -> EvidenceGrade:
    """The grade of one version first seen at ``known_at`` for a row filed
    on ``filing_date`` (module doc). ``as_filed`` marks a version read from
    the filing itself."""
    if as_filed:
        return "as_filed"
    if filing_date is None:
        return "date_assumed"
    if known_at is None:
        return "loaded_later"
    seen = known_at.date() if isinstance(known_at, datetime) else known_at
    filed = filing_date.date() if isinstance(filing_date, datetime) else filing_date
    return "seen_live" if (seen - filed).days <= SEEN_LIVE_DAYS else "loaded_later"


def grade_sql(known_at: str, filing_date: str, as_filed: str = "FALSE") -> str:
    """The same rule as :func:`evidence_grade`, as a SQL ``CASE`` over the
    given expressions (DuckDB)."""
    return (
        f"CASE WHEN {as_filed} THEN 'as_filed'"
        f" WHEN {filing_date} IS NULL THEN 'date_assumed'"
        f" WHEN CAST({known_at} AS DATE) <= CAST({filing_date} AS DATE)"
        f" + INTERVAL {SEEN_LIVE_DAYS} DAY THEN 'seen_live'"
        " ELSE 'loaded_later' END"
    )
