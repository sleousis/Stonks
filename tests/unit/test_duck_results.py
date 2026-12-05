"""DuckDB 2.0 refuses register, unregister and append while a result from
execute() is unfinished ("connection has an unfinished result"). A read
such as ``con.execute(...).fetchone()`` leaves that result open, so every
frame Stonks exposes to SQL goes through ``stonks.store.duck``, which
finishes the pending result first. No network."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.store.duck import append_frame, finish_pending, registered
from stonks.store.lake import DuckDBLake


def _con_with_pending_result() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("CREATE TABLE t (i BIGINT)")
    con.execute("INSERT INTO t SELECT range FROM range(5000)")
    con.execute("SELECT * FROM t").fetchone()  # leaves the result unfinished
    return con


def test_bare_register_after_partial_fetch_is_refused() -> None:
    """Documents the DuckDB 2.0 rule the helper exists for."""
    con = _con_with_pending_result()
    with pytest.raises(duckdb.Error, match="unfinished result"):
        con.register("x", pd.DataFrame({"i": [1]}))


def test_registered_after_partial_fetch() -> None:
    con = _con_with_pending_result()
    with registered(con, "x", pd.DataFrame({"i": [7, 8]})):
        con.execute("SELECT count(*) FROM x").fetchone()  # unfinished again
        assert con.execute("SELECT sum(i) FROM x").fetchone() == (15,)
    with pytest.raises(duckdb.Error):
        con.execute("SELECT * FROM x").fetchall()


def test_registered_unregisters_when_the_block_raises() -> None:
    con = _con_with_pending_result()
    with pytest.raises(RuntimeError), registered(con, "x", pd.DataFrame({"i": [1]})):
        con.execute("SELECT * FROM t").fetchone()
        raise RuntimeError("boom")
    with pytest.raises(duckdb.Error):
        con.execute("SELECT * FROM x").fetchall()


def test_append_frame_after_partial_fetch() -> None:
    con = _con_with_pending_result()
    append_frame(con, "t", pd.DataFrame({"i": [-1]}))
    assert con.execute("SELECT count(*) FROM t WHERE i = -1").fetchone() == (1,)


def test_finish_pending_keeps_a_write_with_returning() -> None:
    """Finishing runs the statement to its end; it never cancels a write."""
    con = duckdb.connect()
    con.execute("CREATE TABLE t (i BIGINT)")
    con.execute("INSERT INTO t SELECT range FROM range(10000) RETURNING i")
    finish_pending(con)
    finish_pending(con)  # nothing pending is fine
    assert con.execute("SELECT count(*) FROM t").fetchone() == (10000,)


def test_lake_upsert_after_partial_fetch(tmp_path: Path) -> None:
    """The first 2.0 failure: lake._registered after a fetchone read."""
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        lake.con.execute("SELECT count(*) FROM instruments").fetchone()
        frame = pd.DataFrame(
            {
                "ticker": ["AAA.US"],
                "timestamp": [pd.Timestamp("2025-01-02")],
                "open": [1.0],
                "high": [1.0],
                "low": [1.0],
                "close": [1.0],
                "adj_close": [1.0],
                "volume": [10],
            }
        )
        lake.upsert_bars(frame, Interval.DAY_1)
        lake.con.execute("SELECT count(*) FROM instruments").fetchone()
        lake.upsert_bars(frame, Interval.DAY_1)
        bars = lake.get_bars("AAA.US", Interval.DAY_1, "2025-01-01", "2025-01-03")
        assert len(bars) == 1
