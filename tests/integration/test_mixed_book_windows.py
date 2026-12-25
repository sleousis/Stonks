"""A portfolio of stocks and coins trades each on its own calendar: the
coin ticket goes out on Saturday after the 00:00 UTC close, the stock
ticket on Monday before the New York open, and neither waits for nor is
expired by the other's window (REQ-LEAD-COIN-2, -3)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from stonks.core.clock import FakeClock
from stonks.core.types import Order
from stonks.production.live.settings import SubmitSettings
from stonks.production.submit import _alert_gaps
from stonks.production.tickets import (
    due_tickets,
    expire_due,
    get_ticket,
    order_windows,
    ticket_calendar,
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


def test_a_european_stock_keeps_the_window_of_its_own_exchange():
    """REQ-LEAD-START-5 next to REQ-LEAD-COIN-3: three calendars, three windows."""
    window = order_windows(FRIDAY, DECIDED, SubmitSettings())
    xetra, new_york, coin = (
        window(_order(t)).submit_after for t in ("SAP.XETRA", "AAPL.US", "BTC-USD.CC")
    )
    assert coin == datetime(2026, 12, 19, 0, 5, tzinfo=UTC)
    assert xetra == datetime(2026, 12, 21, 7, 40, tzinfo=UTC)
    assert new_york == datetime(2026, 12, 21, 14, 10, tzinfo=UTC)


def test_a_coin_works_the_calendar_that_never_closes():
    settings = SubmitSettings()
    assert ticket_calendar(settings, "BTC-USD.CC") == "24/7"
    assert ticket_calendar(settings, "SAP.XETRA") == "XETR"
    assert ticket_calendar(settings, "AAPL.US") == "XNYS"


def test_a_coin_held_at_midnight_never_hides_a_stock_held_that_day(state):
    """Both alerts fall on one UTC day, and the owner hears of each."""
    tickets = _write(state)
    events = []
    clock = FakeClock(datetime(2026, 12, 21, 0, 10, tzinfo=UTC))
    for ticker, coins in (("BTC-USD.CC", True), ("AAPL.US", False)):
        held = tickets[ticker]
        reasons = {held.client_id: "the price moved 9%"}
        _alert_gaps(state, "pf_default", [held], reasons, clock, events.append, coins=coins)
    coin, stock = events
    assert coin.dedupe_key != stock.dedupe_key
    assert coin.title == "Coin orders held" and "open" not in coin.body.split("moved")[1]
    assert stock.title == "Orders held before the open"
