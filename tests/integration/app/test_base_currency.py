"""Values and P&L in the portfolio's base currency (roadmap 20.5): the
book, the daily P&L and insights convert foreign holdings at stored FX
rates, keep cash as is, and never guess a missing rate."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState


def _set_currency(settings, ticker: str, currency: str) -> None:
    lake = DuckDBLake(settings.lake.path)
    lake.con.execute("UPDATE instruments SET currency = ? WHERE id = ?", [currency, ticker])
    lake.close()


def _add_rate(settings, base: str, quote: str, day: date, rate: float) -> None:
    lake = DuckDBLake(settings.lake.path)
    lake.upsert_fx_rates(
        pd.DataFrame(
            [
                {
                    "base_currency": base,
                    "quote_currency": quote,
                    "observation_date": day,
                    "rate": rate,
                    "source": "fake",
                }
            ]
        )
    )
    lake.close()


@pytest.fixture
def foreign(settings, seeded):
    """pf_default holds UP.US; make it a EUR listing in a USD book."""
    _set_currency(settings, "UP.US", "EUR")
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET base_currency = 'USD' WHERE id = 'pf_default'")
    return seeded


def test_single_currency_book_base_totals_equal_totals(services):
    view = services.portfolio.current("pf_default")
    assert view.base_currency == "USD"
    assert view.fx_missing == []
    assert view.total_value_base == pytest.approx(view.total_value)
    pnl = services.operations.pnl(portfolio_id="pf_default")
    assert pnl.base_currency == "USD"
    assert [r.total_value for r in pnl.base_rows or []] == [r.total_value for r in pnl.rows]


def test_missing_rate_is_reported_not_guessed(settings, foreign, services):
    view = services.portfolio.current("pf_default")
    assert view.fx_missing == ["EUR"]
    assert view.total_value_base is None and view.positions_value_base is None
    assert view.positions[0].market_value_base is None
    assert view.total_value == pytest.approx(view.cash + view.positions_value)  # unchanged
    pnl = services.operations.pnl(portfolio_id="pf_default")
    assert pnl.base_rows is None and pnl.fx_missing == ["EUR"]
    insights = services.insights.insights("pf_default")
    assert insights.total_value_base is None and insights.fx_missing == ["EUR"]
    assert "EUR holdings are left out of the USD total until an exchange rate is loaded." in (
        insights.notes
    )


def test_foreign_holding_converts_at_the_rate(settings, foreign, services):
    _add_rate(settings, "EUR", "USD", date(2026, 1, 1), 2.0)
    view = services.portfolio.current("pf_default")
    pos = view.positions[0]
    assert pos.market_value_base == pytest.approx(pos.market_value * 2.0)
    assert view.total_value_base == pytest.approx(view.cash + pos.market_value * 2.0)
    pnl = services.operations.pnl(portfolio_id="pf_default")
    assert pnl.fx_missing == []
    row, base = pnl.rows[-1], (pnl.base_rows or [])[-1]
    # cash stays as is, the holding doubles
    snapshot = services.portfolio.snapshots(limit=1, offset=0, portfolio_id="pf_default").items[0]
    held_value = row.total_value - snapshot.cash
    assert base.total_value == pytest.approx(snapshot.cash + 2.0 * held_value)
    insights = services.insights.insights("pf_default")
    assert insights.total_value_base == pytest.approx(insights.cash + 2.0 * pos.market_value)


def test_a_pence_quoted_holding_is_shown_in_pounds(settings, seeded, services):
    """The ledger's average cost is in pounds, so the mark must be too."""
    before = services.portfolio.current("pf_default").positions[0]
    _set_currency(settings, "UP.US", "GBX")
    _add_rate(settings, "GBP", "USD", date(2026, 1, 1), 1.25)
    pos = services.portfolio.current("pf_default").positions[0]
    assert pos.currency == "GBP"
    assert pos.price == pytest.approx(before.price / 100.0)
    assert pos.market_value_base == pytest.approx(pos.market_value * 1.25)


def test_tca_summary_money_in_base(settings, foreign, services):
    from stonks.app.tca import TcaService

    tca = TcaService(services.context)
    before = tca.summary("pf_default")
    assert before.base_currency == "USD" and before.fx_missing == ["EUR"]
    assert before.groups_base and before.groups_base[0].filled_notional is None
    _add_rate(settings, "EUR", "USD", date(2026, 1, 1), 2.0)
    after = tca.summary("pf_default")
    group, money = after.groups[0], after.groups_base[0]
    assert after.fx_missing == []
    assert money.filled_notional == pytest.approx(group.filled_notional * 2.0)
    # REQ-BOOKS-ST-3: that rate was already old on the order's day
    assert before.fx_stale_day is None and after.fx_stale_day == date(2026, 1, 1)


def test_a_pence_quoted_order_costs_pounds(settings, seeded, services):
    """The ledger holds pounds, so a rate for pence would be 100 times off."""
    from stonks.app.tca import TcaService

    _set_currency(settings, "UP.US", "GBX")
    _add_rate(settings, "GBP", "USD", date(2026, 1, 1), 1.25)
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET base_currency = 'USD' WHERE id = 'pf_default'")
    view = TcaService(services.context).summary("pf_default")
    assert view.groups_base[0].filled_notional == pytest.approx(
        view.groups[0].filled_notional * 1.25
    )


def test_the_journal_export_has_base_money_and_the_stage(settings, foreign, services):
    """REQ-BOOKS-TCA-13: without a rate the base cells stay empty."""
    import csv
    import io

    from stonks.app.exports import ExportService

    def rows():
        body = ExportService(services.context, services.portfolio).journal("pf_default").body
        return list(csv.DictReader(io.StringIO(body)))

    before = rows()[0]
    assert (before["currency"], before["base_currency"]) == ("EUR", "USD")
    assert before["fx_rate"] == before["shortfall_base"] == before["filled_value_base"] == ""
    assert (before["stage"], before["paper_or_live"]) == ("sim_paper", "paper")
    _add_rate(settings, "EUR", "USD", date(2026, 1, 1), 2.0)
    row = next(r for r in rows() if r["shortfall_base"])
    assert (float(row["fx_rate"]), row["fx_date"]) == (2.0, "2026-01-01")
    assert float(row["filled_value_base"]) == pytest.approx(
        float(row["quantity"]) * float(row["decision_price"]) * 2.0
    )


def test_book_with_unknown_or_no_currency_reports_in_its_base(settings, seeded, services):
    """A EUR book (a DEGIRO import) never falls back to US dollars."""
    lake = DuckDBLake(settings.lake.path)
    lake.con.execute("UPDATE instruments SET currency = NULL WHERE id = 'UP.US'")
    lake.close()
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET base_currency = 'EUR' WHERE id = 'pf_default'")
    view = services.portfolio.current("pf_default")
    assert view.positions and view.currency == "EUR"
    assert view.total_value_base == pytest.approx(view.total_value)


def test_a_bar_without_a_close_does_not_move_the_price_day(settings, seeded, services):
    """The shown day is the day of the price, not of a later empty bar."""
    before = services.portfolio.current("pf_default").positions[0]
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "INSERT INTO bars (ticker, timestamp, interval, close)"
            " VALUES ('UP.US', '2026-12-01', '1d', NULL)"
        )
    after = services.portfolio.current("pf_default").positions[0]
    assert (after.price, after.price_date) == (before.price, before.price_date)


def test_the_daily_pnl_reads_no_closes_from_before_the_book(
    settings, foreign, services, monkeypatch
):
    """A long price history adds nothing to a young book's read."""
    _add_rate(settings, "EUR", "USD", date(2026, 1, 1), 2.0)
    before = services.operations.pnl(portfolio_id="pf_default")
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "INSERT INTO bars (ticker, timestamp, interval, close) SELECT 'UP.US', d, '1d', 7.0"
            " FROM generate_series(TIMESTAMP '2000-01-01', TIMESTAMP '2009-12-31',"
            " INTERVAL 1 DAY) AS s(d)"
        )
    sizes: list[int] = []
    real = DuckDBLake.sql

    def counted(self, *args, **kwargs):
        df = real(self, *args, **kwargs)
        sizes.append(len(df))
        return df

    monkeypatch.setattr(DuckDBLake, "sql", counted)
    after = services.operations.pnl(portfolio_id="pf_default")
    assert after.base_rows == before.base_rows
    assert max(sizes) < 1_000
