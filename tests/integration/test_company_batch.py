"""A run whose answers are all in hand stores the companies in one write, and
a bad row still costs only its own ticker (IngestPipeline.run_company_data)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.ingest.backfill.replay import ReplaySource
from stonks.ingest.metadata_bundle import CompanyData, MetadataBundle
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.schemas import (
    BalanceSheetRow,
    CashFlowStatementRow,
    FinancialStatementsBundle,
    IncomeStatementRow,
    TickerProfile,
)
from stonks.ingest.sources.base import DataSourceError
from stonks.store.lake import DuckDBLake

NAMES = ["A.US", "B.US", "C.US"]


def _company(ticker: str) -> CompanyData:
    key = {"ticker": ticker, "period_end": date(2025, 12, 31), "frequency": "yearly"}
    return CompanyData(
        metadata=MetadataBundle(profile=TickerProfile(id=ticker, asset_class="equity")),
        statements=FinancialStatementsBundle(
            income=(IncomeStatementRow(**key, revenue=1.0),),
            balance=(BalanceSheetRow(**key, total_assets=2.0),),
            cashflow=(CashFlowStatementRow(**key, net_income=3.0),),
        ),
    )


def _run(lake, results):
    source = ReplaySource("fake", results)
    return IngestPipeline(source, lake).run_company_data(list(results), ("profile", "statements"))


@pytest.fixture
def writes(monkeypatch) -> list[list[str]]:
    """The tickers of each income statement write."""
    seen: list[list[str]] = []
    real = DuckDBLake.upsert_income_statement

    def spy(self, df, **kwargs):
        seen.append([] if df.empty else sorted(df["ticker"]))
        return real(self, df, **kwargs)

    monkeypatch.setattr(DuckDBLake, "upsert_income_statement", spy)
    return seen


def _stored(lake, table: str) -> list[str]:
    col = "id" if table == "instruments" else "ticker"
    return [r[0] for r in lake.con.execute(f"SELECT {col} FROM {table} ORDER BY 1").fetchall()]


def test_the_companies_of_one_run_are_one_write(lake, writes):
    result = _run(lake, {t: _company(t) for t in NAMES})
    assert (result.status, result.tickers_ok) == ("ok", 3)
    assert writes == [NAMES]
    for table in ("income_statement", "balance_sheet", "cash_flow_statement", "instruments"):
        assert _stored(lake, table) == NAMES


def test_a_company_that_cannot_be_stored_costs_only_itself(lake, monkeypatch):
    real = DuckDBLake.upsert_cash_flow_statement

    def refuse_b(self, df, **kwargs):
        if not df.empty and "B.US" in set(df["ticker"]):
            raise DataSourceError("a row the table refuses")
        return real(self, df, **kwargs)

    monkeypatch.setattr(DuckDBLake, "upsert_cash_flow_statement", refuse_b)
    result = _run(lake, {t: _company(t) for t in NAMES})
    assert result.failed == ("B.US",) and result.tickers_ok == 2
    # nothing of B.US stayed, not even the tables written before the refusal
    for table in ("income_statement", "balance_sheet", "cash_flow_statement", "instruments"):
        assert _stored(lake, table) == ["A.US", "C.US"]


def test_a_company_the_vendor_did_not_answer_for_is_reported_and_the_rest_are_one_write(
    lake, writes
):
    results = {**{t: _company(t) for t in NAMES}, "D.US": DataSourceError("HTTP 500")}
    result = _run(lake, results)
    assert result.failed == ("D.US",) and result.tickers_ok == 3
    assert writes == [NAMES]
