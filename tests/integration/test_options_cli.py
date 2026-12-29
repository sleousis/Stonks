"""``stonks options ingest|chain|strategies|backtest`` over a temp lake,
with the synthetic source standing in for the vendor (hermetic)."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pandas as pd
import pytest
from typer.testing import CliRunner

from stonks.accounts.users import UserRepository
from stonks.cli import app
from stonks.options.synthetic import SyntheticChainSpec, SyntheticOptionSource
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

DAYS = [date(2025, 1, 2) + timedelta(days=i) for i in range(40)]
DAYS = [d for d in DAYS if d.weekday() < 5]
CLOSES = {d: 100.0 + 0.3 * i for i, d in enumerate(DAYS)}


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("STONKS_DATA_DIR", str(data))
    monkeypatch.setenv("COLUMNS", "250")
    with DuckDBLake(data / "lake.duckdb") as lake:
        lake.migrate()
        lake.upsert_prices(
            pd.DataFrame(
                [
                    {
                        "ticker": "X.US",
                        "date": d,
                        "open": c,
                        "high": c,
                        "low": c,
                        "close": c,
                        "adj_close": c,
                        "volume": 1e6,
                    }
                    for d, c in CLOSES.items()
                ]
            )
        )
    src = SyntheticOptionSource(
        {"X.US": CLOSES},
        SyntheticChainSpec(horizon_days=50),
        fixed_strikes={"X.US": [float(k) for k in range(80, 125, 5)]},
    )
    monkeypatch.setattr("stonks.cli._build_source", lambda settings, source_id: src)
    return data


def run(*args: str):
    return CliRunner().invoke(app, ["options", *args])


def test_ingest_chain_strategies_and_backtest(data_dir):
    result = run("ingest", "--underlyings", "X.US", "--source", "synthetic")
    assert result.exit_code == 0, result.output
    assert "ok 1, failed 0" in result.output

    day = DAYS[5].isoformat()
    shown = run("chain", "X.US", "--as-of", day, "--expiry", "2025-01-17")
    assert shown.exit_code == 0, shown.output
    assert "X.US:2025-01-17:C:100" in shown.output

    listed = run("strategies")
    assert listed.exit_code == 0 and "covered_call" in listed.output

    bt = run(
        "backtest",
        "cash_secured_put",
        "--underlyings",
        "X.US",
        "--start",
        DAYS[0].isoformat(),
        "--end",
        DAYS[-1].isoformat(),
        "--validate",
    )
    assert bt.exit_code == 0, bt.output
    assert "cash_secured_put:" in bt.output and "fill_stress" in bt.output

    bad = run("backtest", "nope", "--underlyings", "X.US", "--start", day, "--end", day)
    assert bad.exit_code != 0


def test_ingest_reports_failures(data_dir):
    result = run("ingest", "--underlyings", "NOPE.US", "--source", "synthetic")
    assert result.exit_code == 0 and "failed 1" in result.output and "NOPE.US" in result.output


def test_a_strategy_runs_on_paper_from_the_shell(data_dir):
    """REQ-LEAD-OPT-1: start, one day, the list and the stop."""
    with SqliteState(data_dir / "state.sqlite") as state:
        state.migrate()
        UserRepository(state).create(
            display_name="Tess", role="trader", actor="test", email="tess@example.com"
        )
    assert run("ingest", "--underlyings", "X.US", "--source", "synthetic").exit_code == 0
    who = ("--user", "tess@example.com")

    started = run("paper-start", "vertical_spread", *who, "--underlyings", "X.US", "--cash", "5000")
    assert started.exit_code == 0, started.output
    assert "not yet: it ran on paper for 0 of 20 trading days" in started.output

    listed = run("runs", *who, "--json")
    found = json.loads(listed.stdout)[0]
    assert found["paper"] and found["underlyings"] == ["X.US"] and found["starting_cash"] == 5000

    early = run("paper-day", "--as-of", DAYS[-1].isoformat())
    assert early.exit_code == 0 and "before the strategy started" in early.output
    with SqliteState(data_dir / "state.sqlite") as state:  # as if it had started then
        state.execute("UPDATE option_strategy_runs SET started_at = '2025-01-02T08:00:00+00:00'")
    day = run("paper-day", "--as-of", DAYS[-1].isoformat())
    assert day.exit_code == 0, day.output
    after = json.loads(run("runs", *who, "--json").stdout)[0]
    assert [d["status"] for d in after["days"]] == ["synthetic"]  # made-up quotes never count
    assert next(s for s in after["evidence"] if s["id"] == "paper_days")["have"] == 0

    stopped = run("paper-stop", found["id"], *who, "--reason", "seen enough")
    assert stopped.exit_code == 0, stopped.output
    assert json.loads(run("runs", *who, "--json").stdout)[0]["status"] == "stopped"


def test_a_bad_start_from_the_shell_says_why(data_dir):
    with SqliteState(data_dir / "state.sqlite") as state:
        state.migrate()
        UserRepository(state).create(
            display_name="Tess", role="trader", actor="test", email="tess@example.com"
        )
    got = run("paper-start", "nope", "--user", "tess@example.com", "--underlyings", "X.US")
    assert got.exit_code != 0
    assert "unknown options strategy" in got.output


def test_chain_says_stale_and_flat_and_iv_history_shows(data_dir):
    """REQ-ADV-OPTDATA-10, -14 and REQ-ADV-OPTPRICE-11 at the terminal."""
    assert run("ingest", "--underlyings", "X.US", "--source", "synthetic").exit_code == 0
    shown = run("chain", "X.US", "--as-of", DAYS[5].isoformat())
    assert shown.exit_code == 0, shown.output
    assert "Stale: quotes from" in shown.output
    assert "Priced at a flat 0.00% interest rate" in shown.output

    hist = run("iv-history", "X.US", "--as-of", DAYS[-1].isoformat())
    assert hist.exit_code == 0, hist.output
    assert "IV rank" in hist.output and "30" in hist.output
    assert run("iv-history", "NOPE.US").exit_code != 0
