"""Return figures that say what they are (REQ-BOOKS-PNL-10, GIPS).

A bare "+4.2%" can be time or money weighted, over a week or a decade, per
year or not. Every return Stonks shows carries its method (TWR or MWR), the
first and last date it covers, and the word "annualized" only when it is a
rate per year. The console, the CSV files and the MCP tools all read the
label made here, so they cannot disagree.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date

from stonks.insights.models import MonthlyReturn, ReturnFigure, ReturnMethod
from stonks.insights.returns import (
    Flow,
    month_window,
    monthly_twr,
    mwr,
    mwr_is_annualized,
    twr,
    unconfirmed,
)


def return_label(method: ReturnMethod, start: date, end: date, *, annualized: bool = False) -> str:
    """``"MWR 2025-01-02 to 2026-07-02, annualized"``."""
    tail = ", annualized" if annualized else ""
    return f"{method} {start.isoformat()} to {end.isoformat()}{tail}"


def return_figure(
    method: ReturnMethod,
    value: float | None,
    start: date,
    end: date,
    *,
    annualized: bool = False,
) -> ReturnFigure | None:
    """The labelled figure, or ``None`` without a finite value."""
    if value is None or not math.isfinite(value):
        return None
    return ReturnFigure(
        method=method,
        value=value,
        start_day=start,
        end_day=end,
        annualized=annualized,
        label=return_label(method, start, end, annualized=annualized),
    )


def return_figures(
    points: Sequence[tuple[date, float]], flows: Sequence[Flow]
) -> list[ReturnFigure]:
    """The TWR and the MWR over all of ``points``, each labelled. A figure
    that cannot be measured is left out, never shown as 0."""
    if len(points) < 2:
        return []
    start, end = points[0][0], points[-1][0]
    found = (
        return_figure("TWR", twr(points, flows), start, end),
        return_figure(
            "MWR", mwr(points, flows), start, end, annualized=bool(mwr_is_annualized(points))
        ),
    )
    return [f for f in found if f is not None]


def monthly_returns(
    points: Sequence[tuple[date, float]], flows: Sequence[Flow]
) -> list[MonthlyReturn]:
    """The time-weighted return of each month with the dates it covers."""
    out: list[MonthlyReturn] = []
    for month, value in monthly_twr(points, flows):
        known = value is not None and math.isfinite(value)
        window = month_window(points, month) if known else None
        out.append(
            MonthlyReturn(
                month=month,
                value=value if known else None,
                start_day=window[0] if window else None,
                end_day=window[1] if window else None,
                not_final=bool(window and unconfirmed([(window[0], 0.0), (window[1], 0.0)], flows)),
            )
        )
    return out
