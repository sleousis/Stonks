"""Option quote rows and size per underlying (REQ-ADV-OPTDATA-16)."""

from __future__ import annotations

from datetime import date

from typer.testing import CliRunner

from stonks.options.ingest import ingest_option_quotes
from stonks.options.store import OptionStore
from stonks.options.synthetic import SyntheticChainSpec, SyntheticOptionSource

DAYS = (date(2026, 1, 29), date(2026, 1, 30))


def _seed(lake) -> None:
    src = SyntheticOptionSource(
        {"UP.US": dict.fromkeys(DAYS, 150.0), "DN.US": {DAYS[0]: 40.0}},
        SyntheticChainSpec(horizon_days=40),
        fixed_strikes={"UP.US": [140.0, 150.0, 160.0], "DN.US": [40.0]},
    )
    ingest_option_quotes(src, lake, ["UP.US", "DN.US"], since=DAYS[0], until=DAYS[1])


def test_underlyings_report_rows_and_bytes(lake):
    _seed(lake)
    by = {s.underlying: s for s in OptionStore(lake).underlyings()}
    total = lake.count_rows("option_quotes")
    assert by["UP.US"].rows + by["DN.US"].rows == total
    assert by["UP.US"].rows > by["DN.US"].rows > 0
    assert by["UP.US"].bytes > by["DN.US"].bytes > 0
    # an estimate of the uncompressed row width: ids plus the numbers
    assert by["UP.US"].bytes >= by["UP.US"].rows * 100


def test_db_info_prints_option_quotes_per_underlying(lake, tmp_path, monkeypatch):
    _seed(lake)
    path = tmp_path / "lake.duckdb"
    lake.close()
    from stonks import cli

    # The shell configures logging with cached loggers, which would hide
    # later tests' log captures in this worker.
    monkeypatch.setattr(cli, "configure_logging", lambda **_: None)
    settings = cli._settings()
    settings.lake.path = path
    settings.state.path = tmp_path / "state.sqlite"
    monkeypatch.setattr(cli, "_settings", lambda: settings)
    out = CliRunner().invoke(cli.app, ["db", "info"], terminal_width=200)
    assert out.exit_code == 0, out.output
    assert "option quotes" in out.output
    assert "UP.US" in out.output and "DN.US" in out.output
