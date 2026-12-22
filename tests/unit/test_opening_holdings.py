"""Opening holdings (review finding 30): what the holdings exports of a
book prove was held that none of its trades explain."""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from stonks.accounts import DEFAULT_OWNER_ID
from stonks.connections.outside_trades import (
    ACTIVITY_ID_BASE,
    HOLDING_ID_BASE,
    opening_holdings,
)

PF = "pf_open"
ISIN = "US0000000001"


@pytest.fixture
def book(state):
    state.execute(
        "INSERT INTO broker_connections (id, user_id, provider, status, created_at, updated_at)"
        " VALUES ('con_open', ?, 'csv', 'active', '2026-01-01', '2026-01-01')",
        [DEFAULT_OWNER_ID],
    )
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, base_currency, created_at)"
        " VALUES (?, ?, 'Open', 'broker', 'EUR', '2026-01-01')",
        [PF, DEFAULT_OWNER_ID],
    )
    return state


def _export(state, imp: str, day: str, lines, *, created: str = "2026-06-01") -> None:
    """``lines``: ``(raw symbol, ticker, quantity, price, currency)``."""
    state.execute(
        "INSERT INTO statement_imports (id, user_id, portfolio_id, connection_id, mapping_json,"
        " rows_total, rows_added, rows_duplicate, rows_skipped, created_at, kind, as_of)"
        " VALUES (?, ?, ?, 'con_open', '{}', 1, 1, 0, 0, ?, 'holdings', ?)",
        [imp, DEFAULT_OWNER_ID, PF, created, day],
    )
    for i, (raw, ticker, qty, price, currency) in enumerate(lines):
        state.execute(
            "INSERT INTO statement_import_holdings (import_id, row_id, raw_symbol, ticker,"
            " quantity, price, currency, is_cash) VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
            [imp, f"r{i}", raw, ticker, qty, price, currency],
        )


def _trade(state, aid: int, day: str, qty: float, price: float, ticker: str | None = "A.US"):
    state.execute(
        "INSERT INTO broker_activities (id, connection_id, portfolio_id, external_account_id,"
        " provider_activity_id, kind, ticker, raw_symbol, quantity, price, amount, fee,"
        " currency, trade_date, synced_at) VALUES (?, 'con_open', ?, 'csv', ?, 'trade', ?, ?, ?,"
        " ?, ?, 0, 'EUR', ?, '2026-06-01')",
        [aid, PF, f"x{aid}", ticker, ISIN, qty, price, -qty * price, day],
    )


def _split(state, day: str, ratio: float) -> None:
    state.execute(
        "INSERT INTO corporate_action_ledger (portfolio_id, ticker, ex_date, kind, value,"
        " quantity_before, quantity_after, cash_delta, applied_at)"
        " VALUES (?, 'A.US', ?, 'split', ?, 1, 1, 0, '2026-06-01')",
        [PF, day, ratio],
    )


def _got(state) -> list[tuple[str, str, float, float | None]]:
    return [
        (o.symbol, o.as_of.isoformat(), round(o.quantity, 6), o.price)
        for o in opening_holdings(state, PF)
    ]


def _line(qty: float, price: float = 40.0, currency: str = "EUR", ticker: str | None = "A.US"):
    return (ISIN, ticker, qty, price, currency)


def test_no_export_opens_nothing(book):
    _trade(book, 1, "2026-02-02", -100, 55.0)
    assert _got(book) == []


def test_only_what_the_trades_leave_unexplained_opens(book):
    _trade(book, 1, "2025-12-01", 30, 20.0)
    _export(book, "h1", "2026-01-02", [_line(100)])
    assert _got(book) == [("A.US", "2026-01-02", 70.0, 40.0)]


def test_a_price_in_pence_is_in_pounds(book):
    _export(book, "h1", "2026-01-02", [_line(100, 250.0, "GBX")])
    [o] = opening_holdings(book, PF)
    assert (o.price, o.currency) == (pytest.approx(2.5), "GBP")


def test_a_later_export_without_the_shares_keeps_the_ones_that_were_sold(book):
    """The first export lists 100, they are sold, the next no longer lists
    them: the sale still closes shares that were held."""
    _export(book, "h1", "2026-01-02", [_line(100)])
    _trade(book, 1, "2026-02-02", -100, 55.0)
    _export(book, "h2", "2026-03-02", [])
    assert _got(book) == [("A.US", "2026-01-02", 100.0, 40.0)]


def test_shares_a_later_export_no_longer_lists_leave_the_openings(book):
    _export(book, "h1", "2026-01-02", [_line(100)])
    _trade(book, 1, "2026-02-02", -60, 55.0)
    _export(book, "h2", "2026-03-02", [_line(10)])
    # 100 held, 60 sold, 10 left: 30 left the book with no trade
    assert _got(book) == [("A.US", "2026-01-02", 70.0, 40.0)]


def test_more_shares_in_a_later_export_open_on_its_day(book):
    _export(book, "h1", "2026-01-02", [_line(100)])
    _export(book, "h2", "2026-03-02", [_line(150, 45.0)])
    assert _got(book) == [("A.US", "2026-01-02", 100.0, 40.0), ("A.US", "2026-03-02", 50.0, 45.0)]


def test_shares_sold_before_the_export_open_before_that_sale(book):
    """The trades start with a sale of shares bought long before."""
    _trade(book, 1, "2025-12-10", -50, 55.0)
    _export(book, "h1", "2026-01-02", [_line(100)])
    assert _got(book) == [("A.US", "2025-12-09", 50.0, 55.0), ("A.US", "2026-01-02", 100.0, 40.0)]


def test_a_sale_of_all_shares_before_the_export_is_no_short(book):
    _trade(book, 1, "2025-12-10", -50, 55.0)
    _export(book, "h1", "2026-01-02", [])
    assert _got(book) == [("A.US", "2025-12-09", 50.0, 55.0)]


def test_a_short_the_trades_cover_opens_nothing(book):
    _trade(book, 1, "2025-12-10", -50, 55.0)
    _trade(book, 2, "2025-12-15", 50, 50.0)
    _export(book, "h1", "2026-01-02", [])
    assert _got(book) == []


def test_a_short_the_export_lists_opens_nothing(book):
    _trade(book, 1, "2025-12-10", -50, 55.0)
    _export(book, "h1", "2026-01-02", [_line(-50)])
    assert _got(book) == []


def test_openings_of_one_day_are_one(book):
    """The second export shows more shares were sold the day after the
    first: the same day opens once, with both quantities."""
    _export(book, "h1", "2026-01-02", [_line(10)])
    _trade(book, 1, "2026-01-03", -30, 55.0)
    _export(book, "h2", "2026-03-02", [])
    assert _got(book) == [("A.US", "2026-01-02", 30.0, 40.0)]


def test_a_split_before_the_export_is_counted(book):
    _trade(book, 1, "2025-11-03", 10, 80.0)
    _split(book, "2025-12-01", 4.0)
    _export(book, "h1", "2026-01-02", [_line(40)])
    assert _got(book) == []


def test_a_split_between_two_exports_is_counted(book):
    _export(book, "h1", "2026-01-02", [_line(10, 80.0)])
    _trade(book, 1, "2026-01-05", 5, 80.0)
    _split(book, "2026-02-02", 4.0)
    _export(book, "h2", "2026-03-02", [_line(40, 20.0)])
    # 60 split shares explained, 40 listed: 20 of them (5 old ones) left
    assert _got(book) == [("A.US", "2026-01-02", 5.0, 80.0)]


def test_a_second_file_of_one_day_adds_its_new_lines(book):
    """An import keeps only the lines the earlier one did not have."""
    _export(book, "h1", "2026-01-02", [_line(100), ("US0000000002", "B.US", 5, 10.0, "EUR")])
    _export(book, "h2", "2026-01-02", [_line(120)], created="2026-06-02")
    assert _got(book) == [("A.US", "2026-01-02", 120.0, 40.0), ("B.US", "2026-01-02", 5.0, 10.0)]


def test_a_line_with_no_ticker_joins_the_trades_of_its_symbol(book):
    _trade(book, 1, "2025-12-01", 100, 20.0)
    _export(book, "h1", "2026-01-02", [_line(100, ticker=None)])
    assert _got(book) == []


def test_an_export_that_names_another_listing_meets_the_same_trades(book):
    """The export maps the ISIN to New York, the trades to Frankfurt."""
    _trade(book, 1, "2025-12-01", 60, 20.0, ticker="A.XETRA")
    _export(book, "h1", "2026-01-02", [_line(100, ticker="A.US")])
    assert _got(book) == [("A.XETRA", "2026-01-02", 40.0, 40.0)]


def test_a_new_isin_of_the_same_ticker_meets_the_same_trades(book):
    _trade(book, 1, "2025-12-01", 100, 20.0)
    _export(book, "h1", "2026-01-02", [("US0000000009", "A.US", 100, 40.0, "EUR")])
    assert _got(book) == []


def test_a_rounded_fraction_is_no_missing_trade(book):
    """The export says 12.35, the trades add up to 12.3456."""
    _trade(book, 1, "2025-12-01", 12.3456, 20.0)
    _export(book, "h1", "2026-01-02", [_line(12.35)])
    assert _got(book) == []


def test_one_missing_share_of_many_is_not_rounding(book):
    _trade(book, 1, "2025-12-01", 4999, 20.0)
    _export(book, "h1", "2026-01-02", [_line(5000)])
    assert _got(book) == [("A.US", "2026-01-02", 1.0, 40.0)]


def test_mapping_the_symbol_keeps_the_id(book):
    _export(book, "h1", "2026-01-02", [_line(100, ticker=None)])
    [before] = opening_holdings(book, PF)
    book.execute("UPDATE statement_import_holdings SET ticker = 'A.US'")
    [after] = opening_holdings(book, PF)
    assert (before.symbol, after.symbol) == (ISIN, "A.US")
    assert after.ledger_id == before.ledger_id


def test_an_undone_export_opens_nothing(book):
    _export(book, "h1", "2026-01-02", [_line(100)])
    assert opening_holdings(book, PF, without="h1") == []
    book.execute("UPDATE statement_imports SET undone_at = '2026-06-02'")
    assert _got(book) == []


def test_the_id_is_the_same_when_the_export_is_imported_again(book):
    """A journal review stays on its trade, and no other trade gets its id."""
    _export(book, "h1", "2026-01-02", [_line(100), ("US0000000002", "B.US", 5, 10.0, "EUR")])
    before = {o.symbol: o.ledger_id for o in opening_holdings(book, PF)}
    book.execute("DELETE FROM statement_import_holdings")
    book.execute("UPDATE statement_imports SET undone_at = '2026-06-02'")
    _export(book, "h2", "2026-01-02", [("US0000000002", "B.US", 5, 10.0, "EUR"), _line(100)])
    assert {o.symbol: o.ledger_id for o in opening_holdings(book, PF)} == before
    assert len(set(before.values())) == 2
    for value in before.values():
        assert HOLDING_ID_BASE <= value < 2**53
    assert HOLDING_ID_BASE > ACTIVITY_ID_BASE


def test_the_shares_are_held_from_the_end_of_the_day(book):
    _export(book, "h1", "2026-01-02", [_line(100)])
    [o] = opening_holdings(book, PF)
    assert o.as_of == date(2026, 1, 2)
    assert (o.opened_at.hour, o.opened_at.minute) == (23, 59)


def test_a_review_needs_a_portfolio_with_an_export(book):
    """Migration 127: an opening's id is in no table, so the check asks for
    the portfolio's holdings export."""
    review = (
        "INSERT INTO trade_annotations (portfolio_id, trade_id, review, updated_by, updated_at)"
        " VALUES (?, ?, 'held for years', 'user:u', '2026-06-01')"
    )
    with pytest.raises(sqlite3.IntegrityError, match="its trade's portfolio"):
        book.execute(review, [PF, HOLDING_ID_BASE + 7])
    _export(book, "h1", "2026-01-02", [_line(100)])
    [o] = opening_holdings(book, PF)
    book.execute(review, [PF, o.ledger_id])
    # the other two ranges still name their row
    for trade_id in (1, ACTIVITY_ID_BASE + 1):
        with pytest.raises(sqlite3.IntegrityError, match="its trade's portfolio"):
            book.execute(review, [PF, trade_id])
