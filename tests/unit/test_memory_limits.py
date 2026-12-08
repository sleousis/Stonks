"""Memory caps: the process probe, DuckDB's memory_limit on every
connection, and the job memory limit (incident 2026-12-08)."""

from __future__ import annotations

import duckdb
import pytest

from stonks import memory
from stonks.store import duck
from stonks.store.lake import DuckDBLake


@pytest.fixture(autouse=True)
def _reset_limits():
    yield
    duck.configure_limits()


def _setting(con: duckdb.DuckDBPyConnection, name: str) -> str:
    row = con.execute(f"SELECT current_setting('{name}')").fetchone()
    assert row is not None
    return str(row[0])


def _as_duckdb_shows(value: str) -> str:
    con = duckdb.connect()
    try:
        con.execute(f"SET memory_limit = '{value}'")
        return _setting(con, "memory_limit")
    finally:
        con.close()


def test_the_probe_reads_this_process_and_the_machine():
    private = memory.process_private_bytes()
    total = memory.total_ram_bytes()
    assert private is not None and private > 10 * 2**20
    assert total is not None and total > private


def test_an_in_memory_connection_takes_the_configured_limit():
    duck.configure_limits(memory_limit="1GiB", threads=2)
    con = duck.connect_memory()
    try:
        assert _setting(con, "memory_limit") == _as_duckdb_shows("1GiB")
        assert _setting(con, "threads") == "2"
    finally:
        con.close()


def test_the_lake_connection_takes_the_configured_limit(tmp_path):
    duck.configure_limits(memory_limit="768MiB")
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        assert _setting(lake.con, "memory_limit") == _as_duckdb_shows("768MiB")


def test_without_a_setting_the_limit_is_a_fraction_of_ram():
    duck.configure_limits()
    total = memory.total_ram_bytes()
    assert total is not None
    expected = f"{int(total * duck.DEFAULT_MEMORY_FRACTION) // 2**20}MiB"
    assert duck.memory_limit() == expected
    con = duck.connect_memory()
    try:
        assert _setting(con, "memory_limit") == _as_duckdb_shows(expected)
    finally:
        con.close()


@pytest.mark.parametrize("bad", ["lots", "1 GB; DROP TABLE bars", "-1GB"])
def test_a_malformed_limit_is_refused(bad):
    with pytest.raises(ValueError, match="size like"):
        duck.configure_limits(memory_limit=bad)


def test_the_job_limit_is_a_fraction_of_ram_unless_set():
    from stonks.config import JobsConfig

    total = memory.total_ram_bytes()
    assert total is not None
    assert JobsConfig().memory_limit_bytes() == int(total * 0.5)
    assert JobsConfig(memory_limit_gb=3).memory_limit_bytes() == 3 * 2**30
    assert JobsConfig(memory_limit_gb=0, memory_fraction=0).memory_limit_bytes() is None
