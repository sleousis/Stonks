"""The nightly realised P&L agreement check on a stored book
(REQ-BOOKS-PNL-16): journal and tax (before wash sales) read the same fills
and agree to the cent, and a difference alerts the admins once a day."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.app.context import AppContext
from stonks.app.pnl_agreement import BookAgreement, PnlAgreementService, report_differences
from stonks.connections.outside_trades import outside_trades
from stonks.insights.realised import compare_realised
from stonks.journal.trips import load_ledger
from stonks.store.state import SqliteState


@pytest.fixture
def book(settings, people) -> str:
    """A loss sale with a repurchase inside 30 days (a wash sale), fees,
    and a dividend in between."""
    with SqliteState(settings.state.path) as state:
        pid = (
            PortfolioRepository(state)
            .create(Scope(user_id=people["alice"]["id"], role=Role.TRADER), name="Agree")
            .id
        )
        fills = [
            ("a1", "buy", 10, 100.0, 1.00, "2026-01-02T15:00:00+00:00"),
            ("a2", "buy", 10, 120.0, 1.00, "2026-02-03T15:00:00+00:00"),
            ("a3", "sell", 12, 90.0, 0.60, "2026-03-03T15:00:00+00:00"),
            ("a4", "buy", 2, 95.0, 0.10, "2026-03-20T15:00:00+00:00"),
            ("a5", "sell", 10, 130.0, 0.70, "2026-05-04T15:00:00+00:00"),
        ]
        for cid, side, qty, price, fee, at in fills:
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
                " created_at, updated_at, portfolio_id) VALUES (?, 'UP.US', ?, ?,"
                " 'market', 'filled', ?, ?, ?)",
                [cid, side, qty, at, at, pid],
            )
            state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
                " portfolio_id) VALUES (?, 'UP.US', ?, ?, ?, ?, ?)",
                [cid, qty, price, fee, at, pid],
            )
        state.execute(
            "INSERT INTO corporate_action_ledger (portfolio_id, ticker, ex_date, kind, value,"
            " quantity_before, quantity_after, cash_delta, applied_at) VALUES"
            " (?, 'UP.US', '2026-02-10', 'dividend', 1.0, 20, 20, 20.0, '2026-02-10')",
            [pid],
        )
    return pid


def test_journal_and_tax_agree_on_a_stored_book(settings, book):
    service = PnlAgreementService(AppContext(settings))
    for start, end in [
        (date(2026, 1, 1), date(2026, 12, 31)),
        (date(2026, 3, 1), date(2026, 3, 31)),
        (date(2026, 5, 1), date(2026, 5, 31)),
    ]:
        check = service.check(book, start, end)
        assert check.result.journal, (start, check)
        assert check.result.agrees, check.detail()
    # the year: 12 sold at a loss, 10 at a gain, fees in both
    year = service.check(book, date(2026, 1, 1), date(2026, 12, 31)).result.journal["USD"]
    loss = 12 * 90.0 - 0.60 - (10 * 100.0 + 1.00 + 2 * 120.0 + 0.20)
    gain = 10 * 130.0 - 0.70 - (8 * 120.0 + 0.80 + 2 * 95.0 + 0.10)
    assert year == pytest.approx(round(loss + gain, 2))
    assert [b.portfolio_id for b in service.check_all(date(2026, 12, 31))].count(book) == 1


def test_a_difference_alerts_the_admins_once_a_day():
    agree = BookAgreement("pf_a", date(2026, 1, 1), date(2026, 6, 1), compare_realised({}, {}))
    differ = BookAgreement(
        "pf_b",
        date(2026, 1, 1),
        date(2026, 6, 1),
        compare_realised({"USD": 10.00}, {"USD": 10.02}),
    )
    sent: list = []
    assert report_differences([agree, differ], date(2026, 6, 1), sent.append) == ["pf_b"]
    [event] = sent
    assert event.level == "warning" and event.portfolio_id == "pf_b"
    assert event.dedupe_key == "pnl_agreement:pf_b:2026-06-01"
    assert "USD -0.02" in event.body
    assert report_differences([agree], date(2026, 6, 1), sent.append) == []


def test_a_failed_send_is_logged_not_raised():
    differ = BookAgreement(
        "pf_b", date(2026, 1, 1), date(2026, 6, 1), compare_realised({"USD": 1.0}, {})
    )

    def boom(_event):
        raise RuntimeError("down")

    assert report_differences([differ], date(2026, 6, 1), boom) == []


def _quote_in(lake, currency: str) -> None:
    lake.con.execute(
        "INSERT INTO instruments (id, currency) VALUES ('UP.US', ?)"
        " ON CONFLICT (id) DO UPDATE SET currency = EXCLUDED.currency",
        [currency],
    )


def _outside(state, user_id: str, pid: str, provider: str, rows, currency: str = "USD") -> None:
    state.execute(
        "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
        " updated_at) VALUES (?, ?, ?, 'active', '2026-01-01', '2026-01-01')",
        [f"con_{provider}", user_id, provider],
    )
    for n, (qty, price, day) in enumerate(rows):
        state.execute(
            "INSERT INTO broker_activities (connection_id, portfolio_id,"
            " external_account_id, provider_activity_id, kind, raw_symbol, ticker,"
            " quantity, price, amount, fee, currency, trade_date, synced_at) VALUES"
            " (?, ?, 'acc', ?, 'trade', 'UP', 'UP.US', ?, ?, ?, 0, ?, ?, ?)",
            [f"con_{provider}", pid, f"row:{n}", qty, price, -qty * price, currency, day, day],
        )


def test_imported_and_synced_trades_count_on_every_side(settings, people, book):
    """Journal, tax and report read the same outside trades, and a synced
    copy of a fill Stonks already holds counts once."""
    service = PnlAgreementService(AppContext(settings))
    period = (date(2026, 1, 1), date(2026, 12, 31))
    before = service.check(book, *period)
    with SqliteState(settings.state.path) as state:
        _outside(
            state,
            people["alice"]["id"],
            book,
            "csv",
            [(5, 50.0, "2026-06-03"), (-5, 60.0, "2026-06-04")],
        )
        _outside(
            state,
            people["alice"]["id"],
            book,
            "snaptrade",
            [(-10, 130.0, "2026-05-04"), (5, 51.0, "2026-07-03"), (-5, 63.0, "2026-07-06")],
        )
        assert len(load_ledger(state, book).fills) == 9  # 5 own, 4 outside, the copy left out
    after = service.check(book, *period)
    assert after.result.agrees, after.detail()
    earned = after.result.journal["USD"] - before.result.journal["USD"]
    assert earned == pytest.approx(5 * 10.0 + 5 * 12.0)
    assert after.result.base["report"] == after.result.base["tax"] == after.result.journal["USD"]


def test_a_uk_book_is_checked_on_plain_lots(settings, book):
    """UK share matching finds another cost than the journal's lots by law.
    The check replays the same trades as lots, so it raises no false alarm
    and still covers the book."""
    service = PnlAgreementService(AppContext(settings))
    with SqliteState(settings.state.path) as state:
        state.execute("DELETE FROM portfolio_tax_settings WHERE portfolio_id = ?", [book])
        state.execute(
            "INSERT INTO portfolio_tax_settings (portfolio_id, jurisdiction, lot_method,"
            " wash_sales, updated_at, updated_by) VALUES"
            " (?, 'uk', 'fifo', 0, '2026-01-01T00:00:00+00:00', 'test')",
            [book],
        )
    [found] = [b for b in service.check_all(date(2026, 12, 31)) if b.portfolio_id == book]
    assert found.result.agrees and found.result.journal["USD"] != 0


def test_the_three_figures_agree_in_the_base_currency(settings, people, book):
    """A euro portfolio trading in dollars: each gain at its own day's rate.
    The period report prints the same figure."""
    from stonks.app.period_report import PeriodReportService
    from stonks.store.lake import DuckDBLake

    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET base_currency = 'EUR' WHERE id = ?", [book])
    context = AppContext(settings)
    with DuckDBLake(settings.lake.path) as lake:
        _quote_in(lake, "USD")
        lake.upsert_fx_rates(
            pd.DataFrame(
                [
                    {
                        "base_currency": "EUR",
                        "quote_currency": "USD",
                        "observation_date": day,
                        "rate": rate,
                        "source": "test",
                    }
                    for day, rate in ((date(2026, 3, 3), 1.25), (date(2026, 5, 4), 1.0))
                ]
            )
        )
    service = PnlAgreementService(context)
    got = service.check(book, date(2026, 1, 1), date(2026, 12, 31), "EUR").result
    loss = 12 * 90.0 - 0.60 - (10 * 100.0 + 1.00 + 2 * 120.0 + 0.20)
    gain = 10 * 130.0 - 0.70 - (8 * 120.0 + 0.80 + 2 * 95.0 + 0.10)
    assert got.base["journal"] == pytest.approx(loss / 1.25 + gain, abs=0.01)
    assert got.base["journal"] == got.base["tax"] == got.base["report"]
    printed = PeriodReportService(context).report(book, "2026").realised
    assert printed == pytest.approx(got.base["report"], abs=0.005)


def test_a_london_stock_is_taxed_in_pounds_not_pence(settings, people, book):
    """The lake quotes London in pence and production trades it in pounds."""
    from stonks.store.lake import DuckDBLake

    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET base_currency = 'GBP' WHERE id = ?", [book])
    with DuckDBLake(settings.lake.path) as lake:
        _quote_in(lake, "GBX")
    got = PnlAgreementService(AppContext(settings)).check(
        book, date(2026, 1, 1), date(2026, 12, 31), "GBP"
    )
    assert got.result.agrees, got.detail()
    assert set(got.result.tax) == {"GBP"}
    assert got.result.base["tax"] == got.result.base["report"] == got.result.tax["GBP"]


def test_a_sale_with_no_purchase_on_record_is_named_in_the_tax_file(settings, people, book):
    """A broker sync can start after the purchase. The file says so instead
    of passing a short sale off as the truth."""
    from stonks.app.tax import TaxService

    tax = TaxService(AppContext(settings))
    assert "older statements" not in tax.gains_csv(book, 2026)
    with SqliteState(settings.state.path) as state:
        _outside(state, people["alice"]["id"], book, "snaptrade", [(-5, 60.0, "2026-06-04")])
    assert "UP.US: your broker or an import reports more sold" in tax.gains_csv(book, 2026)
    assert "older statements" in tax.open_lots_csv(book, date(2026, 12, 31))


@pytest.mark.parametrize(
    ("rows", "extra"),
    [
        ([(-7, 90.0, "2026-03-03"), (-5, 90.0, "2026-03-03")], 0),  # one fill, two rows
        ([(-12, 90.0, "2026-03-03"), (-3, 91.0, "2026-03-03")], 1),  # and a trade of your own
        ([(-12, 90.0, "2026-03-03"), (-12, 90.0, "2026-03-03")], 1),
        ([(-12, 90.0, "2026-03-02")], 1),  # another day is another trade
    ],
)
def test_a_fill_the_broker_reports_in_parts_counts_once(settings, people, book, rows, extra):
    with SqliteState(settings.state.path) as state:
        _outside(state, people["alice"]["id"], book, "snaptrade", rows)
        assert len(outside_trades(state, book)) == extra


def test_one_broker_row_for_an_order_filled_in_parts_counts_once(settings, people, book):
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES ('a3', 'UP.US', 4, 90, 0, '2026-03-03T15:01:00+00:00', ?)",
            [book],
        )
        rows = [(-16, 90.0, "2026-03-03"), (-2, 91.0, "2026-03-03")]
        _outside(state, people["alice"]["id"], book, "snaptrade", rows)
        assert [t.quantity for t in outside_trades(state, book)] == [2.0]
