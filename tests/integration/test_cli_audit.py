"""CLI tests for `stonks audit statements` and the audit after
`stonks ingest fundamentals` (BL-36)."""

from __future__ import annotations

from datetime import date

import pytest
from typer.testing import CliRunner

from stonks.cli import app
from stonks.ingest.schemas import BalanceSheetRow, FinancialStatementsBundle
from stonks.ingest.sources.base import DataSource
from stonks.store.lake import DuckDBLake

CONFIG = """
[lake]
path = "data/lake.duckdb"

[state]
path = "data/state.sqlite"
""".strip()


def _balance(ticker: str, liabilities: float) -> BalanceSheetRow:
    return BalanceSheetRow(
        ticker=ticker,
        period_end=date(2024, 12, 31),
        frequency="A",
        filing_date=date(2025, 2, 1),
        total_assets=1000.0,
        total_liabilities=liabilities,
        total_stockholder_equity=400.0,
    )


class _StatementsSource(DataSource):
    source_id = "eodhd"

    def list_tickers(self, exchange):
        return []

    def fetch_prices(self, ticker, since=None, until=None):
        return []

    def fetch_fundamentals(self, ticker):
        # BAD.US breaks assets = liabilities + equity; GOOD.US balances.
        liabilities = 100.0 if ticker == "BAD.US" else 600.0
        return FinancialStatementsBundle(balance=(_balance(ticker, liabilities),))

    def fetch_metadata(self, ticker):
        raise NotImplementedError


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def cli_env(tmp_path, monkeypatch, runner):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("STONKS_DATA_DIR", raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "default.toml").write_text(CONFIG)
    from stonks import cli as cli_module

    source = _StatementsSource()
    monkeypatch.setattr(cli_module, "_build_source", lambda settings, source_id="eodhd": source)
    assert runner.invoke(app, ["db", "init"]).exit_code == 0
    return tmp_path


def _flags(env) -> list[tuple[str, str]]:
    lake = DuckDBLake(env / "data" / "lake.duckdb")
    try:
        df = lake.get_statement_flags()
    finally:
        lake.close()
    return sorted(zip(df["ticker"], df["check_id"], strict=True))


def test_ingest_fundamentals_audits_the_ingested_tickers(runner, cli_env):
    result = runner.invoke(app, ["ingest", "fundamentals", "--tickers", "BAD.US,GOOD.US"])
    assert result.exit_code == 0, result.output
    assert "balance_identity" in result.output
    assert _flags(cli_env) == [("BAD.US", "balance_identity")]


def test_audit_statements_reports_and_writes_flags(runner, cli_env):
    runner.invoke(app, ["ingest", "fundamentals", "--tickers", "BAD.US,GOOD.US"])
    lake = DuckDBLake(cli_env / "data" / "lake.duckdb")
    lake.con.execute("DELETE FROM statement_flags")
    lake.close()

    result = runner.invoke(app, ["audit", "statements", "--tickers", "BAD.US"])
    assert result.exit_code == 0, result.output
    assert "balance_identity" in result.output
    assert _flags(cli_env) == [("BAD.US", "balance_identity")]

    everyone = runner.invoke(app, ["audit", "statements"])
    assert everyone.exit_code == 0, everyone.output
    assert _flags(cli_env) == [("BAD.US", "balance_identity")]


def test_audit_tolerances_come_from_config(runner, cli_env):
    runner.invoke(app, ["ingest", "fundamentals", "--tickers", "BAD.US"])
    (cli_env / "config" / "default.toml").write_text(CONFIG + "\n\n[audit]\nbalance = 0.9\n")
    result = runner.invoke(app, ["audit", "statements"])
    assert result.exit_code == 0, result.output
    assert _flags(cli_env) == []
    assert "no flags" in result.output


@pytest.mark.parametrize(
    ("flags", "reason"),
    [(["--reason", "a gap in May"], "a gap in May"), ([], "none given (typed at the shell)")],
)
def test_an_ingest_typed_at_the_shell_leaves_an_audit_row(runner, cli_env, flags, reason):
    """REQ-QUAL-LIFT-2: the actor, the command and the reason."""
    import json

    from stonks.cli_common import shell_actor_name
    from stonks.store.state import SqliteState

    result = runner.invoke(app, ["ingest", *flags, "fundamentals", "--tickers", "GOOD.US"])
    assert result.exit_code == 0, result.output
    with SqliteState("data/state.sqlite") as state:
        [row] = state.sql("SELECT * FROM audit_log WHERE action = 'ingest.start'")
    details = json.loads(row["details_json"])
    assert row["actor"] == shell_actor_name()
    assert details["reason"] == reason and "GOOD.US" in details["tickers"]


def test_audit_filed_facts_compares_with_the_sec_data_set(tmp_path, monkeypatch):
    """`stonks audit filed-facts` (REQ-LEAD-HIST-10): the stored figures
    against the SEC's data set, read only, misses written to a CSV."""
    import zipfile

    from stonks.ingest.pipeline import IngestPipeline
    from stonks.ingest.sources.edgar import EdgarDataSource
    from tests.unit.test_filed_facts_check import NUM, SUB
    from tests.unit.test_sec_company_facts import AGENT, _Session

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("STONKS_DATA_DIR", raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "default.toml").write_text(CONFIG)
    (tmp_path / "data").mkdir()
    lake = DuckDBLake(tmp_path / "data" / "lake.duckdb")
    lake.migrate()
    source = EdgarDataSource(user_agent=AGENT, session=_Session(), sleep=lambda s: None)
    IngestPipeline(source, lake).run_filed_facts(["AAPL.US"])
    lake.close()
    data_set = tmp_path / "2026q3.zip"
    with zipfile.ZipFile(data_set, "w") as archive:
        archive.writestr("sub.txt", SUB)
        archive.writestr("num.txt", NUM)
    misses = tmp_path / "misses.csv"

    out = CliRunner().invoke(
        app,
        ["audit", "filed-facts", "--data-set", str(data_set), "--misses-csv", str(misses)],
    )
    # the fixture's EPS (1.57) differs from the data set (1.50): under 99%
    assert out.exit_code == 1, out.output
    assert "2 of 3" in out.output
    assert "EarningsPerShareDiluted" in misses.read_text()

    passing = CliRunner().invoke(
        app,
        ["audit", "filed-facts", "--data-set", str(data_set), "--min-match-rate", "0.6"],
    )
    assert passing.exit_code == 0, passing.output

    # the fixed sample (one active company here) reads its five line items only,
    # so the EPS miss is left out
    sampled = CliRunner().invoke(
        app, ["audit", "filed-facts", "--data-set", str(data_set), "--sample"]
    )
    assert "sample: 1 active and 0 delisted (50 delisted short)" in sampled.output
    assert "EarningsPerShareDiluted" not in sampled.output


def test_audit_sample_check_compares_a_sample_with_a_second_source(tmp_path, monkeypatch):
    """`stonks audit sample-check` (REQ-LEAD-HIST-13): statement values
    against the SEC's figures and prices against a second source, read
    only, exit 1 when a half is under its rate."""
    import json
    from types import SimpleNamespace

    import pandas as pd

    from stonks.ingest.pipeline import IngestPipeline
    from stonks.ingest.sources.edgar import EdgarDataSource
    from tests.unit.test_sec_company_facts import AGENT, _Session

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("STONKS_DATA_DIR", raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "default.toml").write_text(CONFIG)
    (tmp_path / "data").mkdir()
    lake = DuckDBLake(tmp_path / "data" / "lake.duckdb")
    lake.migrate()
    source = EdgarDataSource(user_agent=AGENT, session=_Session(), sleep=lambda s: None)
    IngestPipeline(source, lake).run_filed_facts(["AAPL.US"])
    lake.upsert_income_statement(
        pd.DataFrame(
            [{"ticker": "AAPL.US", "period_end": date(2025, 9, 27), "frequency": "A",
              "revenue": 416161000000.0 * 1.03}]
        )
    )  # fmt: skip
    lake.close()
    monkeypatch.setattr(
        "stonks.ingest.sources.registry.build_source",
        lambda name, settings: SimpleNamespace(source_id="stub", fetch_prices=lambda *a, **k: []),
    )
    out_json = tmp_path / "check.json"
    out = CliRunner().invoke(app, ["audit", "sample-check", "--seed", "3", "--json", str(out_json)])
    assert out.exit_code == 1, out.output
    assert "statements vs SEC: 0 of 1" in out.output
    assert "under the rate" in out.output  # the word, not only the color
    result = json.loads(out_json.read_text())
    assert result["statements"]["misses"][0]["line_item"] == "revenue"
    assert result["prices"]["sampled"] == 0  # no bars stored


def test_audit_filing_review_draws_a_sheet_and_scores_it(tmp_path, monkeypatch):
    """`stonks audit filing-review` (REQ-LEAD-HIST-16): a sheet of filings
    drawn at random, one of them later corrected, the person's readings
    tallied, and the share of as-filed values the vendor reports otherwise."""
    import json

    import pandas as pd

    from stonks.ingest.pipeline import IngestPipeline
    from stonks.ingest.sources.edgar import EdgarDataSource
    from tests.unit.test_sec_company_facts import AGENT, _Session

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("STONKS_DATA_DIR", raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "default.toml").write_text(CONFIG)
    (tmp_path / "data").mkdir()
    lake = DuckDBLake(tmp_path / "data" / "lake.duckdb")
    lake.migrate()
    source = EdgarDataSource(user_agent=AGENT, session=_Session(), sleep=lambda s: None)
    IngestPipeline(source, lake).run_filed_facts(["AAPL.US"])
    versions = lake.get_filed_facts(["AAPL.US"])
    fixed = versions[versions["version"] == 2].iloc[0]
    # the vendor reports the corrected figure for that period, not the first
    lake.upsert_income_statement(
        pd.DataFrame(
            [{"ticker": "AAPL.US", "period_end": fixed["period_end"], "frequency": "Q",
              fixed["line_item"]: float(fixed["value"])}]
        )
    )  # fmt: skip
    lake.close()

    sheet_path = tmp_path / "sheet.csv"
    drawn = CliRunner().invoke(
        app,
        ["audit", "filing-review", "draw", "--out", str(sheet_path), "--filings", "3",
         "--corrected", "1", "--figures", "2", "--seed", "4"],
    )  # fmt: skip
    assert drawn.exit_code == 0, drawn.output
    sheet = pd.read_csv(sheet_path)
    assert sheet["accession_number"].nunique() == 3 and sheet["corrected"].sum() >= 1
    assert sheet["document_value"].isna().all()

    sheet["document_value"] = sheet["value"]
    sheet.to_csv(sheet_path, index=False)
    out_json = tmp_path / "review.json"
    scored = CliRunner().invoke(
        app,
        ["audit", "filing-review", "score", str(sheet_path), "--required", str(len(sheet)),
         "--allowed-misses", "0", "--json", str(out_json)],
    )  # fmt: skip
    assert scored.exit_code == 0, scored.output
    result = json.loads(out_json.read_text())
    assert result["review"]["passed"] is True
    assert result["vendor"]["compared"] == 1 and result["vendor"]["differ"] == 1

    sheet.loc[0, "document_value"] = sheet.loc[0, "value"] * 2
    sheet.to_csv(sheet_path, index=False)
    failed = CliRunner().invoke(
        app,
        ["audit", "filing-review", "score", str(sheet_path), "--required", str(len(sheet)),
         "--allowed-misses", "0"],
    )  # fmt: skip
    assert failed.exit_code == 1, failed.output
