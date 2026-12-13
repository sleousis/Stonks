"""The nightly realised P&L agreement check on a stored book
(REQ-BOOKS-PNL-16): journal and tax (before wash sales) read the same fills
and agree to the cent, and a difference alerts the admins once a day."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.app.context import AppContext
from stonks.app.pnl_agreement import BookAgreement, PnlAgreementService, report_differences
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


def test_imported_and_synced_trades_raise_no_false_difference(settings, people, book):
    """The journal also reads trades from outside Stonks, tax reads the
    imported ones only. The check compares Stonks' own fills on both sides."""
    service = PnlAgreementService(AppContext(settings))
    period = (date(2026, 1, 1), date(2026, 12, 31))
    before = service.check(book, *period)
    with SqliteState(settings.state.path) as state:
        for n, provider in enumerate(("csv", "snaptrade")):
            state.execute(
                "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
                " updated_at) VALUES (?, ?, ?, 'active', '2026-01-01', '2026-01-01')",
                [f"con_{provider}", people["alice"]["id"], provider],
            )
            for row, (qty, price, day) in enumerate(
                [(5, 50.0 + n, "2026-03-03"), (-5, 60.0 + n, "2026-04-03")]
            ):
                state.execute(
                    "INSERT INTO broker_activities (connection_id, portfolio_id,"
                    " external_account_id, provider_activity_id, kind, raw_symbol, ticker,"
                    " quantity, price, amount, fee, currency, trade_date, synced_at) VALUES"
                    " (?, ?, 'acc', ?, 'trade', 'UP', 'UP.US', ?, ?, ?, 0, 'USD', ?, ?)",
                    [f"con_{provider}", book, f"row:{row}", qty, price, -qty * price, day, day],
                )
        assert len(load_ledger(state, book).fills) == 9  # the journal does read them
    after = service.check(book, *period)
    assert after.result.agrees, after.detail()
    assert after.result == before.result


def test_a_uk_book_is_left_out_of_the_nightly_check(settings, book):
    """UK share matching finds another cost than the journal's lots by law,
    so comparing the two would alert every night."""
    service = PnlAgreementService(AppContext(settings))
    day = date(2026, 12, 31)
    assert book in [b.portfolio_id for b in service.check_all(day)]
    with SqliteState(settings.state.path) as state:
        state.execute("DELETE FROM portfolio_tax_settings WHERE portfolio_id = ?", [book])
        state.execute(
            "INSERT INTO portfolio_tax_settings (portfolio_id, jurisdiction, lot_method,"
            " wash_sales, updated_at, updated_by) VALUES"
            " (?, 'uk', 'fifo', 0, '2026-01-01T00:00:00+00:00', 'test')",
            [book],
        )
    assert book not in [b.portfolio_id for b in service.check_all(day)]
