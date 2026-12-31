"""A direct intraday ingest over more days than one vendor request may span
(REQ-DATA-ING-20). The fake vendor refuses a long or open request, as EODHD
does with HTTP 422. No network."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest

from stonks.core.interval import Interval
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.schemas import FinancialStatementsBundle, IntradayBar
from stonks.ingest.sources.base import DataSource, DataSourceError

FIVE = Interval.parse("5m")
TODAY = date(2026, 12, 30)
SINCE = date(2020, 10, 1)


class _Vendor(DataSource):
    """One bar at noon on the first day of each request."""

    def __init__(self, span: int | None, *, source_id: str = "fake", down_from: date | None = None):
        self.source_id = source_id
        self._span = span
        self._down_from = down_from
        self.asked: list[tuple[date | None, date | None]] = []

    def list_tickers(self, exchange: str) -> list[str]:
        return []

    def fetch_prices(self, ticker, since=None, until=None):
        return []

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        return FinancialStatementsBundle()

    def intraday_span_days(self, interval: Interval) -> int | None:
        return self._span

    def fetch_intraday_bars(self, ticker, interval, since=None, until=None):
        self.asked.append((since, until))
        if self._span and since and ((until or TODAY) - since).days >= self._span:
            raise DataSourceError("422: the range is too long")
        if self._down_from and since and since >= self._down_from:
            raise DataSourceError("the vendor failed")
        if since is None:
            return []
        at = datetime.combine(since, time(12))
        return [
            IntradayBar(ticker=ticker, timestamp=at, open=10, high=10.1, low=9.9,
                        close=10, adj_close=10, volume=5)
        ]  # fmt: skip


def _pipeline(lake, source, fallback=None) -> IngestPipeline:
    return IngestPipeline(
        source, lake, fallback=fallback, clock=lambda: datetime(2026, 12, 30, 9, tzinfo=UTC)
    )


def _stored(lake) -> list[date]:
    rows = lake.get_bars("SPY.US", FIVE, datetime(2020, 1, 1), datetime(2027, 1, 1))
    return [ts.date() for ts in rows["timestamp"]]


def test_a_long_open_range_is_asked_for_one_request_at_a_time(lake):
    source = _Vendor(600)
    result = _pipeline(lake, source).run_intraday_bars(["SPY.US"], FIVE, since=SINCE)
    assert (result.status, result.tickers_ok) == ("ok", 1)
    assert len(source.asked) == 4
    assert source.asked[0][0] == SINCE and source.asked[-1][1] == TODAY
    for (_, end), (start, _) in zip(source.asked, source.asked[1:], strict=False):
        assert start - end == timedelta(days=1)
    assert _stored(lake) == [start for start, _ in source.asked]


def test_what_came_before_a_failed_request_stays_stored(lake):
    source = _Vendor(600, down_from=date(2024, 1, 1))
    result = _pipeline(lake, source).run_intraday_bars(["SPY.US"], FIVE, since=SINCE)
    assert (result.status, result.failed) == ("error", ("SPY.US",))
    # nothing after the failed request is asked for: no hole in the middle
    assert len(source.asked) == 3
    assert _stored(lake) == [start for start, _ in source.asked[:2]]


def test_a_fallback_is_asked_within_its_own_span(lake):
    main = _Vendor(600, source_id="main", down_from=SINCE)
    fallback = _Vendor(100, source_id="spare")
    result = _pipeline(lake, main, fallback).run_intraday_bars(
        ["SPY.US"], FIVE, since=date(2026, 1, 1)
    )
    assert result.status == "ok"
    assert len(fallback.asked) == 4
    assert result.quality is not None and result.quality["supplied_by"] == {"SPY.US": "spare"}


@pytest.mark.parametrize(("span", "since"), [(None, SINCE), (600, None)])
def test_a_range_nobody_has_to_cut_is_one_request_as_given(lake, span, since):
    source = _Vendor(span)
    _pipeline(lake, source).run_intraday_bars(["SPY.US"], FIVE, since=since)
    assert source.asked == [(since, None)]


def test_a_ticker_with_bars_in_one_request_only_is_not_called_empty(lake):
    class Listed(_Vendor):
        def fetch_intraday_bars(self, ticker, interval, since=None, until=None):
            rows = super().fetch_intraday_bars(ticker, interval, since, until)
            return rows if since > date(2025, 1, 1) else []

    result = _pipeline(lake, Listed(600)).run_intraday_bars(["SPY.US"], FIVE, since=SINCE)
    assert result.quality is not None and "no_data" not in result.quality["warnings"]
