"""The broker's side of a manual order preview: commission, margin, buying
power and the latest quote (REQ-EXEC-MAN-11, REQ-EXEC-MAN-12)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

import pytest

from stonks.core.types import Order
from stonks.execution.brokers.base import LiveAccountState, MarginPreview, Quote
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
