"""When an options backtest may be called evidence (REQ-ADV-OPTDATA-12).

Option chain history is collected forward only (owner decision ADV2), so
a backtest window often holds few days of real quotes. A result counts as
evidence only when every underlying has at least ``MIN_REAL_QUOTE_DAYS``
days of real (not generated) chains inside the window. Otherwise the
result still shows, with a line saying why it is not evidence.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake

#: Days of real chains each underlying needs before a result is evidence.
MIN_REAL_QUOTE_DAYS = 60
#: The source id of generated chains.
SYNTHETIC_SOURCE = "synthetic"


@dataclass(frozen=True)
class EvidenceCheck:
    #: Real quote days of the underlying with the fewest.
    real_days: int
    minimum: int
    by_underlying: Mapping[str, int]

    @property
    def evidence(self) -> bool:
        return self.real_days >= self.minimum

    @property
    def note(self) -> str | None:
        """The line a result shows when it is not evidence."""
        if self.evidence:
            return None
        short = sorted(u for u, n in self.by_underlying.items() if n < self.minimum)
        days = "day" if self.real_days == 1 else "days"
        return (
            f"Not evidence yet: {', '.join(short)} has only {self.real_days} {days} of real "
            f"option quotes in this window, and a result needs {self.minimum}."
        )


def real_quote_days(
    lake: DuckDBLake, underlyings: Sequence[str], start: date, end: date
) -> dict[str, int]:
    """Days with a stored real (not generated) chain, per underlying."""
    if not underlyings:
        return {}
    rows = lake.con.execute(
        "SELECT underlying, COUNT(DISTINCT as_of) FROM option_quotes "
        "WHERE underlying IN (SELECT UNNEST(?)) AND as_of BETWEEN ? AND ? AND source <> ? "
        "GROUP BY underlying",
        [list(underlyings), start, end, SYNTHETIC_SOURCE],
    ).fetchall()
    found = {u: int(n) for u, n in rows}
    return {u: found.get(u, 0) for u in underlyings}


def check_evidence(
    lake: DuckDBLake,
    underlyings: Sequence[str],
    start: date,
    end: date,
    *,
    minimum: int = MIN_REAL_QUOTE_DAYS,
) -> EvidenceCheck:
    days = real_quote_days(lake, underlyings, start, end)
    return EvidenceCheck(min(days.values(), default=0), minimum, days)
