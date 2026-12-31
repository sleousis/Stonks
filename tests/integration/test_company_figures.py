"""A company's stored accounts, insider trades, analyst views and holders,
read as known on a day (REQ-UNIV-MKT-14, P12)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from stonks.accounts import Role
from stonks.app.company import CompanyService
from stonks.app.errors import NotFoundError, ValidationError
from stonks.auth.principal import ApiScope, Principal
from stonks.store.lake import DuckDBLake

TODAY = date(2026, 6, 1)
UTC_TODAY = datetime(2026, 6, 1, 12, tzinfo=UTC)
ACME = "ACME.LSE"  # not a US listing: no SEC figures in the way


class _Context:
    def __init__(self, lake: DuckDBLake) -> None:
        self._lake = lake

    def lake(self):
        from contextlib import nullcontext

        return nullcontext(self._lake)


@pytest.fixture
def lake():
    with DuckDBLake(":memory:") as opened:
        opened.migrate()
        opened.con.execute(
            "INSERT INTO instruments (id, name, asset_class, security_type, currency) VALUES"
            " ('ACME.LSE', 'Acme', 'equity', 'common_stock', 'GBP'),"
            " ('USCO.US', 'Us Co', 'equity', 'common_stock', 'USD'),"
            " ('BARE.US', 'Bare', 'equity', 'common_stock', 'USD'),"
            " ('BTC-USD.CC', 'Bitcoin', 'crypto', NULL, 'USD')"
        )
        yield opened


@pytest.fixture
def company(lake):
    return CompanyService(_Context(lake), clock=lambda: UTC_TODAY)  # type: ignore[arg-type]


ANN = Principal("ann", "human", Role.VIEWER, frozenset({ApiScope.READ}), False, "session")


def _income(lake, revenue, *, known_at, filed=date(2025, 2, 10), **more):
    row = {
        "ticker": ACME,
        "period_end": date(2024, 12, 31),
        "frequency": "A",
        "filing_date": filed,
        "currency": "GBP",
        "revenue": revenue,
        **more,
    }
    lake.upsert_income_statement(pd.DataFrame([row]), known_at=known_at)


def test_a_past_day_reads_the_accounts_known_then(lake, company):
    _income(lake, 100.0, known_at=datetime(2025, 2, 11), net_income=9.0)
    _income(lake, 80.0, known_at=datetime(2025, 9, 1))  # restated, same filing date

    now = company.statements(ANN, ACME)
    assert now.as_of == TODAY and now.missing is None
    assert now.periods[0].values["revenue"] == 80.0
    assert now.periods[0].currency == "GBP"

    then = company.statements(ANN, ACME, as_of=date(2025, 6, 30))
    assert then.periods[0].values == {"revenue": 100.0, "net_income": 9.0}
    source = then.periods[0].sources[0]
    assert (source.source, source.filing_date) == ("vendor", date(2025, 2, 10))
    assert source.evidence == "seen_live"
    assert set(source.lines) == {"revenue", "net_income"}

    # filed on the 10th: known from the day after
    before = company.statements(ANN, ACME, as_of=date(2025, 2, 10))
    assert before.periods == [] and before.missing == "not_known_then"
    assert "2025-02-10" in (before.note or "")
    assert company.statements(ANN, ACME, as_of=date(2025, 2, 11)).periods


def test_accounts_without_a_filing_date_show_today_and_wait_in_the_past(lake, company):
    _income(lake, 5.0, known_at=datetime(2026, 5, 1), filed=None)
    today = company.statements(ANN, ACME)
    assert today.periods[0].filing_date is None
    assert today.periods[0].sources[0].evidence == "date_assumed"
    # 90 days after the period end is when it counts as public
    assert company.statements(ANN, ACME, as_of=date(2025, 3, 1)).periods == []
    assert company.statements(ANN, ACME, as_of=date(2025, 4, 30)).periods


def test_every_line_is_there_when_asked_and_frequency_narrows(lake, company):
    _income(lake, 5.0, known_at=datetime(2025, 2, 11), tax_provision=1.0)
    assert "tax_provision" not in company.statements(ANN, ACME).periods[0].values
    full = company.statements(ANN, ACME, lines="all")
    assert full.periods[0].values["tax_provision"] == 1.0
    assert company.statements(ANN, ACME, frequency="Q").missing == "not_stored"


def test_accounts_the_audit_doubts_say_so(lake, company):
    _income(lake, 5.0, known_at=datetime(2025, 2, 11))
    lake.con.execute(
        "INSERT INTO statement_flags (ticker, period_end, frequency, check_id, severity,"
        " flagged_at) VALUES (?, DATE '2024-12-31', 'A', 'balance', 'error', now())",
        [ACME],
    )
    assert company.statements(ANN, ACME).periods[0].failed_checks == ["balance"]


def test_a_company_with_nothing_stored_says_so(company):
    for read in (company.statements, company.insiders, company.analysts, company.holders):
        got = read(ANN, "BARE.US")
        assert got.missing == "not_stored", read
        assert got.note
        assert read(ANN, "BTC-USD.CC").missing == "not_a_company"


def test_unknown_names_and_days_to_come_are_refused(company):
    with pytest.raises(NotFoundError):
        company.statements(ANN, "NOPE.US")
    with pytest.raises(ValidationError):
        company.holders(ANN, ACME, as_of=date(2026, 6, 2))


def test_a_half_typed_year_is_refused_not_a_crash(lake, company):
    lake.upsert_analyst_forecasts(
        pd.DataFrame(
            [
                {
                    "ticker": ACME,
                    "period_end": date(2026, 12, 31),
                    "period_relative": "current_year",
                    "eps_estimate_avg": 1.0,
                }
            ]
        ),
        known_at=datetime(2026, 1, 5),
    )
    for read in (company.statements, company.insiders, company.analysts, company.holders):
        with pytest.raises(ValidationError):
            read(ANN, ACME, as_of=date(1, 1, 2))


def _trade(day, filed, code="P", *, known_at=None, owner="A. Boss", link="https://sec.gov/x"):
    return {
        "ticker": "USCO.US",
        "transaction_date": day,
        "filing_date": filed,
        "owner_name": owner,
        "owner_cik": None,
        "owner_relation": "officer",
        "owner_title": "CEO",
        "transaction_code": code,
        "acquired_disposed": "D" if code == "S" else "A",
        "shares": 10.0,
        "price": 5.0,
        "value": 50.0,
        "post_transaction_amount": 90.0,
        "sec_link": link,
        "known_at": known_at,
    }


def test_insider_trades_count_from_their_report(lake, company):
    lake.upsert_insider_transactions(
        pd.DataFrame(
            [
                _trade(date(2026, 5, 1), date(2026, 5, 4), known_at=datetime(2026, 5, 4, 20)),
                _trade(date(2026, 5, 6), date(2026, 5, 8), "S", owner="B. Chair"),
                _trade(date(2025, 1, 2), None, "M", owner="C. Old", link="javascript:alert(1)"),
            ]
        )
    )
    now = company.insiders(ANN, "USCO.US")
    assert [t.kind for t in now.trades] == ["sale", "purchase", "option_exercise"]
    assert now.total == 3
    assert now.trades[0].filing_date == date(2026, 5, 8)
    assert now.trades[2].url is None
    assert now.trades[2].filing_date is None
    assert now.recent.days == 90
    assert (now.recent.purchases, now.recent.purchased_value) == (1, 50.0)
    assert (now.recent.sales, now.recent.sold_value) == (1, 50.0)

    then = company.insiders(ANN, "USCO.US", as_of=date(2026, 5, 7))
    assert [t.owner_name for t in then.trades] == ["A. Boss"]
    assert then.recent.sales == 0
    assert company.insiders(ANN, "USCO.US", as_of=date(2026, 5, 3)).missing == "not_known_then"
    assert len(company.insiders(ANN, "USCO.US", limit=1).trades) == 1


def test_analyst_views_are_the_ones_seen_by_the_day(lake, company):
    ratings = {"ticker": "USCO.US", "strong_buy": 1, "buy": 2, "hold": 3, "sell": 0}
    lake.upsert_analyst_ratings(
        pd.DataFrame(
            [
                {**ratings, "snapshot_date": date(2026, 1, 5), "target_price": 10.0},
                {**ratings, "snapshot_date": date(2026, 4, 5), "target_price": 12.0},
            ]
        ).assign(strong_sell=0)
    )
    estimate = {
        "ticker": "USCO.US",
        "period_end": date(2026, 12, 31),
        "period_relative": "current_year",
    }
    lake.upsert_analyst_forecasts(
        pd.DataFrame([{**estimate, "eps_estimate_avg": 1.0}]), known_at=datetime(2026, 1, 5, 9)
    )
    lake.upsert_analyst_forecasts(
        pd.DataFrame([{**estimate, "eps_estimate_avg": 2.0}]), known_at=datetime(2026, 4, 5, 9)
    )
    now = company.analysts(ANN, "USCO.US")
    assert now.currency == "USD"
    assert [r.target_price for r in now.ratings] == [12.0, 10.0]
    assert now.estimates[0].eps_avg == 2.0
    assert now.estimates[0].seen_at == datetime(2026, 4, 5, 9, tzinfo=UTC)
    then = company.analysts(ANN, "USCO.US", as_of=date(2026, 2, 1))
    assert [r.target_price for r in then.ratings] == [10.0]
    assert then.estimates[0].eps_avg == 1.0
    assert company.analysts(ANN, "USCO.US", as_of=date(2026, 1, 4)).missing == "not_known_then"


def test_an_estimate_stored_before_versions_shows_today_only(lake, company):
    lake.con.execute(
        "INSERT INTO analyst_forecasts (ticker, period_end, period_relative, eps_estimate_avg)"
        " VALUES ('USCO.US', DATE '2026-12-31', 'current_year', 3.0)"
    )
    now = company.analysts(ANN, "USCO.US")
    assert now.estimates[0].eps_avg == 3.0
    assert now.estimates[0].seen_at is None
    assert company.analysts(ANN, "USCO.US", as_of=date(2026, 5, 1)).estimates == []


def test_an_empty_rating_row_is_no_rating(lake, company):
    lake.con.execute(
        "INSERT INTO analyst_ratings (ticker, snapshot_date) VALUES ('USCO.US', DATE '2026-01-01')"
    )
    assert company.analysts(ANN, "USCO.US").missing == "not_stored"


def _holder(name, day, pct, kind="institution"):
    return {
        "ticker": "USCO.US",
        "holder_kind": kind,
        "name": name,
        "snapshot_date": day,
        "total_shares_pct": pct,
        "total_assets_pct": None,
        "current_shares": 100,
        "change_shares": -5,
        "change_pct": -4.8,
    }


def test_holders_count_from_when_their_reports_are_public(lake, company):
    lake.upsert_institutional_holders(
        pd.DataFrame(
            [
                _holder("Big", date(2025, 12, 31), 5.0),
                _holder("Big", date(2026, 3, 31), 7.0),
                _holder("Small", date(2026, 3, 31), 1.0),
                _holder("Index", date(2026, 3, 31), 3.0, "fund"),
                _holder("Left long ago", date(2024, 3, 31), 9.0),
            ]
        )
    )
    now = company.holders(ANN, "USCO.US")
    assert [(h.name, h.shares_pct) for h in now.holders] == [
        ("Big", 7.0),
        ("Index", 3.0),
        ("Small", 1.0),
    ]
    assert now.holders[0].report_date == date(2026, 3, 31)
    assert [h.name for h in company.holders(ANN, "USCO.US", kind="fund").holders] == ["Index"]
    # the March reports were not public in April
    april = company.holders(ANN, "USCO.US", as_of=date(2026, 4, 20))
    assert [(h.name, h.shares_pct) for h in april.holders] == [("Big", 5.0)]
    may = company.holders(ANN, "USCO.US", as_of=date(2026, 5, 20))
    assert [h.name for h in may.holders] == ["Big", "Small"]  # funds take 60 days
