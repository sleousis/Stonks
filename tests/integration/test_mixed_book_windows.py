"""A portfolio of stocks and coins trades each on its own calendar: the
coin ticket goes out on Saturday after the 00:00 UTC close, the stock
ticket on Monday before the New York open, and neither waits for nor is
expired by the other's window (REQ-LEAD-COIN-2, -3)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from stonks.core.types import Order
from stonks.production.live.settings import SubmitSettings
from stonks.production.tickets import (
    due_tickets,
    expire_due,
    get_ticket,
    order_windows,
    write_tickets,
)

FRIDAY = date(2026, 12, 18)
DECIDED = datetime(2026, 12, 18, 21, 45, tzinfo=UTC)
SATURDAY_SEND = datetime(2026, 12, 19, 0, 10, tzinfo=UTC)
MONDAY_SEND = datetime(2026, 12, 21, 14, 15, tzinfo=UTC)  # New York open minus 15


def _order(ticker: str) -> Order:
    return Order(
        client_id=f"2026-12-18:{ticker}:buy",
        ticker=ticker,
        side="buy",
        quantity=1.0,
        portfolio_id="pf_default",
        decision_price=100.0,
    )


def _write(state):
    tickets = write_tickets(
        state,
        [_order("AAPL.US"), _order("BTC-USD.CC")],
        portfolio_id="pf_default",
        tick_id="t1",
        as_of=FRIDAY,
        window=order_windows(FRIDAY, DECIDED, SubmitSettings(), {"BTC-USD.CC": "crypto"}),
        hold=lambda _o: None,
        now=DECIDED,
    )
    return {t.ticker: t for t in tickets}


def test_the_coin_goes_out_on_saturday_and_the_stock_waits_for_monday(state):
    by_ticker = _write(state)
    assert expire_due(state, SATURDAY_SEND) == []
    assert [t.ticker for t in due_tickets(state, SATURDAY_SEND)] == ["BTC-USD.CC"]
    # Saturday's window closes: the unsent coin ticket expires, the stock one does not
    after_coin_window = SATURDAY_SEND + timedelta(hours=3)
    assert expire_due(state, after_coin_window) == [by_ticker["BTC-USD.CC"].id]
    assert get_ticket(state, by_ticker["AAPL.US"].id).status == "approved"
    assert [t.ticker for t in due_tickets(state, MONDAY_SEND)] == ["AAPL.US"]


def test_a_coin_ticket_is_never_held_for_the_stock_window(state):
    _write(state)
    stock_window_monday = MONDAY_SEND
    assert "BTC-USD.CC" not in {t.ticker for t in due_tickets(state, stock_window_monday)}
    coin = next(t for t in due_tickets(state, SATURDAY_SEND))
    assert coin.expires_at < datetime(2026, 12, 21, tzinfo=UTC)
