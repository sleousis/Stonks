"""The shell and the app load data by the same rules (REQ-API-CLI-10):
every command builds an ``IngestRequest``, and ``IngestRuns`` runs it."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from stonks import cli
from stonks.ingest.schemas import FinancialStatementsBundle, RawPriceBar
from stonks.ingest.sources.base import DataSource
from stonks.store.lake import DuckDBLake

CONFIG = """
[lake]
path = "lake.duckdb"

[state]
path = "state.sqlite"
""".strip()


class Source(DataSource):
    source_id = "eodhd"

    def __init__(self) -> None:
        self.asked: list[str] = []

    def list_tickers(self, exchange):
        return []

    def fetch_prices(self, ticker, since=None, until=None):
        self.asked.append(ticker)
        return [
            RawPriceBar(
                ticker=ticker, date=date(2026, 4, 1), open=1.0, high=1.0, low=1.0,
                close=1.0, adj_close=1.0, volume=10,
            )
        ]  # fmt: skip

    def fetch_intraday_bars(self, ticker, interval, since=None, until=None):
        self.asked.append(ticker)
        return []

    def fetch_fundamentals(self, ticker):
        self.asked.append(ticker)
        return FinancialStatementsBundle()


@pytest.fixture
def source(tmp_path, monkeypatch) -> Source:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("STONKS_DATA_DIR", raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "default.toml").write_text(CONFIG)
    fake = Source()
    monkeypatch.setattr(cli, "_build_source", lambda settings, source_id="eodhd": fake)
    return fake


def _run(line: str):
    return CliRunner().invoke(cli.app, line.split(), env={"COLUMNS": "250"})


def _run_rows() -> list[tuple[str, str]]:
    with DuckDBLake(Path("lake.duckdb")) as lake:
        rows = lake.con.execute("SELECT source, kind FROM ingest_runs ORDER BY id").fetchall()
    return [(str(a), str(b)) for a, b in rows]


TOMORROW_NEXT_YEAR = (datetime.now(UTC).date() + timedelta(days=366)).isoformat()


@pytest.mark.parametrize(
    ("line", "why"),
    [
        (
            "ingest prices --tickers AAPL.US --since 2026-03-01 --until 2026-02-01",
            "since must be on or before until",
        ),
        (f"ingest prices --tickers AAPL.US --since {TOMORROW_NEXT_YEAR}", "is in the future"),
        (f"ingest all-intervals --tickers AAPL.US --until {TOMORROW_NEXT_YEAR}", "in the future"),
        ("ingest fundamentals --tickers AAPL.US,BTC-USD.CC", "BTC-USD.CC"),
        ("ingest prices --exchange NOPE", "lists no tickers"),
        ("options ingest --underlyings AAPL.US --strike-band 0", "strike_band"),
    ],
)
def test_the_shell_refuses_what_the_app_refuses(source, line, why):
    """Before any request to the data provider."""
    result = _run(line)
    assert result.exit_code == 2, result.output
    assert why in result.output
    assert source.asked == []


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        ("ingest aggregate --tickers AAPL.US --from 1d --to 1w", "aggregate"),
        ("ingest all-intervals --tickers AAPL.US --since 2026-03-01", "all_intervals"),
        ("audit statements --tickers AAPL.US", "statement_audit"),
    ],
)
def test_work_on_stored_data_is_in_the_run_history(source, line, kind):
    result = _run(line)
    assert result.exit_code == 0, result.output
    assert _run_rows()[-1] == ("lake", kind)


def test_what_a_run_did_is_printed(source):
    assert _run("ingest prices --tickers AAPL.US").exit_code == 0
    derived = _run("ingest aggregate --tickers AAPL.US --from 1d --to 1w")
    assert "AAPL.US 1d → 1w  +1 rows" in derived.output
    every = _run("ingest all-intervals --tickers AAPL.US --since 2026-03-01")
    assert "fetching 5m" in every.output and "aggregating 1d → 1w" in every.output


def test_no_command_picks_the_run_method_itself():
    """A new kind or rule is written once, in the request and its run."""
    src = Path(cli.__file__).parent
    for path in [*src.glob("cli*.py")]:
        text = path.read_text(encoding="utf-8")
        assert "build_ingest_pipeline" not in text and "ingest_option_quotes(" not in text, (
            path.name
        )
