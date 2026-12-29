"""A vendor that is down or hangs ends the update after a few tickers, says
so, and is asked again later. One bad stretch of tickers does not."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

import pytest
import requests

from stonks.ingest.ensure import DataEnsurer
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.schemas import FinancialStatementsBundle, RawPriceBar
from stonks.ingest.sources.base import DataSource, DataSourceError

DAY = date(2026, 4, 1)
TICKERS = [f"T{i:03d}.US" for i in range(100)]


class _Source(DataSource):
    """Every ticker in ``down`` gets ``error``, the others one bar."""

    def __init__(
        self, down: Iterable[str], error: Exception | None = None, source_id: str = "fake"
    ) -> None:
        self.source_id = source_id
        self._down = set(down)
        self._error = error or requests.ConnectTimeout("no answer in 30 s")
        self.asked: list[str] = []

    def list_tickers(self, exchange: str) -> list[str]:
        return []

    def fetch_prices(
        self, ticker: str, since: date | None = None, until: date | None = None
    ) -> Iterable[RawPriceBar]:
        self.asked.append(ticker)
        if ticker in self._down:
            raise self._error
        return [
            RawPriceBar(
                ticker=ticker,
                date=DAY,
                open=99,
                high=101,
                low=98,
                close=100,
                adj_close=100,
                volume=1_000,
            )
        ]

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        return FinancialStatementsBundle()


def _http_error(status: int) -> requests.HTTPError:
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(f"HTTP {status}", response=response)


def _last_error(lake) -> str:
    return lake.sql("SELECT error FROM ingest_runs ORDER BY id DESC LIMIT 1")["error"][0]


@pytest.mark.parametrize(
    "error",
    [
        requests.ConnectTimeout("no answer"),
        requests.ConnectionError("refused"),
        requests.exceptions.JSONDecodeError("Expecting value", "<html>", 0),
        _http_error(503),
        _http_error(429),
    ],
)
def test_a_source_that_is_down_ends_the_run_after_a_few_tickers(lake, error):
    source = _Source(TICKERS, error)
    result = IngestPipeline(source=source, lake=lake).run_prices(TICKERS)
    assert len(source.asked) == 5
    # the tickers never asked for do not read as done
    assert (result.status, result.tickers_ok, result.tickers_failed) == ("error", 0, 100)
    assert set(result.failed) == set(TICKERS)


def test_an_outage_in_the_middle_keeps_what_came_before(lake):
    source = _Source(TICKERS[20:])
    result = IngestPipeline(source=source, lake=lake).run_prices(TICKERS)
    assert len(source.asked) == 25
    assert (result.status, result.tickers_ok, result.tickers_failed) == ("error", 20, 80)
    assert lake.con.execute("SELECT COUNT(*) FROM bars").fetchone() == (20,)


def test_a_bad_stretch_of_tickers_does_not_end_the_run(lake):
    """Eight tickers the vendor always fails on: another one still gets an
    answer, so it is not down, and every ticker is asked once."""
    source = _Source(TICKERS[:8])
    result = IngestPipeline(source=source, lake=lake).run_prices(TICKERS)
    assert sorted(source.asked) == TICKERS
    assert (result.status, result.tickers_ok, result.tickers_failed) == ("partial", 92, 8)


@pytest.mark.parametrize("error", [DataSourceError("no such ticker"), _http_error(404)])
def test_an_answer_about_the_ticker_is_no_outage(lake, error):
    source = _Source(TICKERS, error)
    result = IngestPipeline(source=source, lake=lake).run_prices(TICKERS)
    assert len(source.asked) == 100
    assert result.status == "error"


def test_a_source_that_is_down_is_not_waited_for_when_there_is_a_fallback(lake):
    primary, fallback = _Source(TICKERS), _Source([], source_id="spare")
    result = IngestPipeline(source=primary, lake=lake, fallback=fallback).run_prices(TICKERS)
    assert (result.status, result.tickers_ok) == ("ok", 100)
    # asked again now and then, in case it is back
    assert len(primary.asked) <= 8
    assert len(fallback.asked) == 100


def test_a_fallback_that_is_down_too_ends_the_run(lake):
    primary, fallback = _Source(TICKERS), _Source(TICKERS, source_id="spare")
    result = IngestPipeline(source=primary, lake=lake, fallback=fallback).run_prices(TICKERS)
    assert len(fallback.asked) == 5
    assert (result.status, result.tickers_failed) == ("error", 100)


def test_fetching_missing_data_stops_too_and_forgets_nothing(lake):
    many = [f"M{i:03d}.US" for i in range(500)]
    source = _Source(many)
    report = DataEnsurer(lake, source, today=date(2026, 4, 10)).ensure(
        many, date(2026, 4, 1), date(2026, 4, 1)
    )
    # the first ones, the check at the end of the list and what the fetch
    # threads were ahead by, not all 500
    assert len(source.asked) < 100
    assert report.status == "error"
    assert set(report.failed) == set(many)
    assert lake.con.execute("SELECT COUNT(*) FROM bar_fetch_ranges").fetchone() == (0,)


class _Actions(_Source):
    def fetch_metadata_parts(self, ticker, parts):
        from stonks.ingest.metadata_bundle import MetadataBundle

        self.asked.append(ticker)
        if ticker in self._down:
            raise self._error
        return MetadataBundle()


def test_splits_nobody_asked_for_count_as_unread(lake):
    """The price update after it leaves the stored bars of those tickers on
    their basis, and the scheduler asks for them again."""
    from datetime import UTC, datetime

    from stonks.store.corporate_actions import actions_failed_on

    now = datetime(2026, 4, 2, 21, tzinfo=UTC)
    pipeline = IngestPipeline(source=_Actions(TICKERS), lake=lake, clock=lambda: now)
    result = pipeline.run_metadata(TICKERS, ["dividends", "splits"])
    assert result.outage
    assert set(result.events_unread) == set(TICKERS)
    assert actions_failed_on(lake, TICKERS[50], now.date())


def test_a_cancelled_update_leaves_the_splits_it_never_asked_for_unread(lake):
    """A slow update stopped at its time limit: the tickers after it do not
    read as having had no split that day."""
    from datetime import UTC, datetime

    from stonks.core.cancel import Cancelled, cancellation
    from stonks.store.corporate_actions import actions_failed_on

    now = datetime(2026, 4, 2, 21, tzinfo=UTC)
    source = _Actions([])

    def check() -> None:
        if len(source.asked) >= 2:
            raise Cancelled("asked to stop")

    pipeline = IngestPipeline(source=source, lake=lake, clock=lambda: now)
    with cancellation(check), pytest.raises(Cancelled):
        pipeline.run_metadata(TICKERS[:4], ["dividends", "splits"])
    assert source.asked == TICKERS[:2]
    unread = [actions_failed_on(lake, t, now.date()) for t in TICKERS[:4]]
    assert unread == [False, False, True, True]


@pytest.mark.parametrize(("count", "down", "outage"), [(2, 2, True), (3, 2, False)])
def test_a_short_list_with_no_answer_is_an_outage_too(lake, count, down, outage):
    tickers = TICKERS[:count]
    result = IngestPipeline(source=_Source(tickers[-down:]), lake=lake).run_prices(tickers)
    assert result.outage is outage


def test_the_run_says_what_happened_in_plain_words(lake):
    IngestPipeline(source=_Source(TICKERS), lake=lake).run_prices(TICKERS)
    assert _last_error(lake) == (
        "The data provider is not answering, so the update stopped. 95 items were not asked for."
    )
