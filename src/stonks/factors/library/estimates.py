"""Factors from analyst estimates, read point in time (REQ-LEAD-HIST-5).

Estimates are not filed, and the vendor overwrites them at each refresh.
Stonks keeps each refresh as a version stamped with the time it first saw
it (DuckDB 033), and a :class:`~stonks.store.pit.PointInTimeLake` view
returns only versions seen by the decision. So an estimate factor has no
value before the first stored version, and a backtest over older years
reads nothing rather than today's estimates.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

import pandas as pd

from stonks.factors.base import Factor, Provenance
from stonks.factors.statements import StatementFactor

#: The estimate period the revision reads: the current fiscal year.
REVISION_PERIOD = "current_year"


def eps_estimate_revision(view: Any, ticker: str, as_of: datetime) -> float | None:
    """The change of the consensus EPS estimate for the current fiscal year
    over the last 30 days, as a share of the absolute estimate 30 days ago.
    ``None`` without a stored estimate seen by ``as_of``."""
    reader = getattr(view, "get_analyst_forecasts", None)
    if not callable(reader):
        return None
    rows: Any = reader(ticker)
    if not isinstance(rows, pd.DataFrame) or rows.empty:
        return None
    rows = rows[rows["period_relative"] == REVISION_PERIOD]
    if rows.empty:
        return None
    row = rows.iloc[0]
    now, before = row.get("eps_trend_current"), row.get("eps_trend_30d_ago")
    try:
        now_value, before_value = float(now), float(before)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(now_value) and math.isfinite(before_value)) or before_value == 0:
        return None
    return (now_value - before_value) / abs(before_value)


def factors() -> list[Factor]:
    return [
        StatementFactor(
            "eps_estimate_revision",
            eps_estimate_revision,
            description="change of the consensus EPS estimate for this fiscal year over the "
            "last 30 days",
            family="estimates",
            hypothesis=(
                "Analysts revise slowly, so a stock whose earnings estimates were just "
                "raised tends to see more raises and outperform. Fails when revisions "
                "only follow the price."
            ),
            provenance=Provenance(
                "Chan, Jegadeesh and Lakonishok (1996), Momentum strategies, Journal of "
                "Finance 51(5)",
                published=1996,
                sample_start=1977,
                sample_end=1993,
                reported="stocks with the largest upward revisions beat those with the "
                "largest downward revisions over the next six months",
            ),
            tables=("analyst_forecasts",),
        )
    ]
