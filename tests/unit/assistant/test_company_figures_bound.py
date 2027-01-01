"""An answer that quotes a company's stored figures is tied to them, and a
figure of another period or another measure is not (REQ-UNIV-MKT-14,
CHAT-GRND-1)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.app.company import (
    AnalystRatings,
    CompanyAnalysts,
    CompanyHolder,
    CompanyHolders,
    CompanyInsiders,
    CompanyStatements,
    FigureSource,
    InsiderSummary,
    StatementPeriod,
)
from stonks.assistant.chat_grounding import build_grounding
from tests.unit.assistant.figure_answers import tool

NOW = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
DAY = date(2026, 12, 15)


def _period(year: int, revenue: float, income: float) -> StatementPeriod:
    return StatementPeriod(
        period_end=date(year, 9, 30),
        frequency="A",
        filing_date=date(year, 11, 1),
        currency="USD",
        values={"revenue": revenue, "net_income": income},
        sources=[FigureSource(source="sec", lines=["revenue", "net_income"])],
    )


STATEMENTS = tool(
    "get_company_statements",
    CompanyStatements(
        ticker="ACME.US",
        as_of=DAY,
        statement="income_statement",
        frequency="A",
        periods=[_period(2026, 414.5e9, 99.3e9), _period(2025, 391.0e9, 93.7e9)],
    ).model_dump(mode="json"),
    ticker="ACME.US",
)
HOLDERS = tool(
    "get_company_holders",
    CompanyHolders(
        ticker="ACME.US",
        as_of=DAY,
        total=1,
        holders=[
            CompanyHolder(
                name="Big Fund", kind="fund", report_date=date(2026, 9, 30), shares_pct=7.52
            )
        ],
    ).model_dump(mode="json"),
    ticker="ACME.US",
)
ANALYSTS = tool(
    "get_company_analysts",
    CompanyAnalysts(
        ticker="ACME.US",
        as_of=DAY,
        currency="USD",
        ratings=[AnalystRatings(seen_on=date(2026, 12, 11), target_price=281.4, buy=31)],
    ).model_dump(mode="json"),
    ticker="ACME.US",
)
INSIDERS = tool(
    "get_company_insiders",
    CompanyInsiders(
        ticker="ACME.US",
        as_of=DAY,
        recent=InsiderSummary(sales=4, sold_value=18_420_000.0, currency="USD"),
        total=4,
    ).model_dump(mode="json"),
    ticker="ACME.US",
)


def _status(answer: str, *tools) -> dict[str, str]:
    found = build_grounding(answer, list(tools), message_id=7, now=NOW)["figures"]
    return {f["text"]: f["status"] for f in found}


@pytest.mark.parametrize(
    ("answer", "source"),
    [
        ("ACME.US revenue was $414.5 billion in the year to 2026-09-30.", STATEMENTS),
        ("Net income of ACME.US was $93.7 billion in the year to 2025-09-30.", STATEMENTS),
        ("Big Fund holds 7.52% of ACME.US.", HOLDERS),
        ("The average price target for ACME.US is $281.40.", ANALYSTS),
        ("Insiders of ACME.US sold $18,420,000 of shares in the last 90 days.", INSIDERS),
    ],
)
def test_a_true_company_figure_is_tied_to_its_source(answer, source):
    statuses = _status(answer, source)
    assert statuses
    assert set(statuses.values()) == {"verified"}, statuses


@pytest.mark.parametrize(
    "answer",
    [
        "ACME.US revenue was $99.3 billion in fiscal 2026.",
        "ACME.US revenue was $391.0 billion in fiscal 2026.",
    ],
)
def test_the_figure_of_another_line_or_year_is_not(answer):
    assert "verified" not in _status(answer, STATEMENTS).values()
