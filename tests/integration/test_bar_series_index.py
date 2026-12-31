"""The bar series index (lake migration 027): one ``bar_series`` row per
stored (ticker, interval) with its first and last bar and row count, kept
current on every Parquet bar write, so whole-store summaries such as the
market coverage page never expand the Parquet glob."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from time import perf_counter
from types import SimpleNamespace

import duckdb
import numpy as np
import pandas as pd
import pytest

from stonks.app.errors import ValidationError
from stonks.app.market import MarketDataService, _last_price_day
from stonks.core.interval import Interval
from stonks.ingest.quality import previous_closes
from stonks.store import bar_series, bars_migrate
from stonks.store.lake import DuckDBLake

_TRUTH = (
    "SELECT ticker, interval, MIN(timestamp) AS first_bar, MAX(timestamp) AS last_bar, "
    "COUNT(*) AS rows FROM bars GROUP BY ticker, interval ORDER BY ticker, interval"
)
_INDEX = "SELECT ticker, interval, first_bar, last_bar, rows FROM bar_series ORDER BY ALL"
_PART_TRUTH = (
    "SELECT ticker, interval, year(timestamp) AS year, MIN(timestamp) AS first_bar, "
    "MAX(timestamp) AS last_bar, COUNT(*) AS rows FROM bars GROUP BY ALL ORDER BY ALL"
)
_PART_INDEX = (
    "SELECT ticker, interval, year, first_bar, last_bar, rows FROM bar_partitions ORDER BY ALL"
)


def _daily(ticker: str, start: date, n: int, *, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 + rng.normal(0, 1, n).cumsum()
    return pd.DataFrame(
        {
            "ticker": ticker,
            "date": [start + timedelta(days=i) for i in range(n)],
            "open": close,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "adj_close": close,
            "volume": rng.integers(1, 10_000, n),
        }
    )


def _intraday(ticker: str, n: int) -> pd.DataFrame:
    start = datetime(2024, 12, 31, 20, 0)
    return pd.DataFrame(
        {
            "ticker": ticker,
            "timestamp": [start + timedelta(minutes=5 * i) for i in range(n)],
            "open": np.arange(n, dtype=float),
            "high": np.arange(n, dtype=float) + 1,
            "low": np.arange(n, dtype=float) - 1,
            "close": np.arange(n, dtype=float) + 0.5,
            "adj_close": np.arange(n, dtype=float) + 0.5,
            "volume": np.arange(n),
        }
    )


def _fill(lake: DuckDBLake) -> None:
    lake.upsert_prices(_daily("A.US", date(2023, 12, 1), 90, seed=1))
    lake.upsert_prices(_daily("B.US", date(2023, 12, 1), 90, seed=2))
    lake.upsert_bars(_intraday("A.US", 60), Interval.MIN_5)
    lake.upsert_bars(_intraday("ES=F", 10), Interval.MIN_5)
    lake.aggregate_bars("A.US", Interval.MIN_5, Interval.HOUR_1)


def _index(lake: DuckDBLake) -> pd.DataFrame:
    return lake.sql(_INDEX)


def _truth(lake: DuckDBLake) -> pd.DataFrame:
    return lake.sql(_TRUTH)


def _assert_index_matches(lake: DuckDBLake) -> None:
    pd.testing.assert_frame_equal(_index(lake), _truth(lake), check_dtype=False)
    pd.testing.assert_frame_equal(lake.sql(_PART_INDEX), lake.sql(_PART_TRUTH), check_dtype=False)


def _forget_index(path) -> None:
    """Turn a lake into one written before migration 027."""
    with DuckDBLake(path) as lk:
        lk.con.execute("DROP TABLE bar_series")
        lk.con.execute("DROP TABLE bar_partitions")
        lk.con.execute("DELETE FROM schema_migrations WHERE version = 27")
        lk.con.execute("DELETE FROM lake_settings WHERE key = ?", [bar_series.READY_KEY])


@pytest.fixture
def parquet_lake(tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend="parquet")
    lk.migrate()
    yield lk
    lk.close()


def _market(lake: DuckDBLake) -> MarketDataService:
    @contextmanager
    def opened():
        yield lake

    return MarketDataService(SimpleNamespace(lake=opened))  # type: ignore[arg-type]


def _coverage(lake: DuckDBLake, **kw):
    page = _market(lake).coverage(limit=kw.pop("limit", 50), offset=kw.pop("offset", 0), **kw)
    return page.total, [r.model_dump() for r in page.items]


# ---- kept current on writes --------------------------------------------------


def test_a_new_parquet_lake_has_a_ready_index(parquet_lake):
    assert parquet_lake.bar_series_ready()
    assert _index(parquet_lake).empty


def test_parquet_writes_keep_the_index_current(parquet_lake):
    _fill(parquet_lake)
    _assert_index_matches(parquet_lake)
    # a later upsert that overlaps and extends a series
    parquet_lake.upsert_prices(_daily("A.US", date(2024, 2, 1), 60, seed=3))
    _assert_index_matches(parquet_lake)


def test_deletes_update_the_index_and_drop_emptied_series(parquet_lake):
    _fill(parquet_lake)
    first = pd.Timestamp("2023-12-01").to_pydatetime()
    assert parquet_lake.delete_bars("B.US", Interval.DAY_1, [first]) == 1
    _assert_index_matches(parquet_lake)
    stamps = parquet_lake.sql("SELECT timestamp FROM bars WHERE ticker = 'ES=F'")["timestamp"]
    parquet_lake.delete_bars("ES=F", Interval.MIN_5, list(stamps))
    _assert_index_matches(parquet_lake)
    assert "ES=F" not in set(_index(parquet_lake)["ticker"])


def test_a_bulk_write_of_many_series_keeps_the_index_current(parquet_lake):
    # more partitions than the key-lookup path takes: the set statements
    _fill(parquet_lake)
    many = pd.concat(
        [_daily(f"M{i:03d}.US", date(2024, 2, 20), 3, seed=i) for i in range(80)]
        + [_daily("A.US", date(2024, 2, 27), 5, seed=9)]
    )
    parquet_lake.upsert_prices(many)
    _assert_index_matches(parquet_lake)


def test_writes_straight_to_the_bar_store_update_the_index(parquet_lake):
    # the intraday engine writes through lake.bar_store, not upsert_bars
    frame = _intraday("Z.US", 5).assign(interval="5m")
    parquet_lake.bar_store.upsert(frame)
    _assert_index_matches(parquet_lake)


def test_the_index_commits_even_when_the_callers_transaction_rolls_back(parquet_lake):
    # Parquet files are written at once, outside any lake transaction; the
    # index row must describe the files, not the rolled back transaction.
    with pytest.raises(RuntimeError), parquet_lake.transaction():
        parquet_lake.upsert_prices(_daily("A.US", date(2024, 1, 1), 3))
        raise RuntimeError("boom")
    _assert_index_matches(parquet_lake)


def test_two_connections_writing_the_same_series_leave_a_true_index(tmp_path):
    import threading

    path = tmp_path / "lake.duckdb"
    with DuckDBLake(path, bar_backend="parquet") as lk:
        lk.migrate()
    lakes = [DuckDBLake(path), DuckDBLake(path)]
    try:
        errors: list[BaseException] = []

        def write(lake: DuckDBLake, seed: int) -> None:
            try:
                for i in range(6):
                    start = date(2020 + i % 3, 1, 1) + timedelta(days=seed * 7)
                    lake.upsert_prices(_daily("A.US", start, 40, seed=seed + i))
            except BaseException as exc:  # pragma: no cover - reported below
                errors.append(exc)

        threads = [threading.Thread(target=write, args=(lk, n)) for n, lk in enumerate(lakes)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert errors == []
        _assert_index_matches(lakes[0])
    finally:
        for lk in lakes:
            lk.close()


# ---- the coverage page and other whole-store summaries --------------------------


def test_coverage_is_identical_on_both_stores_and_without_the_index(tmp_path):
    results = []
    for backend in ("duckdb", "parquet"):
        with DuckDBLake(tmp_path / backend / "lake.duckdb", bar_backend=backend) as lk:
            lk.migrate()
            _fill(lk)
            results.append(
                [
                    _coverage(lk),
                    _coverage(lk, ticker="A.US"),
                    _coverage(lk, interval="5m"),
                    _coverage(lk, limit=2, offset=1),
                    _last_price_day(lk),
                ]
            )
    _forget_index(tmp_path / "parquet" / "lake.duckdb")
    with DuckDBLake(tmp_path / "parquet" / "lake.duckdb") as lk:
        lk.migrate()
        assert not lk.bar_series_ready()  # bars written before 027: no index yet
        results.append(
            [
                _coverage(lk),
                _coverage(lk, ticker="A.US"),
                _coverage(lk, interval="5m"),
                _coverage(lk, limit=2, offset=1),
                _last_price_day(lk),
            ]
        )
    assert results[0] == results[1] == results[2]
    assert results[0][0][0] == 5
    assert results[0][4] == date(2024, 2, 28)


def test_coverage_reads_the_index_on_a_parquet_lake(parquet_lake):
    _fill(parquet_lake)
    # a row only the index holds proves where coverage reads from
    parquet_lake.con.execute(
        "INSERT INTO bar_series VALUES ('ONLY.INDEX', '1d', '2020-01-01', '2020-01-02', 2, now())"
    )
    total, items = _coverage(parquet_lake, ticker="ONLY.INDEX")
    assert total == 1
    assert items[0]["rows"] == 2


# ---- the one-time rebuild ----------------------------------------------------------


def test_an_existing_parquet_store_is_indexed_by_the_rebuild_command(tmp_path):
    path = tmp_path / "lake.duckdb"
    with DuckDBLake(path, bar_backend="parquet") as lk:
        lk.migrate()
        _fill(lk)
    _forget_index(path)
    with DuckDBLake(path) as lk:
        lk.migrate()
        assert not lk.bar_series_ready()
        assert _index(lk).empty
    assert bars_migrate.main(["--lake", str(path), "--rebuild-index"]) == 0
    with DuckDBLake(path) as lk:
        assert lk.bar_series_ready()
        _assert_index_matches(lk)


def test_rebuild_in_small_batches_matches(parquet_lake):
    _fill(parquet_lake)
    parquet_lake.con.execute("DELETE FROM bar_series")
    report = parquet_lake.rebuild_bar_series(batch_size=1)
    assert report.series == 5
    assert report.rows == int(parquet_lake.sql("SELECT COUNT(*) AS n FROM bars").n[0])
    _assert_index_matches(parquet_lake)


def test_an_empty_parquet_store_needs_no_rebuild(tmp_path):
    path = tmp_path / "lake.duckdb"
    with DuckDBLake(path, bar_backend="parquet") as lk:
        lk.migrate()
    _forget_index(path)
    with DuckDBLake(path) as lk:
        lk.migrate()
        assert lk.bar_series_ready()


# ---- switching stores --------------------------------------------------------------


def test_switching_stores_keeps_the_index_right(tmp_path):
    path = tmp_path / "lake.duckdb"
    with DuckDBLake(path) as lk:
        lk.migrate()
        _fill(lk)
        assert not lk.bar_series_ready()  # the table store reads the table
        lk.migrate_bars_to_parquet()
        assert lk.bar_series_ready()
        _assert_index_matches(lk)
        lk.migrate_bars_to_duckdb()
        assert not lk.bar_series_ready()


def test_a_parquet_export_of_a_table_lake_carries_a_ready_index(tmp_path):
    with DuckDBLake(tmp_path / "src" / "lake.duckdb") as lk:
        lk.migrate()
        _fill(lk)
        lk.export_database(tmp_path / "snap" / "lake.duckdb", bar_backend="parquet")
    with DuckDBLake(tmp_path / "snap" / "lake.duckdb", read_only=True) as snap:
        assert snap.bar_backend == "parquet"
        assert snap.bar_series_ready()
        _assert_index_matches(snap)


def test_a_key_clash_with_another_connection_is_retried(parquet_lake, monkeypatch):
    # Two connections that both find no index row both insert one; DuckDB
    # fails the later commit with a ConstraintException. A retry finds the
    # row and updates it, so the write must not fail.
    real_apply = bar_series._apply
    calls = {"n": 0}

    def clash_once(cur, frame):
        calls["n"] += 1
        if calls["n"] == 1:
            raise duckdb.ConstraintException(
                'Constraint Error: Duplicate key "ticker: A.US, interval: 1d, year: 2024"'
            )
        return real_apply(cur, frame)

    monkeypatch.setattr(bar_series, "_apply", clash_once)
    parquet_lake.upsert_prices(_daily("A.US", date(2024, 1, 1), 5))
    assert calls["n"] == 2
    _assert_index_matches(parquet_lake)


# ---- coverage filters and sort (the Data page's Coverage list) ------------------

_NOW = datetime(2025, 1, 3, tzinfo=UTC)


def _cov(lake: DuckDBLake, **kw) -> tuple[int, list[tuple[str, str]]]:
    page = _market(lake).coverage(limit=kw.pop("limit", 50), offset=0, now=_NOW, **kw)
    return page.total, [(r.ticker, r.interval) for r in page.items]


@pytest.mark.parametrize("backend", ["duckdb", "parquet"])
def test_coverage_filters_sorts_and_sends_utc_times(tmp_path, backend):
    with DuckDBLake(tmp_path / "lake.duckdb", bar_backend=backend) as lk:
        lk.migrate()
        _fill(lk)
        # the text filter matches part of the ticker, any case
        assert _cov(lk, q="a.") == (3, [("A.US", "1d"), ("A.US", "1h"), ("A.US", "5m")])
        # freshness by the sessions of the ticker's exchange (REQ-DATA-FRESH-4)
        assert _cov(lk, freshness="fresh") == (3, [("A.US", "1h"), ("A.US", "5m"), ("ES=F", "5m")])
        assert _cov(lk, freshness="old") == (2, [("A.US", "1d"), ("B.US", "1d")])
        assert _cov(lk, freshness="stale") == (0, [])
        # sort on a column, then ticker and interval; the total is unchanged
        total, rows = _cov(lk, sort="rows", dir="asc")
        assert total == 5
        assert rows[:2] == [("A.US", "1h"), ("ES=F", "5m")]
        assert _cov(lk, sort="last_bar", dir="desc", limit=1) == (5, [("A.US", "5m")])
        assert _cov(lk, sort="ticker", dir="desc", limit=1) == (5, [("ES=F", "5m")])
        # bar times are naive UTC in the lake; the view says so
        item = _market(lk).coverage(limit=1, offset=0).items[0]
        assert item.first_bar.tzinfo is UTC
        assert item.last_bar.tzinfo is UTC


@pytest.mark.parametrize("backend", ["duckdb", "parquet"])
def test_the_freshness_summary_counts_the_tickers_that_still_trade(tmp_path, backend):
    """REQ-DATA-PERF-1: the Data page's first sentence from one small read.
    REQ-DATA-FRESH-4: it and the coverage rows use the same rule."""
    monday = datetime(2025, 1, 13, 12, tzinfo=UTC)
    with DuckDBLake(tmp_path / "lake.duckdb", bar_backend=backend) as lk:
        lk.migrate()
        market = _market(lk)
        empty = market.price_freshness(now=monday)
        assert (empty.tickers, empty.stored, empty.fresh_to, empty.oldest) == (0, 0, None, None)
        lk.upsert_prices(_daily("NOW.US", date(2025, 1, 6), 5))  # to Friday the 10th
        lk.upsert_prices(_daily("LATE.US", date(2025, 1, 6), 3))  # Thursday was a holiday
        lk.upsert_prices(_daily("OLD.LSE", date(2024, 12, 2), 3))
        lk.upsert_prices(_daily("GONE.US", date(2020, 1, 6), 3))
        lk.sql(
            "INSERT INTO instruments (id, asset_class, is_delisted) VALUES ('GONE.US', 'equity', true)"
        )
        got = market.price_freshness(now=monday)
        assert (got.tickers, got.fresh, got.behind, got.stored) == (3, 1, 2, 4)
        assert got.fresh_to == date(2025, 1, 10)
        assert got.oldest == date(2024, 12, 4)
        rows = {r.ticker: r for r in market.coverage(limit=9, offset=0, now=monday).items}
        assert (rows["NOW.US"].freshness, rows["NOW.US"].missed_sessions) == ("fresh", 0)
        assert (rows["LATE.US"].freshness, rows["LATE.US"].missed_sessions) == ("stale", 1)
        assert rows["OLD.LSE"].freshness == "old"
        for label in ("fresh", "stale", "old"):
            page = market.coverage(freshness=label, limit=9, offset=0, now=monday)
            assert {r.ticker for r in page.items} == {
                t for t, r in rows.items() if r.freshness == label
            }


def test_the_data_pages_first_reads_are_quick_on_a_full_size_index(tmp_path):
    """REQ-DATA-PERF-1: the freshness sentence and the first page of rows
    over 60,000 series. They take well under 0.2 s each. The bound leaves
    room for a busy runner, and fails a read of every series' bars."""
    with DuckDBLake(tmp_path / "lake.duckdb", bar_backend="parquet") as lk:
        lk.migrate()
        lk.upsert_prices(_daily("AAA.US", date(2025, 1, 6), 5))
        lk.sql(
            """
            INSERT INTO bar_series
            SELECT 'T' || n || '.' || ['US', 'LSE', 'XETRA', 'PA', 'TO', 'CC'][1 + n % 6],
                   CASE WHEN n % 2 = 0 THEN '1d' ELSE '1w' END,
                   TIMESTAMP '2000-01-03', TIMESTAMP '2025-01-10' - INTERVAL 1 DAY * (n % 9),
                   6000, TIMESTAMP '2025-01-11'
              FROM range(60000) t(n)
            """
        )
        market = _market(lk)
        now = datetime(2025, 1, 13, 12, tzinfo=UTC)
        assert market.price_freshness(now=now).tickers == 30_001  # also builds the calendars
        for read in (
            lambda: market.price_freshness(now=now),
            lambda: market.coverage(limit=25, offset=0, now=now),
            lambda: market.coverage(freshness="stale", limit=25, offset=0, now=now),
        ):
            started = perf_counter()
            read()
            assert perf_counter() - started < 1.0


def test_coverage_refuses_an_unknown_sort(parquet_lake):
    with pytest.raises(ValidationError):
        _market(parquet_lake).coverage(limit=5, offset=0, sort="rows; DROP TABLE bars")


# ---- the close before a bulk day ---------------------------------------------


def _year_file(lake: DuckDBLake, ticker: str, year: int):
    [path] = [p for p in lake.bar_store.files(tickers=[ticker]) if f"year={year}" in str(p)]
    return path


def test_the_previous_closes_open_only_the_years_of_the_lookback(parquet_lake):
    """The daily top-up asks for tens of thousands of tickers for one missed
    day. Reading every year of each took hours on the full lake."""
    days = _daily("A.US", date(2022, 12, 1), 500, seed=1)
    parquet_lake.upsert_prices(days)
    _year_file(parquet_lake, "A.US", 2022).write_bytes(b"not a parquet file")
    got = previous_closes(parquet_lake, ["A.US", "NONE.US"], date(2024, 1, 3))
    want = days.loc[days["date"] == date(2024, 1, 2), "close"].iloc[0]
    assert got == {"A.US": pytest.approx(want)}


def test_the_previous_close_is_found_across_the_new_year(parquet_lake):
    days = _daily("A.US", date(2023, 12, 1), 31, seed=1)  # to 31 December
    parquet_lake.upsert_prices(days)
    got = previous_closes(parquet_lake, ["A.US"], date(2024, 1, 3))
    assert got == {"A.US": pytest.approx(days["close"].iloc[-1])}


def test_a_year_file_the_disk_lost_does_not_stop_the_previous_closes(parquet_lake):
    days = _daily("A.US", date(2023, 12, 1), 31, seed=1)
    parquet_lake.upsert_prices(days)
    parquet_lake.upsert_prices(_daily("B.US", date(2023, 12, 1), 31, seed=2))
    _year_file(parquet_lake, "B.US", 2023).unlink()
    got = previous_closes(parquet_lake, ["A.US", "B.US"], date(2024, 1, 3))
    assert got == {"A.US": pytest.approx(days["close"].iloc[-1])}
