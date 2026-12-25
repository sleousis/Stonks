"""REQ-DATA-STORE-13: each bar series records which source and which ingest
run last wrote it (store/bar_writes.py). Hermetic, on both bar stores."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from stonks.app.market import MarketDataService
from stonks.core.interval import Interval
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.schemas import FinancialStatementsBundle, RawPriceBar
from stonks.ingest.sources.base import DataSource, DataSourceError
from stonks.store.bar_writes import write_tag
from stonks.store.lake import DuckDBLake


@pytest.fixture(params=["duckdb", "parquet"])
def lake(request, tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend=request.param)
    lk.migrate()
    yield lk
    lk.close()


def _bars(ticker: str, start: str, n: int = 3, freq: str = "D") -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": ticker,
            "timestamp": pd.date_range(start, periods=n, freq=freq),
            "open": 10.0,
            "high": 11.0,
            "low": 9.0,
            "close": 10.0,
            "adj_close": 10.0,
            "volume": 100,
        }
    )


def _last(lake: DuckDBLake, ticker: str, interval: str = "1d") -> tuple[str, int | None]:
    rows = lake.bar_last_writes([ticker])
    row = rows[rows["interval"] == interval].iloc[0]
    return row["source"], None if pd.isna(row["run_id"]) else int(row["run_id"])


def test_a_series_names_the_source_and_run_that_last_wrote_it(lake):
    lake.upsert_bars(_bars("A.US", "2025-01-01"), Interval.DAY_1, run_id=4, source="eodhd")
    lake.upsert_bars(_bars("A.US", "2025-01-04"), Interval.DAY_1, run_id=7, source="yahoo")
    assert _last(lake, "A.US") == ("yahoo", 7)
    # every source keeps its own row, with the first and last bar it wrote
    rows = lake.bar_writes(["A.US"]).set_index("source")
    assert list(rows.index) == ["yahoo", "eodhd"]  # newest write first
    assert rows.loc["eodhd", "first_bar"] == pd.Timestamp("2025-01-01")
    assert rows.loc["eodhd", "last_bar"] == pd.Timestamp("2025-01-03")
    assert rows.loc["yahoo", "first_bar"] == pd.Timestamp("2025-01-04")


def test_a_second_write_of_one_source_widens_its_window(lake):
    lake.upsert_bars(_bars("A.US", "2025-02-01"), Interval.DAY_1, run_id=1, source="eodhd")
    lake.upsert_bars(_bars("A.US", "2025-01-01"), Interval.DAY_1, run_id=2, source="eodhd")
    [row] = lake.bar_writes(["A.US"]).to_dict("records")
    assert (row["first_bar"], row["last_bar"]) == (
        pd.Timestamp("2025-01-01"),
        pd.Timestamp("2025-02-03"),
    )
    assert row["run_id"] == 2


def test_a_bulk_day_records_every_series_like_single_writes(lake):
    names = [f"T{i}.US" for i in range(40)]  # past the key lookup limit
    for day, run in (("2025-01-02", 1), ("2025-01-01", 2)):
        frame = pd.concat([_bars(n, day, n=1) for n in names], ignore_index=True)
        lake.upsert_bars(frame, Interval.DAY_1, run_id=run, source="eodhd")
    rows = lake.bar_writes(names)
    assert len(rows) == 40
    assert set(rows["run_id"]) == {2}
    assert set(rows["first_bar"]) == {pd.Timestamp("2025-01-01")}
    assert set(rows["last_bar"]) == {pd.Timestamp("2025-01-02")}


def test_a_write_without_a_source_never_leaves_an_old_claim(lake):
    lake.upsert_bars(_bars("A.US", "2025-01-01"), Interval.DAY_1, run_id=1, source="eodhd")
    lake.upsert_bars(_bars("A.US", "2025-01-01"), Interval.DAY_1)
    assert _last(lake, "A.US") == ("unknown", None)


def test_built_and_streamed_bars_say_so(lake):
    hours = _bars("A.US", "2025-01-01", n=8, freq="h")
    lake.upsert_bars(hours, Interval.HOUR_1, run_id=1, source="eodhd")
    lake.aggregate_bars("A.US", Interval.HOUR_1, Interval.HOUR_4)
    assert _last(lake, "A.US", "4h") == ("aggregate:1h", None)
    # nothing to build from: the vendor's own bars keep their writer
    lake.upsert_bars(_bars("C.US", "2025-01-01"), Interval.HOUR_4, run_id=2, source="eodhd")
    lake.aggregate_bars("C.US", Interval.HOUR_1, Interval.HOUR_4)
    assert _last(lake, "C.US", "4h") == ("eodhd", 2)

    frame = _bars("B.US", "2025-01-01", freq="min").assign(interval="1m")
    with write_tag(lake.bar_store, "stream"):
        lake.bar_store.upsert(frame)
    assert _last(lake, "B.US", "1m") == ("stream", None)
    # the tag ends with its block
    lake.bar_store.upsert(frame)
    assert _last(lake, "B.US", "1m") == ("unknown", None)


def test_the_live_stream_names_itself(lake):
    from datetime import UTC

    from stonks.core.stream import StreamBar
    from stonks.streaming.writer import BarWriter

    writer = BarWriter(lake.bar_store)
    writer.add(
        [
            StreamBar(
                ticker="A.US",
                timestamp=datetime(2025, 1, 6, 15, 0, tzinfo=UTC),
                interval=Interval.parse("1m"),
                open=1.0,
                high=1.0,
                low=1.0,
                close=1.0,
                volume=1,
            )
        ]
    )
    assert writer.flush() == 1
    assert _last(lake, "A.US", "1m") == ("stream", None)
    # built from the trades themselves, so in the shares that traded
    basis = lake.con.execute("SELECT volume_basis FROM bar_series_writes").fetchall()
    assert basis == [("as_traded",)]


def test_write_tag_takes_any_sink():
    """A sink with no provenance (a test double, a remote writer) still works."""
    with write_tag(object(), "stream"):
        pass


def test_a_rolled_back_write_on_the_table_store_leaves_no_row(tmp_path):
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        with pytest.raises(RuntimeError), lake.transaction():
            lake.upsert_bars(_bars("A.US", "2025-01-01"), Interval.DAY_1, source="eodhd")
            raise RuntimeError("boom")
        assert lake.bar_writes(["A.US"]).empty


class _Source(DataSource):
    def __init__(self, source_id: str, *, broken: set[str] | None = None) -> None:
        self.source_id = source_id
        self._broken = broken or set()

    def list_tickers(self, exchange):
        return []

    def fetch_fundamentals(self, ticker):
        return FinancialStatementsBundle()

    def fetch_prices(self, ticker, since=None, until=None):
        if ticker in self._broken:
            raise DataSourceError(f"{self.source_id} has no {ticker}")
        day = date(2025, 1, 6)
        return [
            RawPriceBar(
                ticker=ticker,
                date=day + timedelta(days=i),
                open=10.0,
                high=11.0,
                low=9.0,
                close=10.0,
                adj_close=10.0,
                volume=100,
            )
            for i in range(3)
        ]


def test_a_fallback_shows_on_the_series_it_wrote(lake):
    pipe = IngestPipeline(_Source("eodhd", broken={"B.US"}), lake, fallback=_Source("yahoo"))
    result = pipe.run_prices(["A.US", "B.US"], since=date(2025, 1, 1), until=date(2025, 1, 31))
    assert result.tickers_ok == 2
    assert _last(lake, "A.US") == ("eodhd", result.run_id)
    assert _last(lake, "B.US") == ("yahoo", result.run_id)


def test_coverage_rows_carry_the_last_source_and_run(lake):
    lake.upsert_bars(_bars("A.US", "2025-01-01"), Interval.DAY_1, run_id=4, source="yahoo")
    market = MarketDataService(SimpleNamespace(settings=None, lake=lambda: nullcontext(lake)))  # type: ignore[arg-type]
    [row] = market.coverage(limit=10, offset=0, now=datetime(2025, 1, 5)).items
    assert (row.source, row.run_id) == ("yahoo", 4)
    # a series written before the record existed says so with nulls
    lake.con.execute("DELETE FROM bar_series_writes")
    [row] = market.coverage(limit=10, offset=0, now=datetime(2025, 1, 5)).items
    assert (row.source, row.run_id) == (None, None)
