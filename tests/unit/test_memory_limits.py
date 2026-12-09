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


def _bytes(shown: str) -> float:
    number, unit = shown.split()
    return float(number) * {"KiB": 2**10, "MiB": 2**20, "GiB": 2**30, "TiB": 2**40}[unit]


def test_without_a_setting_duckdb_takes_the_smaller_of_the_cap_and_a_share_of_ram():
    """Owner decision 2026-12-09: the app, Ollama's model and Windows share
    one PC, so DuckDB no longer keeps its own 80 percent of RAM. Without
    [lake] duckdb_memory_limit every connection gets the smaller of
    DEFAULT_MEMORY_CAP and DEFAULT_MEMORY_FRACTION of RAM."""
    duck.configure_limits()
    assert duck.memory_limit() is None
    total = memory.total_ram_bytes()
    assert total is not None
    want = min(duck.DEFAULT_MEMORY_CAP_BYTES, int(total * duck.DEFAULT_MEMORY_FRACTION))
    con = duck.connect_memory()
    try:
        # DuckDB shows sizes rounded (6.4 GiB), so compare as it shows them
        assert _setting(con, "memory_limit") == _as_duckdb_shows(f"{want // 2**20}MiB")
    finally:
        con.close()


@pytest.mark.parametrize(
    ("total_gib", "want_gib"),
    [
        (31.13, 12.0),  # the owner's PC: 40 percent is 12.45 GiB, the cap wins
        (64.0, 12.0),
        (16.0, 6.4),  # a smaller PC: the share wins
        (8.0, 3.2),
    ],
)
def test_the_default_limit_on_a_given_machine(total_gib, want_gib):
    got = duck.default_memory_limit_bytes(int(total_gib * 2**30))
    assert got is not None
    assert abs(got - want_gib * 2**30) < 2**20


def test_the_default_limit_with_unknown_ram_is_the_cap():
    assert duck.default_memory_limit_bytes(None) == duck.DEFAULT_MEMORY_CAP_BYTES


def test_the_default_lowers_duckdbs_own_default(tmp_path):
    """DuckDB alone takes 80 percent of RAM. The default cap is lower on
    every machine, on the lake file too."""
    duck.configure_limits()
    plain = duckdb.connect()
    try:
        duckdb_default = _bytes(_setting(plain, "memory_limit"))
    finally:
        plain.close()
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        got = _bytes(_setting(lake.con, "memory_limit"))
    assert got < duckdb_default
    assert got <= _bytes(_as_duckdb_shows(f"{duck.DEFAULT_MEMORY_CAP_BYTES // 2**20}MiB"))


def test_a_configured_limit_above_the_default_is_kept():
    """[lake] duckdb_memory_limit overrides the default both ways."""
    duck.configure_limits(memory_limit="20GiB")
    con = duck.connect_memory()
    try:
        assert _setting(con, "memory_limit") == _as_duckdb_shows("20GiB")
    finally:
        con.close()


def test_the_default_never_raises_a_lower_value_when_ram_is_unknown(monkeypatch):
    monkeypatch.setattr(duck, "total_ram_bytes", lambda: None)
    duck.configure_limits()
    con = duckdb.connect()
    try:
        con.execute("SET memory_limit = '64MiB'")  # stands for a small machine
        duck.apply_limits(con)
        assert _setting(con, "memory_limit") == _as_duckdb_shows("64MiB")
    finally:
        con.close()


def test_every_connection_can_spill_to_disk(tmp_path):
    """Under the cap a big query slows down instead of failing: the lake and
    the scratch databases keep a spill folder."""
    duck.configure_limits()
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        assert _setting(lake.con, "temp_directory")
    con = duck.connect_memory()
    try:
        assert _setting(con, "temp_directory")
    finally:
        con.close()


def test_a_query_larger_than_the_limit_spills_instead_of_failing(tmp_path):
    duck.configure_limits(memory_limit="64MiB", threads=2)
    sql = (
        "SELECT count(*) FROM (SELECT i, md5(i::VARCHAR) AS s FROM range(3000000) t(i) ORDER BY s)"
    )
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        assert lake.con.execute(sql).fetchall() == [(3000000,)]


def test_the_cli_backfill_owns_its_process_limit_and_a_later_lake_keeps_it(tmp_path):
    """One owner per connection: the CLI backfill's 1GB is this process's
    limit, so a lake opened later on the same file (DuckDB shares one
    database per file in a process) does not put the global value back."""
    from stonks.ingest.backfill.service import limit_duckdb
    from stonks.ingest.backfill.settings import BackfillSettings

    duck.configure_limits(memory_limit="2GiB")
    path = tmp_path / "lake.duckdb"
    with DuckDBLake(path) as lake:
        limit_duckdb(lake, BackfillSettings())
        assert _setting(lake.con, "memory_limit") == _as_duckdb_shows("1GB")
        assert _setting(lake.con, "threads") == "2"
        with DuckDBLake(path) as other:
            assert _setting(other.con, "memory_limit") == _as_duckdb_shows("1GB")
        assert _setting(lake.con, "memory_limit") == _as_duckdb_shows("1GB")


def test_the_in_app_backfill_leaves_the_lake_limit_to_lake_settings():
    """In the app the lake database is shared by every connection, so the
    in-app backfill never sets its own limit: [lake] owns it there."""
    import inspect

    from stonks.app import backfill_job

    assert "limit_duckdb" not in inspect.getsource(backfill_job)
    assert "memory_limit" not in inspect.getsource(backfill_job)


# ---- a malformed [lake] duckdb_memory_limit (P49) ----------------------------


@pytest.mark.parametrize("bad", ["8G", "lots", "-1GB"])
def test_the_config_model_refuses_a_malformed_limit_with_a_plain_message(bad):
    from pydantic import ValidationError

    from stonks.config import LakeConfig

    with pytest.raises(ValidationError, match="not a size like 8GB"):
        LakeConfig(duckdb_memory_limit=bad)
    assert LakeConfig(duckdb_memory_limit=" 8GB ").duckdb_memory_limit == "8GB"


def test_settings_with_a_malformed_limit_fall_back_with_a_warning(tmp_path, caplog):
    from stonks.config import load_settings

    toml = tmp_path / "config.toml"
    toml.write_text('[lake]\nduckdb_memory_limit = "8G"\n', encoding="utf-8")
    with caplog.at_level("WARNING", logger="stonks.config"):
        settings = load_settings(toml)
    assert settings.lake.duckdb_memory_limit == ""
    assert "duckdb_memory_limit" in caplog.text and "8G" in caplog.text


def test_the_app_starts_with_a_malformed_limit(tmp_path):
    from stonks.app.context import AppContext
    from stonks.config import Settings

    settings = Settings()
    settings.lake.duckdb_memory_limit = "8G"  # assigned past validation
    AppContext(settings)  # never raises (P49)
    assert duck.memory_limit() is None


def test_a_console_override_of_the_limit_is_refused_plainly():
    from stonks.config import Settings
    from stonks.config_overrides.apply import NotEditable, apply_override

    with pytest.raises(NotEditable):
        apply_override(Settings(), "lake.duckdb_memory_limit", "8G")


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
