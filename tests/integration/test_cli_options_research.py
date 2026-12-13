"""``stonks options covered-calls | stress | surface`` (REQ-ADV-OPTVIEW-8,
REQ-ADV-OPTRISK-6, REQ-ADV-OPTPRICE-9). Synthetic chains, hermetic."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from typer.testing import CliRunner

from stonks.cli import app
from stonks.options.ingest import ingest_option_quotes
from stonks.options.synthetic import SyntheticChainSpec, SyntheticOptionSource
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

CONFIG = """
[lake]
path = "data/lake.duckdb"
[state]
path = "data/state.sqlite"
[registry]
artifacts_dir = "data/artifacts"
""".strip()
DAY = date(2026, 1, 30)


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("STONKS_DATA_DIR", raising=False)
    # cached loggers from the shell would hide later log captures
    monkeypatch.setattr("stonks.cli.configure_logging", lambda **_: None)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "default.toml").write_text(CONFIG)
    (tmp_path / "data").mkdir()
    with DuckDBLake(tmp_path / "data" / "lake.duckdb") as lake:
        lake.migrate()
        src = SyntheticOptionSource(
            {"UP.US": {DAY - timedelta(days=1): 150.0, DAY: 150.0}},
            SyntheticChainSpec(horizon_days=70),
            fixed_strikes={"UP.US": [float(k) for k in range(120, 185, 5)]},
        )
        ingest_option_quotes(src, lake, ["UP.US"], since=DAY - timedelta(days=1), until=DAY)
    with SqliteState(tmp_path / "data" / "state.sqlite") as state:
        state.migrate()
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json, total_value,"
            " portfolio_id, source) VALUES ('2026-01-30T21:00:00+00:00', '2026-01-30', 1000, ?,"
            " 0, 'pf_default', 'tick')",
            [json.dumps({"UP.US": 300.0})],
        )
    return tmp_path


def _run(*args: str):
    out = CliRunner().invoke(app, ["options", *args], terminal_width=220)
    assert out.exit_code == 0, out.output
    return out.output


def test_covered_calls(workdir):
    text = _run("covered-calls", "--delta", "0.3", "--dte", "30")
    assert "UP.US" in text and "UP.US:" in text and "%" in text


def test_stress(workdir):
    text = _run("stress", "UP.US", "--structure", "long_call", "--delta", "0.4")
    assert "-20%" in text and "+20%" in text and "vol +10 pts" in text


def test_surface(workdir):
    text = _run("surface", "UP.US")
    assert "no static arbitrage found" in text
