"""Ingest reports live progress (docs/design/live-progress.md, 4.2): one
"Fetching" step counted in tickers, its detail the ticker at work and the
soft fails so far. Failed tickers stay soft fails."""

from __future__ import annotations

from datetime import date

from stonks.core.progress import ProgressTracker, tracking
from stonks.ingest.pipeline import IngestPipeline
from tests.integration.test_ingest_pipeline import FakeDataSource, _bar


def test_fetching_counts_tickers_and_names_the_soft_fails(lake):
    src = FakeDataSource(
        prices={
            "AAPL.US": [_bar("AAPL.US", date(2026, 4, 1))],
            "BAD.US": [],
            "MSFT.US": [_bar("MSFT.US", date(2026, 4, 1))],
        },
        fail_on={"BAD.US"},
    )
    tracker = ProgressTracker()
    tracker.start()
    with tracking(tracker):
        result = IngestPipeline(source=src, lake=lake).run_prices(
            ["AAPL.US", "BAD.US", "MSFT.US"], since=date(2026, 4, 1)
        )
    assert result.status == "partial"
    (fetch,) = tracker.snapshot()["root"]["children"]
    assert (fetch["key"], fetch["label"], fetch["unit"]) == ("fetch", "Fetching", "ticker")
    assert (fetch["done"], fetch["total"], fetch["status"]) == (3, 3, "done")
    assert fetch["detail"] == "1 failed so far"
