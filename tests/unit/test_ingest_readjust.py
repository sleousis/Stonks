"""Adjustment drift on every daily writer (BE-09, BE-36).

A dividend or split makes the vendor restate ``adj_close`` of every older
bar. A writer that refetches only the last few days must bring the older
stored bars onto the same basis, or momentum and volatility see a fake
jump at the seam."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from stonks.ingest.ensure import DataEnsurer, EnsureSettings
from stonks.ingest.metadata_bundle import CompanyData
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.schemas import RawPriceBar
from stonks.ingest.sources.base import DataSourceError
from tests.fixtures.universes import FakeListingSource, seed_daily_bars


def _bar(day: date, close: float, adj: float) -> RawPriceBar:
    return RawPriceBar(
        ticker="A.US",
        date=day,
        open=close,
        high=close * 1.01,
        low=close * 0.99,
        close=close,
        adj_close=adj,
        volume=1000,
    )


def _days(start: date, end: date) -> list[date]:
    return [d.date() for d in pd.bdate_range(start, end)]


def _adj(lake) -> pd.Series:
    frame = lake.get_prices("A.US", date(2000, 1, 1), date(2100, 1, 1))
    return frame.set_index("date")["adj_close"]


def _clock():
    return datetime(2025, 6, 21, 12, tzinfo=UTC)


def _dividend_source() -> FakeListingSource:
    # a 2% dividend on 06-16: the vendor restates every older bar to 98
    served = [_bar(d, 100.0, 98.0 if d < date(2025, 6, 16) else 100.0) for d in _days(
        date(2025, 6, 2), date(2025, 6, 20)
    )]  # fmt: skip
    return FakeListingSource(prices={"A.US": served})


def test_a_daily_run_over_a_restated_overlap_readjusts_older_bars(lake):
    seed_daily_bars(lake, "A.US", date(2025, 6, 2), date(2025, 6, 13), close=100.0)
    result = IngestPipeline(_dividend_source(), lake, clock=_clock).run_prices(
        ["A.US"], since=date(2025, 6, 11), until=date(2025, 6, 20)
    )
    adj = _adj(lake)
    assert adj[date(2025, 6, 2)] == pytest.approx(98.0)
    assert adj[date(2025, 6, 10)] == pytest.approx(98.0)
    assert adj[date(2025, 6, 13)] == pytest.approx(98.0)
    assert adj[date(2025, 6, 16)] == pytest.approx(100.0)
    assert result.quality is not None
    assert result.quality["readjusted"] == {"A.US": pytest.approx(0.98)}


def test_a_daily_run_with_a_matching_overlap_leaves_older_bars_alone(lake):
    seed_daily_bars(lake, "A.US", date(2025, 6, 2), date(2025, 6, 13), close=100.0)
    served = [_bar(d, 100.0, 100.0) for d in _days(date(2025, 6, 2), date(2025, 6, 20))]
    IngestPipeline(FakeListingSource(prices={"A.US": served}), lake, clock=_clock).run_prices(
        ["A.US"], since=date(2025, 6, 11), until=date(2025, 6, 20)
    )
    assert set(_adj(lake).round(6)) == {100.0}


class _DownActions(FakeListingSource):
    """Prices answer, the splits and dividends do not."""

    def fetch_company_data(self, ticker, parts):
        raise DataSourceError("the vendor timed out")


class _GoodActions(FakeListingSource):
    def fetch_company_data(self, ticker, parts):
        return CompanyData()


def _day(n: int):
    return lambda: datetime(2025, 6, n, 23, tzinfo=UTC)


def _prices(lake, until: int):
    return IngestPipeline(_dividend_source(), lake, clock=_day(until)).run_prices(
        ["A.US"], since=date(2025, 6, 11), until=date(2025, 6, until)
    )


def test_the_rescale_waits_on_a_day_the_actions_fetch_failed(lake):
    """REQ-DATA-ADJ-6: the stored bars keep their basis that day, the new
    ones are stored on the same one, and the next day brings all over."""
    seed_daily_bars(lake, "A.US", date(2025, 6, 2), date(2025, 6, 13), close=100.0)
    down = IngestPipeline(_DownActions(), lake, clock=_day(19))
    assert down.run_company_data(["A.US"], ("dividends", "splits")).status == "error"

    held = _prices(lake, 19)
    adj = _adj(lake)
    assert adj[date(2025, 6, 2)] == pytest.approx(100.0)
    assert adj[date(2025, 6, 13)] == pytest.approx(100.0)
    # one basis: the dividend still shows as the same 2% step
    assert adj[date(2025, 6, 13)] / adj[date(2025, 6, 16)] == pytest.approx(0.98)
    assert held.quality is not None
    assert held.quality["readjusted"] == {}
    assert held.quality["adjustment_held"] == {"A.US": pytest.approx(0.98)}

    moved = _prices(lake, 20)
    adj = _adj(lake)
    assert adj[date(2025, 6, 2)] == pytest.approx(98.0)
    assert adj[date(2025, 6, 13)] == pytest.approx(98.0)
    assert adj[date(2025, 6, 16)] == pytest.approx(100.0)
    assert adj[date(2025, 6, 20)] == pytest.approx(100.0)
    assert moved.quality is not None
    assert moved.quality["readjusted"] == {"A.US": pytest.approx(0.98)}


def test_a_good_actions_fetch_the_same_day_lets_the_rescale_run(lake):
    seed_daily_bars(lake, "A.US", date(2025, 6, 2), date(2025, 6, 13), close=100.0)
    for source in (_DownActions(), _GoodActions()):
        IngestPipeline(source, lake, clock=_day(19)).run_company_data(["A.US"], ("splits",))
    _prices(lake, 19)
    assert _adj(lake)[date(2025, 6, 2)] == pytest.approx(98.0)


def test_a_failed_fetch_of_other_parts_holds_nothing(lake):
    seed_daily_bars(lake, "A.US", date(2025, 6, 2), date(2025, 6, 13), close=100.0)
    IngestPipeline(_DownActions(), lake, clock=_day(19)).run_company_data(["A.US"], ("news",))
    _prices(lake, 19)
    assert _adj(lake)[date(2025, 6, 2)] == pytest.approx(98.0)


def test_a_batch_that_fills_a_hole_moves_the_newer_bars_too(lake):
    """Stored: two weeks with 06-10 missing. The batch is that day and the
    day before it, on the basis of a dividend paid after the last bar."""
    seed_daily_bars(lake, "A.US", date(2025, 6, 2), date(2025, 6, 13), close=100.0)
    lake.con.execute("DELETE FROM bars WHERE CAST(timestamp AS DATE) = DATE '2025-06-10'")
    served = [_bar(d, 100.0, 98.0) for d in (date(2025, 6, 9), date(2025, 6, 10))]
    IngestPipeline(FakeListingSource(prices={"A.US": served}), lake, clock=_clock).run_prices(
        ["A.US"], until=date(2025, 6, 10)
    )
    assert set(_adj(lake).round(6)) == {98.0}
    assert len(_adj(lake)) == 10


def test_a_filled_hole_waits_for_the_actions_too(lake):
    """REQ-DATA-ADJ-6: the bars on both sides of the hole keep their basis
    that day and the filled day joins them on it. The next run moves all."""
    seed_daily_bars(lake, "A.US", date(2025, 6, 2), date(2025, 6, 13), close=100.0)
    lake.con.execute("DELETE FROM bars WHERE CAST(timestamp AS DATE) = DATE '2025-06-10'")
    IngestPipeline(_DownActions(), lake, clock=_day(19)).run_company_data(["A.US"], ("splits",))
    served = [_bar(d, 100.0, 98.0) for d in (date(2025, 6, 9), date(2025, 6, 10))]

    def fill(day: int):
        source = FakeListingSource(prices={"A.US": served})
        return IngestPipeline(source, lake, clock=_day(day)).run_prices(
            ["A.US"], until=date(2025, 6, 10)
        )

    held = fill(19)
    assert len(_adj(lake)) == 10
    assert set(_adj(lake).round(6)) == {100.0}
    assert held.quality is not None
    assert held.quality["adjustment_held"] == {"A.US": pytest.approx(0.98)}
    fill(20)
    assert set(_adj(lake).round(6)) == {98.0}


def test_each_bar_follows_the_overlap_next_to_it(lake):
    """The bars after the hole are on the new basis already, and the batch
    shows it with a day from their side."""
    seed_daily_bars(lake, "A.US", date(2025, 6, 2), date(2025, 6, 9), close=100.0)
    newer = [_bar(d, 100.0, 98.0) for d in _days(date(2025, 6, 11), date(2025, 6, 13))]
    IngestPipeline(FakeListingSource(prices={"A.US": newer}), lake, clock=_clock).run_prices(
        ["A.US"]
    )
    served = [_bar(date(2025, 6, d), 100.0, 98.0) for d in (9, 10, 11)]
    IngestPipeline(FakeListingSource(prices={"A.US": served}), lake, clock=_clock).run_prices(
        ["A.US"]
    )
    assert set(_adj(lake).round(6)) == {98.0}


def test_readjust_can_be_turned_off(lake):
    seed_daily_bars(lake, "A.US", date(2025, 6, 2), date(2025, 6, 13), close=100.0)
    IngestPipeline(_dividend_source(), lake, clock=_clock, adjustment_tolerance=None).run_prices(
        ["A.US"], since=date(2025, 6, 11), until=date(2025, 6, 20)
    )
    assert _adj(lake)[date(2025, 6, 2)] == pytest.approx(100.0)


def test_fallback_rows_are_checked_for_drift_too(lake):
    """BE-36: the primary is down for A.US and the fallback serves the gap
    (more than the overlap) on the new basis; the older bars follow."""
    seed_daily_bars(lake, "A.US", date(2025, 6, 2), date(2025, 6, 13), close=100.0)
    primary = FakeListingSource(prices={}, failing=["A.US"])
    fallback = _dividend_source()
    fallback.source_id = "yahoo"

    def factory(src, lk):
        return IngestPipeline(src, lk, fallback=fallback, clock=_clock)

    report = DataEnsurer(
        lake, primary, EnsureSettings(), pipeline_factory=factory, today=date(2025, 6, 21)
    ).ensure(["A.US"], date(2025, 6, 2), date(2025, 6, 20))
    assert report.tickers_fetched == 1
    adj = _adj(lake)
    assert adj[date(2025, 6, 2)] == pytest.approx(98.0)
    assert adj[date(2025, 6, 16)] == pytest.approx(100.0)


def test_a_row_with_null_prices_never_overwrites_a_bar_with_quality_off(lake):
    """BE-37: with the checker off, a vendor row with missing prices is
    dropped (and logged), never stored over a good bar."""
    from stonks.ingest.quality import BarQualityChecker
    from stonks.ingest.quality_config import DataQualityConfig

    seed_daily_bars(lake, "A.US", date(2025, 6, 2), date(2025, 6, 13), close=100.0)
    empty = RawPriceBar(
        ticker="A.US", date=date(2025, 6, 13), open=None, high=None, low=None,
        close=None, adj_close=None, volume=None,
    )  # fmt: skip
    result = IngestPipeline(
        FakeListingSource(prices={"A.US": [empty]}),
        lake,
        quality=BarQualityChecker(DataQualityConfig(enabled=False)),
        clock=_clock,
    ).run_prices(["A.US"], since=date(2025, 6, 13), until=date(2025, 6, 13))
    assert result.status == "ok"
    stored = lake.get_prices("A.US", date(2025, 6, 13), date(2025, 6, 13))
    assert stored["close"].tolist() == [pytest.approx(100.0)]
