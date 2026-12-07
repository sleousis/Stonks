"""Settings a container sets through its environment: the assistant's model
endpoint and the lake's DuckDB memory, spill folder and threads."""

from __future__ import annotations

from pathlib import Path

import pytest

from stonks.config import load_settings
from stonks.store.duck import DuckLimits, apply_limits
from stonks.store.lake import DuckDBLake


def _cfg(tmp_path: Path, body: str = "") -> Path:
    cfg = tmp_path / "cfg.toml"
    cfg.write_text(body, encoding="utf-8")
    return cfg


def test_ai_base_url_env_sets_the_assistant_endpoint(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("STONKS_AI_BASE_URL", " http://model-server:11434/v1 ")
    settings = load_settings(_cfg(tmp_path, '[assistant]\nbase_url = "http://toml:1/v1"\n'))
    assert settings.assistant.base_url == "http://model-server:11434/v1"
    assert settings.assistant.enabled


def test_blank_ai_base_url_keeps_toml(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("STONKS_AI_BASE_URL", "  ")
    settings = load_settings(_cfg(tmp_path, '[assistant]\nbase_url = "http://toml:1/v1"\n'))
    assert settings.assistant.base_url == "http://toml:1/v1"


def test_duck_limits_from_env() -> None:
    limits = DuckLimits.from_env(
        {
            "STONKS_DUCKDB_MEMORY_LIMIT": "6GB",
            "STONKS_DUCKDB_TEMP_DIRECTORY": "/data/tmp/duckdb",
            "STONKS_DUCKDB_THREADS": "8",
        }
    )
    assert limits == DuckLimits(memory_limit="6GB", temp_directory="/data/tmp/duckdb", threads=8)


def test_duck_limits_default_to_none() -> None:
    assert DuckLimits.from_env({}) == DuckLimits()
    assert DuckLimits.from_env({"STONKS_DUCKDB_MEMORY_LIMIT": " "}) == DuckLimits()


@pytest.mark.parametrize("bad", ["lots", "6GB; DROP TABLE x", "-1GB", "6 parsecs"])
def test_bad_memory_limit_is_refused(bad: str) -> None:
    with pytest.raises(ValueError, match="STONKS_DUCKDB_MEMORY_LIMIT"):
        DuckLimits.from_env({"STONKS_DUCKDB_MEMORY_LIMIT": bad})


@pytest.mark.parametrize("bad", ["0", "many", "-2"])
def test_bad_threads_is_refused(bad: str) -> None:
    with pytest.raises(ValueError, match="STONKS_DUCKDB_THREADS"):
        DuckLimits.from_env({"STONKS_DUCKDB_THREADS": bad})


def test_lake_applies_the_env_limits(tmp_path, monkeypatch) -> None:
    spill = tmp_path / "spill's"  # a quote in the path stays quoted
    monkeypatch.setenv("STONKS_DUCKDB_MEMORY_LIMIT", "512MB")
    monkeypatch.setenv("STONKS_DUCKDB_TEMP_DIRECTORY", str(spill))
    monkeypatch.setenv("STONKS_DUCKDB_THREADS", "2")
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        con = lake.con
        mem = con.execute("SELECT current_setting('memory_limit')").fetchone()[0]
        temp = con.execute("SELECT current_setting('temp_directory')").fetchone()[0]
        threads = con.execute("SELECT current_setting('threads')").fetchone()[0]
    assert mem.replace(" ", "").upper().startswith(("488", "512"))  # MiB or MB spelling
    assert Path(temp) == spill
    assert int(threads) == 2


def test_lake_without_env_keeps_duckdb_defaults(tmp_path, monkeypatch) -> None:
    for name in (
        "STONKS_DUCKDB_MEMORY_LIMIT",
        "STONKS_DUCKDB_TEMP_DIRECTORY",
        "STONKS_DUCKDB_THREADS",
    ):
        monkeypatch.delenv(name, raising=False)
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        temp = lake.con.execute("SELECT current_setting('temp_directory')").fetchone()[0]
    assert temp.endswith(".tmp")


def test_read_only_lake_takes_the_limits(tmp_path, monkeypatch) -> None:
    path = tmp_path / "lake.duckdb"
    DuckDBLake(path).close()
    monkeypatch.setenv("STONKS_DUCKDB_MEMORY_LIMIT", "1GB")
    with DuckDBLake(path, read_only=True) as lake:
        mem = lake.con.execute("SELECT current_setting('memory_limit')").fetchone()[0]
    assert mem.replace(" ", "").upper().startswith(("953", "1.0", "1000", "1GB"))


def test_apply_limits_with_nothing_set_runs_no_statement() -> None:
    class Boom:
        def execute(self, *_a: object) -> None:
            raise AssertionError("no SET expected")

    apply_limits(Boom(), DuckLimits())  # type: ignore[arg-type]
