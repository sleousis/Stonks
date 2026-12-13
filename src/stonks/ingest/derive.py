"""Every bar interval of a ticker: the native fetches, then the derived
intervals. ``stonks ingest all-intervals`` and the app's ``all_intervals``
ingest run the same code."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date
from typing import TYPE_CHECKING

from stonks.core.interval import Interval
from stonks.ingest.pipeline import IngestPipeline, IngestRunResult

if TYPE_CHECKING:
    from stonks.store.lake import DuckDBLake

NATIVE_INTRADAY: tuple[Interval, ...] = (Interval.HOUR_1, Interval.MIN_5, Interval.MIN_1)

#: ``(source, target)``: each target from the finest stored source that is
#: strictly finer than it.
DERIVATIONS: tuple[tuple[Interval, Interval], ...] = (
    (Interval.HOUR_1, Interval.HOUR_4),
    (Interval.HOUR_1, Interval.HOUR_6),
    (Interval.HOUR_1, Interval.HOUR_12),
    (Interval.DAY_1, Interval.DAY_3),
    (Interval.DAY_1, Interval.DAY_5),
    (Interval.DAY_1, Interval.WEEK_1),
    (Interval.DAY_1, Interval.MONTH_1),
    (Interval.DAY_1, Interval.MONTH_6),
    (Interval.DAY_1, Interval.YEAR_1),
    (Interval.DAY_1, Interval.YEAR_5),
)


def ingest_all_intervals(
    pipeline: IngestPipeline,
    lake: DuckDBLake,
    tickers: Sequence[str],
    *,
    since: date | None = None,
    until: date | None = None,
    intraday_since: date | None = None,
    on_step: Callable[[str], None] = lambda _line: None,
    on_result: Callable[[IngestRunResult], None] = lambda _result: None,
    on_failure: Callable[[str], None] = lambda _line: None,
) -> list[IngestRunResult]:
    """Daily bars, the native intraday bars, then every derived interval. A
    derived interval that fails is reported and the rest go on."""
    results: list[IngestRunResult] = []

    def keep(result: IngestRunResult) -> None:
        results.append(result)
        on_result(result)

    on_step("fetching 1d")
    keep(pipeline.run_prices(tickers, since=since, until=until))
    for interval in NATIVE_INTRADAY:
        on_step(f"fetching {interval.code}")
        keep(
            pipeline.run_intraday_bars(
                tickers, interval, since=intraday_since or since, until=until
            )
        )
    for source, target in DERIVATIONS:
        on_step(f"aggregating {source.code} → {target.code}")
        for ticker in tickers:
            try:
                lake.aggregate_bars(ticker, source, target)
            except Exception as exc:
                on_failure(f"aggregate {source.code}→{target.code} for {ticker} failed: {exc}")
    return results
