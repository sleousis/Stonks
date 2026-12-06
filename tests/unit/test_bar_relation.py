"""Ticker-scoped bar reads: ``BarStore.relation`` and the lake reads built
on it.

On a Parquet store with hundreds of thousands of series, any query over the
``bars`` view makes DuckDB list every partition file before a ticker filter
can prune anything (minutes on the real lake). A read for a known set of
tickers must instead name only those series' files. The tests poison the
session's full ``bars`` view: a read that still goes through it fails."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import duckdb
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.store.bars import (
    BAR_COLUMNS,
    DuckDBTableBarStore,
    ParquetBarStore,
)
from stonks.store.lake import DuckDBLake
from tests.fixtures.universes import seed_daily_bars


def poison_full_scan(lake: DuckDBLake) -> None:
    """Make every read of the session's full ``bars`` view (and so of the
    ``prices`` view) raise: the view's file pattern names a missing file."""
    store = lake.bar_store
    assert isinstance(store, ParquetBarStore)
    store.install_view("bars", temp=True)
    missing = (store.root / "full-bars-scan" / "*.parquet").as_posix()
    lake.con.execute("SET VARIABLE stonks_bars_glob = ?", [missing])
    with pytest.raises(duckdb.Error, match="full-bars-scan"):
        lake.con.execute("SELECT COUNT(*) FROM bars WHERE ticker = 'A.US'").fetchall()


def _frame(ticker, start, n, interval="1d", step=timedelta(days=1), close0=100.0):
    return pd.DataFrame(
        {
            "ticker": ticker,
            "timestamp": [start + i * step for i in range(n)],
            "interval": interval,
            "open": [close0 + i for i in range(n)],
            "high": [close0 + i + 1 for i in range(n)],
            "low": [close0 + i - 1 for i in range(n)],
            "close": [close0 + i for i in range(n)],
            "adj_close": [close0 + i - 0.5 for i in range(n)],
            "volume": [1000 + i for i in range(n)],
        }
    )


def _seed(upsert):
    upsert(_frame("A.US", datetime(2023, 12, 28), 10))
    upsert(_frame("B.US", datetime(2024, 3, 1), 5, close0=50.0))
    upsert(_frame("C.US", datetime(2024, 3, 1), 5, close0=7.0))
    upsert(_frame("ES=F", datetime(2024, 3, 1), 3, close0=9.0))
    upsert(_frame("A.US", datetime(2024, 1, 2, 14), 6, interval="1h", step=timedelta(hours=1)))


def _rows(con, relation, where=""):
    return con.execute(
        f"SELECT {', '.join(BAR_COLUMNS)} FROM {relation} {where} ORDER BY ALL"
    ).fetchdf()


@pytest.fixture
def con():
    c = duckdb.connect()
    c.execute("SET TimeZone = 'UTC'")
    yield c
    c.close()


@pytest.fixture
def parquet(tmp_path, con):
    store = ParquetBarStore(tmp_path / "bars", con)
    store.ensure_layout()
    _seed(store.upsert)
    return store


@pytest.fixture
def plake(tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb", bar_backend="parquet")
    lake.migrate()
    yield lake
    lake.close()


# ---- the seam ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tickers", "interval"),
    [
        (["A.US", "B.US"], "1d"),
        (["A.US"], None),
        (["ES=F", "C.US", "NOPE.US"], "1d"),
        (["A.US"], "1h"),
        (["A.US", "A.US"], "1d"),
    ],
)
def test_parquet_relation_matches_the_filtered_view(parquet, con, tickers, interval):
    rel = parquet.relation(tickers, interval)
    where = f"WHERE ticker IN ({', '.join(repr(t) for t in tickers)})"
    if interval is not None:
        where += f" AND interval = '{interval}'"
    expected = _rows(con, f"({parquet.view_sql()})", where)
    got = _rows(con, rel)
    pd.testing.assert_frame_equal(got, expected)
    assert not got.empty


def test_parquet_relation_has_the_bars_columns_and_types(parquet, con):
    rel = parquet.relation(["A.US"], "1d")
    view = con.execute(f"DESCRIBE SELECT * FROM ({parquet.view_sql()})").fetchall()
    got = con.execute(f"DESCRIBE SELECT * FROM {rel}").fetchall()
    assert [(r[0], r[1]) for r in got] == [(r[0], r[1]) for r in view]


@pytest.mark.parametrize("tickers", [[], ["NOPE.US"], ["B.US"]])
def test_parquet_relation_over_no_files_is_empty_with_the_schema(parquet, con, tickers):
    interval = "1h" if tickers == ["B.US"] else "1d"
    rel = parquet.relation(tickers, interval)
    got = _rows(con, rel)
    assert got.empty
    assert list(got.columns) == list(BAR_COLUMNS)
    view = con.execute(f"DESCRIBE SELECT * FROM ({parquet.view_sql()})").fetchall()
    desc = con.execute(f"DESCRIBE SELECT * FROM {rel}").fetchall()
    assert [(r[0], r[1]) for r in desc] == [(r[0], r[1]) for r in view]


def test_parquet_relation_skips_a_series_directory_without_files(parquet, con):
    (parquet.series_dir("1d", "D.US") / "year=2024").mkdir(parents=True)
    got = _rows(con, parquet.relation(["D.US", "B.US"], "1d"))
    assert set(got["ticker"]) == {"B.US"}


def test_parquet_relation_never_reads_other_series(parquet, con):
    # A broken file in another series would fail any full-glob read.
    bad = parquet.partition_dir("1d", "Z.US", 2024)
    bad.mkdir(parents=True)
    (bad / "part-0.parquet").write_bytes(b"not parquet")
    with pytest.raises(duckdb.Error):
        con.execute(f"SELECT COUNT(*) FROM ({parquet.view_sql()})").fetchall()
    assert len(_rows(con, parquet.relation(["A.US", "B.US"], "1d"))) == 15


def test_parquet_relation_does_not_match_tickers_by_case(parquet, con):
    assert _rows(con, parquet.relation(["a.us"], "1d")).empty


def test_table_relation_filters_the_table(tmp_path):
    lake = DuckDBLake(tmp_path / "t.duckdb")
    lake.migrate()
    try:
        store = lake.bar_store
        assert isinstance(store, DuckDBTableBarStore)
        _seed(
            lambda f: lake.upsert_bars(f.drop(columns="interval"), Interval.parse(f["interval"][0]))
        )
        expected = _rows(lake.con, "bars", "WHERE ticker IN ('A.US', 'C.US') AND interval = '1d'")
        got = _rows(lake.con, store.relation(["A.US", "C.US"], "1d"))
        pd.testing.assert_frame_equal(got, expected)
        assert _rows(lake.con, store.relation([], "1d")).empty
        both = _rows(lake.con, store.relation(["A.US"]))
        assert set(both["interval"]) == {"1d", "1h"}
    finally:
        lake.close()


# ---- lake reads ------------------------------------------------------------------


def test_lake_bars_for_and_prices_for_match_the_views(plake):
    seed_daily_bars(plake, "A.US", date(2025, 1, 2), date(2025, 1, 31), close=10.0)
    seed_daily_bars(plake, "B.US", date(2025, 1, 2), date(2025, 1, 31), close=20.0)
    seed_daily_bars(plake, "C.US", date(2025, 1, 2), date(2025, 1, 31), close=30.0)
    want = ["A.US", "C.US"]
    expected_bars = _rows(plake.con, "bars", "WHERE ticker IN ('A.US', 'C.US')")
    expected_prices = plake.sql("SELECT * FROM prices WHERE ticker = ANY(?) ORDER BY ALL", [want])
    poison_full_scan(plake)
    pd.testing.assert_frame_equal(_rows(plake.con, plake.bars_for(want)), expected_bars)
    got_prices = plake.sql(f"SELECT * FROM {plake.prices_for(want)} ORDER BY ALL")
    pd.testing.assert_frame_equal(got_prices, expected_prices)


def test_bar_coverage_reads_only_the_asked_series(plake):
    seed_daily_bars(plake, "A.US", date(2024, 12, 2), date(2025, 1, 31))
    seed_daily_bars(plake, "B.US", date(2025, 1, 10), date(2025, 1, 31))
    seed_daily_bars(plake, "C.US", date(2025, 1, 2), date(2025, 1, 31))
    args = (["A.US", "B.US", "NOPE.US"], Interval.DAY_1, date(2025, 1, 2), date(2025, 1, 20))
    expected = plake.bar_coverage(*args)
    poison_full_scan(plake)
    pd.testing.assert_frame_equal(plake.bar_coverage(*args), expected)
    assert plake.bar_coverage([], Interval.DAY_1, date(2025, 1, 2), date(2025, 1, 20)).empty


def test_ensure_overlap_reads_only_the_asked_series(plake):
    from stonks.ingest.ensure import DataEnsurer, EnsureSettings
    from tests.fixtures.universes import FakeListingSource, bars

    seed_daily_bars(plake, "A.US", date(2025, 6, 2), date(2025, 6, 13), close=10.0)
    seed_daily_bars(plake, "Z.US", date(2025, 6, 2), date(2025, 6, 13), close=10.0)
    source = FakeListingSource(prices={"A.US": bars("A.US", date(2025, 6, 2), date(2025, 6, 20))})
    poison_full_scan(plake)
    ensurer = DataEnsurer(plake, source, EnsureSettings(overlap_bars=5), today=date(2025, 7, 1))
    report = ensurer.ensure(["A.US"], date(2025, 6, 2), date(2025, 6, 20))
    assert source.price_calls == [("A.US", date(2025, 6, 9), date(2025, 6, 20))]
    assert report.readjusted == []
    stored = plake.get_bars("A.US", Interval.DAY_1, datetime(2025, 6, 1), datetime(2025, 6, 21))
    assert len(stored) == 15


# ---- call sites ------------------------------------------------------------------


def _call_sites():
    from stonks.lab.manifest import _bars_hashes
    from stonks.price_alerts.evaluate import load_history as alert_history
    from stonks.production.prices import load_history, load_prices
    from stonks.scheduling.metrics import latest_daily_bars

    want = ["A.US", "C.US", "NOPE.US"]
    day = date(2025, 1, 31)
    return {
        "load_prices": lambda lake: load_prices(lake, want, [], day, max_staleness_days=5),
        "load_history": lambda lake: load_history(lake, want, day, bars=10),
        "alert_history": lambda lake: alert_history(lake, want, day, 20),
        "latest_daily_bars": lambda lake: latest_daily_bars(lake, want),
        "bars_hashes": lambda lake: _bars_hashes(lake, want, "1d", date(2025, 1, 10), day),
    }


@pytest.mark.parametrize("name", sorted(_call_sites()))
def test_ticker_scoped_call_sites_read_only_the_asked_series(plake, name):
    for t, close in (("A.US", 10.0), ("B.US", 20.0), ("C.US", 30.0)):
        seed_daily_bars(plake, t, date(2025, 1, 2), date(2025, 1, 31), close=close)
    call = _call_sites()[name]
    expected = call(plake)
    poison_full_scan(plake)
    got = call(plake)
    if (
        isinstance(expected, dict)
        and expected
        and isinstance(next(iter(expected.values())), pd.DataFrame)
    ):
        assert expected.keys() == got.keys()
        for k in expected:
            pd.testing.assert_frame_equal(got[k], expected[k])
    else:
        assert got == expected
    assert expected
