"""The broker's side of a manual order preview: commission, margin, buying
power and the latest quote (REQ-EXEC-MAN-11, REQ-EXEC-MAN-12)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from stonks.app.manual_preview import broker_preview_view
from stonks.core.types import Order
from stonks.execution.brokers.base import (
    BookLevel,
    LiveAccountState,
    MarginPreview,
    OrderBook,
    Quote,
)
from stonks.production.live.context import LiveContext
from stonks.production.manual_preview import NO_WHAT_IF, WHAT_IF_FAILED, broker_preview
from tests.unit.test_manual_orders import WorkingBroker, lake  # noqa: F401 - a fixture

DAY = date(2026, 4, 2)
QUOTE = Quote(
    ticker="UP.US",
    last=101.0,
    bid=100.9,
    ask=101.1,
    as_of=datetime(2026, 4, 2, 14, 59, tzinfo=UTC),
    delayed=True,
)
ACCOUNT = LiveAccountState(
    equity=50_000.0,
    cash=50_000.0,
    settled_cash=50_000.0,
    available_funds=40_000.0,
    buying_power=160_000.0,
    currency="USD",
    account_type="margin",
)
ORDER = Order(client_id="c1", ticker="UP.US", side="buy", quantity=5)


class WhatIfBroker(WorkingBroker):
    def __init__(self, answer: MarginPreview | Exception) -> None:
        super().__init__()
        self.answer = answer
        self.asked: list[Order] = []

    def what_if(self, order: Order) -> MarginPreview:
        self.asked.append(order)
        if isinstance(self.answer, Exception):
            raise self.answer
        return replace(self.answer, client_id=order.client_id)


ANSWER = MarginPreview(
    client_id="",
    initial_margin_change=250.0,
    maintenance_margin_change=200.0,
    equity_with_loan_after=49_999.0,
    commission=1.0,
    commission_currency="USD",
)


def _live(account=ACCOUNT, quotes=None) -> LiveContext:
    return LiveContext(
        portfolio_id="pf",
        account=account,
        quotes=quotes if quotes is not None else {"UP.US": QUOTE},
    )


def _preview(broker: Any, lake: Any, live: LiveContext | None = None, currency: str = "USD"):  # noqa: F811
    return broker_preview(broker, ORDER, live or _live(), lake, currency=currency, as_of=DAY)


def _usd_eur(lake, rate: float = 0.9) -> None:  # noqa: F811
    lake.con.execute(
        "INSERT INTO fx_rates (base_currency, quote_currency, observation_date, rate, source)"
        " VALUES ('USD', 'EUR', DATE '2026-04-01', ?, 'test')",
        [rate],
    )


def test_commission_margin_and_buying_power_come_from_the_what_if(lake):  # noqa: F811
    broker = WhatIfBroker(ANSWER)
    out = _preview(broker, lake)
    assert (out.commission, out.commission_currency) == (1.0, "USD")
    margin = out.margin
    assert margin is not None and margin.currency == "USD"
    assert (margin.initial_margin_change, margin.maintenance_margin_change) == (250.0, 200.0)
    # the account lends four times its free funds, so 250 of margin uses 1,000
    assert margin.buying_power_used == pytest.approx(1_000.0)
    assert margin.buying_power_after == pytest.approx(159_000.0)
    assert out.note is None and broker.orders == {}  # nothing was sent
    assert broker.asked == [ORDER]


def test_amounts_are_in_the_books_currency(lake):  # noqa: F811
    _usd_eur(lake)
    out = _preview(WhatIfBroker(ANSWER), lake, currency="EUR")
    assert (out.commission, out.commission_currency) == (pytest.approx(0.9), "EUR")
    assert out.margin is not None and out.margin.currency == "EUR"
    assert out.margin.initial_margin_change == pytest.approx(225.0)
    assert out.margin.buying_power_used == pytest.approx(900.0)


def test_without_a_rate_an_amount_keeps_its_own_currency(lake):  # noqa: F811
    out = _preview(WhatIfBroker(ANSWER), lake, currency="EUR")
    assert (out.commission, out.commission_currency) == (1.0, "USD")
    assert out.margin is not None and out.margin.currency == "USD"


def test_an_order_that_frees_margin_uses_none(lake):  # noqa: F811
    out = _preview(WhatIfBroker(replace(ANSWER, initial_margin_change=-100.0)), lake)
    assert out.margin is not None
    assert out.margin.buying_power_used == 0.0
    assert out.margin.buying_power_after == pytest.approx(160_400.0)


def test_an_account_that_could_not_be_read_leaves_the_buying_power_out(lake):  # noqa: F811
    out = _preview(WhatIfBroker(ANSWER), lake, _live(account=None))
    assert out.margin is not None and out.margin.initial_margin_change == 250.0
    assert out.margin.buying_power is None and out.margin.buying_power_used is None


def test_a_failed_what_if_says_so_without_the_raw_error(lake):  # noqa: F811
    out = _preview(WhatIfBroker(RuntimeError("socket 4002 reset")), lake)
    assert out.note == WHAT_IF_FAILED and out.margin is None and out.commission is None
    assert out.quote == QUOTE


def test_a_broker_without_what_if_still_shows_the_quote(lake):  # noqa: F811
    out = _preview(WorkingBroker(), lake)
    assert out.note == NO_WHAT_IF and out.quote == QUOTE


def test_no_quote_is_no_quote(lake):  # noqa: F811
    assert _preview(WhatIfBroker(ANSWER), lake, _live(quotes={})).quote is None


def test_the_brokers_warning_is_kept(lake):  # noqa: F811
    out = _preview(WhatIfBroker(replace(ANSWER, warning="Order size is small")), lake)
    assert out.warning == "Order size is small"


# ---- market depth (REQ-LEAD-TICK-5) -------------------------------------------------


class DepthBroker(WhatIfBroker):
    """A broker whose login has market depth."""

    def __init__(self, book: OrderBook | Exception | None) -> None:
        super().__init__(ANSWER)
        self.book = book
        self.depth_asked: list[list[str]] = []

    def depth(self, tickers: Any) -> dict[str, OrderBook]:
        self.depth_asked.append(list(tickers))
        if isinstance(self.book, Exception):
            raise self.book
        return {} if self.book is None else {self.book.ticker: self.book}


def _book(age: float = 0.0) -> OrderBook:
    return OrderBook(
        "UP.US",
        bids=(BookLevel(100.9, 50.0),),
        asks=(BookLevel(101.1, 3.0), BookLevel(101.2, 50.0)),
        as_of=datetime.now(UTC) - timedelta(seconds=age),
    )


def test_the_order_is_filled_through_the_book(lake):  # noqa: F811
    broker = DepthBroker(_book())
    out = _preview(broker, lake)
    assert out.depth is not None
    assert out.depth.spread == pytest.approx(0.2)
    assert out.depth.average_price == pytest.approx((3 * 101.1 + 2 * 101.2) / 5)
    assert out.depth.levels == 2
    assert broker.depth_asked == [["UP.US"]]
    assert out.commission == 1.0  # the broker's own cost stays


@pytest.mark.parametrize(
    "book", [None, _book(age=6.0), RuntimeError("down")], ids=["none", "old", "error"]
)
def test_without_a_book_of_now_the_normal_cost_line_stays(lake, book):  # noqa: F811
    if isinstance(book, OrderBook):
        book = _book(age=6.0)
    out = _preview(DepthBroker(book), lake)
    assert out.depth is None
    assert (out.commission, out.note) == (1.0, None)


def test_a_broker_without_depth_is_not_asked(lake):  # noqa: F811
    assert _preview(WhatIfBroker(ANSWER), lake).depth is None


def test_a_waiting_stop_is_not_priced_from_the_book_of_now(lake):  # noqa: F811
    stop = replace(ORDER, order_type="stop", stop_price=110.0)
    out = broker_preview(DepthBroker(_book()), stop, _live(), lake, currency="USD", as_of=DAY)
    assert out.depth is None


def test_the_view_carries_the_book_in_the_ticker_s_currency(lake):  # noqa: F811
    lake.con.execute("UPDATE instruments SET currency = 'USD' WHERE id = 'UP.US'")
    view = broker_preview_view(_preview(DepthBroker(_book()), lake))
    assert view.depth is not None
    assert (view.depth.currency, view.depth.levels, view.depth.beyond) == ("USD", 2, 0)
    assert broker_preview_view(_preview(DepthBroker(None), lake)).depth is None
