"""The company names the figure check reads an answer with (CHAT-GRND-1)."""

from __future__ import annotations

from pathlib import Path

from stonks.app.assistant_names import MOST_NAMES, company_names
from stonks.store.lake import DuckDBLake


def _lake(tmp_path: Path) -> DuckDBLake:
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    lake.con.execute(
        "INSERT INTO instruments (id, name, asset_class) VALUES"
        " ('AAPL.US', 'Apple Inc', 'equity'), ('KO.US', NULL, 'equity'),"
        " ('MSFT.US', 'Microsoft Corporation', 'equity')"
    )
    return lake


def test_the_names_of_the_asked_tickers_only(tmp_path: Path):
    lake = _lake(tmp_path)
    assert company_names(lake, ["AAPL.US", "KO.US", "NOPE.US"]) == {"AAPL.US": "Apple Inc"}
    assert company_names(lake, []) == {}


def test_a_very_long_list_is_cut_and_never_a_huge_query(tmp_path: Path):
    lake = _lake(tmp_path)
    many = [f"T{n}.US" for n in range(MOST_NAMES)]
    assert company_names(lake, ["AAPL.US", *many, "MSFT.US"]) == {"AAPL.US": "Apple Inc"}
