"""One bad bar file or ticker spelling costs one ticker, not the whole run;
a running update moves its heartbeat; an aborted run keeps its traceback.

From the 2026-12-06 diagnosis: 501 of 520 failed data updates were one
unreadable Parquet partition aborting the whole run (run 53781 died after
1,353 good tickers), and one was a ticker that differed only by case from
its stored series.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

import pytest

import stonks.ingest.pipeline as pipeline_mod
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.schemas import FinancialStatementsBundle, RawPriceBar
from stonks.ingest.sources.base import DataSource
from stonks.store.lake import DuckDBLake


class _Source(DataSource):
    source_id = "fake"

    def __init__(self, prices: dict[str, list[RawPriceBar]], boom: str | None = None) -> None:
        self._prices = prices
        self._boom = boom

    def list_tickers(self, exchange: str) -> list[str]:
        return sorted(self._prices)

    def fetch_prices(
        self, ticker: str, since: date | None = None, until: date | None = None
    ) -> Iterable[RawPriceBar]:
        if ticker == self._boom:
            raise RuntimeError("a programmer bug")
        return list(self._prices.get(ticker, []))

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        return FinancialStatementsBundle()


def _bar(ticker: str, d: date, close: float = 100.0) -> RawPriceBar:
    return RawPriceBar(
        ticker=ticker,
        date=d,
        open=close - 1,
        high=close + 1,
        low=close - 2,
        close=close,
        adj_close=close,
        volume=1_000,
    )


@pytest.fixture
def parquet_lake(tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb", bar_backend="parquet")
    lake.migrate()
    yield lake
    lake.close()


def _last_run(lake: DuckDBLake) -> dict:
    return lake.sql("SELECT * FROM ingest_runs ORDER BY id DESC LIMIT 1").to_dict("records")[0]


def test_an_unreadable_partition_fails_only_its_ticker(parquet_lake):
    day1, day2 = date(2026, 4, 1), date(2026, 4, 2)
    first = _Source({"AAPL.US": [_bar("AAPL.US", day1)], "MSFT.US": [_bar("MSFT.US", day1)]})
    IngestPipeline(source=first, lake=parquet_lake).run_prices(["AAPL.US", "MSFT.US"])
    part = next(parquet_lake.bars_root.rglob("ticker=AAPL.US/year=2026/*.parquet"))
    part.write_bytes(b"not a parquet file at all")

    second = _Source({"AAPL.US": [_bar("AAPL.US", day2)], "MSFT.US": [_bar("MSFT.US", day2)]})
    result = IngestPipeline(source=second, lake=parquet_lake).run_prices(["AAPL.US", "MSFT.US"])

    assert result.status == "partial"
    assert result.failed == ("AAPL.US",)
    assert result.tickers_ok == 1
    assert part.exists()  # never deleted or moved
    assert "unreadable" in (_last_run(parquet_lake)["error_detail"] or "")


def test_a_ticker_differing_only_by_case_fails_only_itself(parquet_lake):
    day1, day2 = date(2026, 4, 1), date(2026, 4, 2)
    first = _Source({"CSRA_old.US": [_bar("CSRA_old.US", day1)]})
    IngestPipeline(source=first, lake=parquet_lake).run_prices(["CSRA_old.US"])

    second = _Source(
        {"CSRA_OLD.US": [_bar("CSRA_OLD.US", day2)], "MSFT.US": [_bar("MSFT.US", day2)]}
    )
    result = IngestPipeline(source=second, lake=parquet_lake).run_prices(["CSRA_OLD.US", "MSFT.US"])

    assert result.status == "partial"
    assert result.failed == ("CSRA_OLD.US",)
    assert result.tickers_ok == 1


def test_a_running_update_moves_its_heartbeat(parquet_lake, monkeypatch):
    touched: list[int] = []
    real = parquet_lake.touch_ingest_run
    monkeypatch.setattr(
        parquet_lake, "touch_ingest_run", lambda run_id: (touched.append(run_id), real(run_id))
    )
    monkeypatch.setattr(pipeline_mod, "HEARTBEAT_SECONDS", 0.0)
    tickers = ["A.US", "B.US", "C.US"]
    src = _Source({t: [_bar(t, date(2026, 4, 1))] for t in tickers})

    result = IngestPipeline(source=src, lake=parquet_lake).run_prices(tickers)

    assert len(touched) == len(tickers)
    assert set(touched) == {result.run_id}


def test_the_heartbeat_is_written_at_most_once_a_minute(parquet_lake, monkeypatch):
    touched: list[int] = []
    monkeypatch.setattr(parquet_lake, "touch_ingest_run", touched.append)
    tickers = ["A.US", "B.US", "C.US"]
    src = _Source({t: [_bar(t, date(2026, 4, 1))] for t in tickers})

    IngestPipeline(source=src, lake=parquet_lake).run_prices(tickers)

    assert pipeline_mod.HEARTBEAT_SECONDS == 60.0
    assert touched == []  # three quick units: the opening heartbeat is enough


def test_an_unexpected_error_keeps_its_traceback_for_admins(parquet_lake):
    """REQ-DATA-ING-7: a programmer bug fails only its unit (the run is not
    aborted), and the admins still get the traceback on the run row."""
    src = _Source({"A.US": [_bar("A.US", date(2026, 4, 1))]}, boom="A.US")

    result = IngestPipeline(source=src, lake=parquet_lake).run_prices(["A.US"])

    assert result.unexpected == ("A.US",)
    assert "a programmer bug" in result.unexpected_errors["A.US"]
    row = _last_run(parquet_lake)
    assert row["status"] == "error"
    assert "Traceback" in row["error_detail"]
    assert "a programmer bug" in row["error_detail"]
