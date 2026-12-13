"""The vendor answer size guard in the shared DataSource layer
(REQ-DATA-SRC-14)."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta

import pytest

from stonks.core.interval import Interval
from stonks.ingest.quality_config import AnswerGuardConfig
from stonks.ingest.schemas import FinancialStatementsBundle, IntradayBar, RawPriceBar
from stonks.ingest.sources.base import (
    AnswerTooLargeError,
    DataSource,
    DataSourceError,
    read_json_capped,
)


def _bar(ticker: str, day: date) -> RawPriceBar:
    return RawPriceBar(
        ticker=ticker, date=day, open=1.0, high=1.0, low=1.0, close=1.0, adj_close=1.0, volume=1
    )


class _Flood(DataSource):
    """A source that answers with ``rows`` bars whatever the range."""

    source_id = "flood"

    def __init__(self, rows: int) -> None:
        self.rows = rows

    def list_tickers(self, exchange: str) -> list[str]:
        return []

    def fetch_prices(
        self, ticker: str, since: date | None = None, until: date | None = None
    ) -> Iterable[RawPriceBar]:
        start = since or date(2000, 1, 1)
        return (_bar(ticker, start + timedelta(days=i % 5)) for i in range(self.rows))

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        raise NotImplementedError

    def fetch_intraday_bars(
        self,
        ticker: str,
        interval: Interval,
        since: date | None = None,
        until: date | None = None,
    ) -> Iterable[IntradayBar]:
        start = datetime.combine(since or date(2025, 1, 1), datetime.min.time())
        return [
            IntradayBar(
                ticker=ticker,
                timestamp=start + timedelta(minutes=i),
                open=1.0,
                high=1.0,
                low=1.0,
                close=1.0,
                adj_close=1.0,
                volume=1,
            )
            for i in range(self.rows)
        ]

    def fetch_bulk_eod(self, exchange: str, day: date) -> list[RawPriceBar]:
        rows = [_bar(f"T{i}.US", day) for i in range(3)]
        return rows + [_bar("BAD.US", day) for _ in range(self.rows)]


def test_a_daily_answer_within_the_range_passes():
    src = _Flood(rows=5)
    got = list(src.fetch_prices("A.US", since=date(2025, 1, 1), until=date(2025, 1, 5)))
    assert len(got) == 5


def test_a_daily_answer_far_beyond_the_range_is_refused():
    src = _Flood(rows=10_000)
    with pytest.raises(AnswerTooLargeError) as err:
        src.fetch_prices("A.US", since=date(2025, 1, 1), until=date(2025, 1, 5))
    assert isinstance(err.value, DataSourceError)  # the pipeline soft-fails the ticker
    assert "A.US" in str(err.value)


def test_an_open_ended_daily_answer_has_a_hard_cap():
    src = _Flood(rows=50)
    src.set_answer_guard(AnswerGuardConfig(max_rows_open_range=40))
    with pytest.raises(AnswerTooLargeError):
        src.fetch_prices("A.US")


def test_an_intraday_answer_is_bounded_by_the_bars_a_day_can_hold():
    day = date(2025, 1, 6)
    ok = _Flood(rows=24 * 60)
    assert len(list(ok.fetch_intraday_bars("A.US", Interval.MIN_1, day, day))) == 24 * 60
    flood = _Flood(rows=24 * 60 * 5)
    with pytest.raises(AnswerTooLargeError):
        flood.fetch_intraday_bars("A.US", Interval.MIN_1, since=day, until=day)


def test_a_bulk_day_drops_only_the_ticker_with_too_many_rows():
    src = _Flood(rows=50)
    got = src.fetch_bulk_eod("US", date(2025, 1, 6))
    assert sorted({r.ticker for r in got}) == ["T0.US", "T1.US", "T2.US"]


def test_the_guard_can_be_turned_off():
    src = _Flood(rows=10_000)
    src.set_answer_guard(AnswerGuardConfig(enabled=False))
    got = src.fetch_prices("A.US", since=date(2025, 1, 1), until=date(2025, 1, 5))
    assert len(list(got)) == 10_000


class _Response:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.content = body
        self.headers = headers or {}
        self.json_calls = 0

    def json(self):
        self.json_calls += 1
        return {"ok": True}


def test_read_json_capped_reads_a_small_answer():
    resp = _Response(b'{"ok": true}')
    assert read_json_capped(resp, 1024, what="x") == {"ok": True}


def test_read_json_capped_refuses_a_declared_large_answer_before_parsing():
    resp = _Response(b"{}", headers={"Content-Length": "5000"})
    with pytest.raises(AnswerTooLargeError):
        read_json_capped(resp, 1024, what="AAPL.US prices")
    assert resp.json_calls == 0


def test_read_json_capped_refuses_a_large_body_with_no_length_header():
    resp = _Response(b"x" * 2048)
    with pytest.raises(AnswerTooLargeError) as err:
        read_json_capped(resp, 1024, what="AAPL.US prices")
    assert "AAPL.US prices" in str(err.value)
    assert resp.json_calls == 0


def test_eodhd_refuses_an_oversized_answer():
    from stonks.ingest.sources.eodhd import EodhdDataSource

    class _Session:
        def get(self, url, params=None, timeout=None):
            resp = _Response(b"[]", headers={"Content-Length": str(10**9)})
            resp.status_code = 200  # type: ignore[attr-defined]
            resp.text = "[]"  # type: ignore[attr-defined]
            resp.raise_for_status = lambda: None  # type: ignore[attr-defined]
            return resp

    src = EodhdDataSource(api_key="k", session=_Session(), max_retries=1)  # type: ignore[arg-type]
    src.set_answer_guard(AnswerGuardConfig(max_answer_bytes=1024))
    with pytest.raises(AnswerTooLargeError):
        src.fetch_prices("AAPL.US", since=date(2025, 1, 1), until=date(2025, 1, 5))


def test_sources_built_by_the_registry_take_the_configured_guard():
    from stonks.config import SourcesConfig
    from stonks.ingest.sources.registry import build_source

    cfg = SourcesConfig(guard=AnswerGuardConfig(max_answer_bytes=4096))
    src = build_source("yahoo", cfg)
    assert src.answer_guard.max_answer_bytes == 4096
