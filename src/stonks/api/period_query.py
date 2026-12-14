"""Query parameters the period report and the insights routes share."""

from __future__ import annotations

from typing import Annotated

from fastapi import Query

from stonks.insights.period_report import PERIOD_PATTERN

PeriodQuery = Annotated[
    str,
    Query(
        pattern=PERIOD_PATTERN,
        description="A month (2026-03), a quarter (2026-Q1) or a year (2026).",
    ),
]

BenchmarkQuery = Annotated[
    str | None,
    Query(
        max_length=32,
        pattern=r"^[A-Za-z0-9_.\-]+$",
        description="Ticker returns and beta are measured against. Default SPY.US.",
    ),
]
