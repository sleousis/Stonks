"""A bar write that stops half way keeps what it did write on record: the
index, the revision log and the last writer follow the files already
replaced (store/bars.py). Hermetic."""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.store.bars import BarPartitionUnreadable
from stonks.store.lake import DuckDBLake

DAY = Interval.DAY_1


@pytest.fixture
def lake(tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend="parquet")
    lk.migrate()
    yield lk
    lk.close()


def _bars(days: list[str], close: float, ticker: str = "A.US") -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": ticker,
            "timestamp": pd.to_datetime(days),
            "open": close,
            "high": close,
            "low": close,
            "close": close,
            "adj_close": close,
            "volume": 100,
        }
    )


def _break(lake: DuckDBLake, year: int, ticker: str = "A.US") -> None:
    part = lake.bars_root / "interval=1d" / f"ticker={ticker}" / f"year={year}" / "part-0.parquet"
    part.write_bytes(bytes(part.stat().st_size))


def _index(lake: DuckDBLake, year: int) -> tuple[datetime, int]:
    row = lake.con.execute(
        "SELECT last_bar, rows FROM bar_partitions WHERE ticker = 'A.US' AND year = ?", [year]
    ).fetchone()
    assert row is not None
    return row


def _seed(lake: DuckDBLake) -> None:
    days = ["2022-05-02", "2023-05-01", "2024-05-01", "2024-05-02"]
    lake.upsert_bars(_bars(days, 10.0), DAY, run_id=1, source="first")
    _break(lake, 2024)


def test_years_replaced_before_a_failed_one_stay_on_record(lake):
    _seed(lake)
    fix = _bars(["2022-05-02", "2023-05-01", "2023-12-29", "2024-05-01"], 11.0)
    with pytest.raises(BarPartitionUnreadable):
        lake.upsert_bars(fix, DAY, run_id=2, source="second")

    # the index follows the file, so a date-window read finds the new bar
    assert _index(lake, 2023) == (datetime(2023, 12, 29), 2)
    window = lake.prices_window(["A.US"], date(2023, 12, 1), date(2023, 12, 31))
    assert len(lake.sql(f"SELECT * FROM {window} WHERE date >= DATE '2023-12-01'")) == 1

    # the old values of the replaced years are kept, and only of those
    kept = lake.bar_revisions("A.US")
    assert [t.year for t in kept["timestamp"]] == [2022, 2023]
    assert kept["close"].tolist() == [10.0, 10.0]
    assert kept["new_close"].tolist() == [11.0, 11.0]
    assert set(kept["source"]) == {"second"}

    # the series names who wrote those years, over the bars that landed
    writes = lake.bar_writes(["A.US"]).set_index("source")
    assert next(iter(writes.index)) == "second"
    assert writes.loc["second", "last_bar"] == pd.Timestamp("2023-12-29")


def test_a_failed_series_does_not_hide_the_ones_before_it(lake):
    _seed(lake)
    lake.upsert_bars(_bars(["2024-05-01"], 10.0, "0.US"), DAY)
    batch = pd.concat(
        [_bars(["2024-05-01", "2024-05-02"], 12.0, "0.US"), _bars(["2024-05-02"], 12.0)]
    )
    with pytest.raises(BarPartitionUnreadable):
        lake.upsert_bars(batch, DAY, source="second")
    assert len(lake.bar_revisions("0.US")) == 1
    assert lake.bar_revisions("A.US").empty
    assert set(lake.bar_writes(["A.US"])["source"]) == {"first"}


def test_a_delete_that_fails_half_way_indexes_what_it_removed(lake):
    days = ["2023-05-01", "2023-06-01", "2024-05-01", "2024-06-03"]
    lake.upsert_bars(_bars(days, 10.0), DAY)
    _break(lake, 2024)
    with pytest.raises(BarPartitionUnreadable):
        lake.delete_bars("A.US", DAY, [datetime(2023, 6, 1), datetime(2024, 6, 3)])
    assert _index(lake, 2023) == (datetime(2023, 5, 1), 1)
