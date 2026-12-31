"""``stonks raw-trades``: what is stored, what a fetch takes, and the fetch
(REQ-LEAD-TICK-1, -2). The commands also work while the app holds the lake."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import duckdb
import pandas as pd
import pytest
from typer.testing import CliRunner

from stonks.app.context import AppContext
from stonks.cli import app
from stonks.ingest.sources.base import PlanLacksDataError
from stonks.raw_trades.store import RawTradeStore
from stonks.store import lake as lake_mod
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

WEEK = ["AAPL.US", "--start", "2026-03-16", "--end", "2026-03-18"]


class Vendor:
    """One trade a minute, or a plan without trades."""

    source_id = "eodhd"

    def __init__(self) -> None:
        self.calls = 0
        self.refuses = False

    def serves_trades(self, ticker: str) -> bool:
        return ticker.endswith(".US")

    def fetch_trades(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame:
        self.calls += 1
        if self.refuses:
            raise PlanLacksDataError("The plan of this install has no trades.")
        base = start.astimezone(UTC).replace(tzinfo=None)
        minutes = int((end - start).total_seconds() // 60)
        return pd.DataFrame(
            {
                "timestamp": [base + timedelta(minutes=i) for i in range(minutes)],
                "price": [100.0] * minutes,
                "size": [10.0] * minutes,
                "seq": list(range(minutes)),
            }
        )


@pytest.fixture
def vendor(tmp_path, monkeypatch) -> Vendor:
    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("COLUMNS", "300")
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()
    found = Vendor()
    monkeypatch.setattr(AppContext, "build_source", lambda self, source_id=None: found)
    return found


def _run(*args: str, **kwargs):
    return CliRunner().invoke(app, ["raw-trades", *args], **kwargs)


def test_the_plan_is_shown_and_nothing_is_fetched(vendor) -> None:
    shown = _run("plan", *WEEK)
    assert shown.exit_code == 0, shown.output
    assert "3 trading days, 39 calls of the data plan" in shown.output
    assert "3 days have no stored volume" in shown.output
    assert vendor.calls == 0
    assert json.loads(_run("plan", *WEEK, "--json").output)["calls"] == 39


def test_a_fetch_asks_first_and_then_fills_the_store(vendor, tmp_path, monkeypatch) -> None:
    nobody = _run("fetch", *WEEK)  # no terminal: a usage error, not a wait
    assert nobody.exit_code == 2 and vendor.calls == 0
    monkeypatch.setattr("stonks.cli_common.interactive", lambda: True)
    declined = _run("fetch", *WEEK, input="n\n")
    assert declined.exit_code == 1 and vendor.calls == 0

    done = _run("fetch", *WEEK, "--yes")
    assert done.exit_code == 0, done.output
    assert "3 days, 1,170 trades" in done.output
    assert RawTradeStore(tmp_path / "raw_trades").fetched_days("AAPL.US") == {
        date(2026, 3, 16),
        date(2026, 3, 17),
        date(2026, 3, 18),
    }
    stored = _run("status")
    assert "off: 3 of 90 days" in stored.output and "data vendor" in stored.output
    assert json.loads(_run("status", "--json").output)["days"] == 3
    assert "already here" in _run("fetch", *WEEK, "--yes").output


def test_what_cannot_be_fetched_is_one_sentence(vendor) -> None:
    wrong = _run("plan", "SAP.XETRA", *WEEK[1:])
    assert wrong.exit_code == 1 and "US listings only" in wrong.output
    vendor.refuses = True
    refused = _run("fetch", *WEEK, "--yes")
    assert refused.exit_code == 1
    assert "The plan of this install has no trades." in refused.output
    assert "Traceback" not in refused.output


def test_it_works_while_the_app_holds_the_lake(vendor, monkeypatch) -> None:
    def held(*_args, **_kwargs):
        raise duckdb.IOException(
            'IO Error: Could not set lock on file "lake.duckdb": Conflicting lock is held'
        )

    monkeypatch.setattr(lake_mod.duckdb, "connect", held)
    shown = _run("plan", *WEEK)
    assert shown.exit_code == 0, shown.output
    assert "3 days have no stored volume" in shown.output
