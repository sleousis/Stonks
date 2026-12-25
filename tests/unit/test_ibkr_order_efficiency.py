"""IBKR's Order Efficiency Ratio counted per account and day
(REQ-EXEC-BRK-16), against the fake gateway."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.core.clock import FixedClock
from stonks.core.types import Order
from stonks.execution.brokers.base import OrderRejectedError
from stonks.execution.brokers.ibkr.client import IbShortableClient
from stonks.execution.brokers.ibkr.efficiency import (
    CountingIbClient,
    EfficiencyRecorder,
    OrderEfficiency,
    broker_day,
    order_efficiency,
)
from stonks.execution.brokers.ibkr.factory import connect_ibkr
from stonks.execution.brokers.ibkr.settings import (
    IbkrBrokerConfig,
    IbkrEfficiencySettings,
    IbkrGatewayConfig,
)
from tests.fakes.ib_gateway import T0, FakeIbGateway

DAY = broker_day(T0)
CONFIG = IbkrBrokerConfig(
    gateways={
        "paper": IbkrGatewayConfig(
            host="gw", port=4004, mode="paper", portfolios=["pf_default"], account_id="DU1234567"
        )
    }
)


def _broker(state, gw: FakeIbGateway, *, role="tick"):
    return connect_ibkr(
        CONFIG,
        portfolio_id="pf_default",
        role=role,
        state=state,
        clock=FixedClock(T0),
        client_factory=lambda e: gw,
    )


def _buy(client_id: str) -> Order:
    return Order(
        client_id=client_id, ticker="AAPL.US", side="buy", quantity=10, decision_price=100.0
    )


def test_submissions_cancels_and_executed_orders_are_counted(state):
    gw = FakeIbGateway()
    broker = _broker(state, gw)
    for i in range(4):
        broker.place_order(_buy(f"o{i}"))
    assert broker.cancel_order("o0")
    # two executions of one order are one executed order, read twice
    gw.fill("o1", 4, 100.0)
    gw.fill("o1", 6, 100.0)
    broker.reconcile()
    broker.reconcile()

    got = order_efficiency(state, "paper", DAY)
    assert (got.submitted, got.cancelled, got.executed) == (4, 1, 1)
    assert got.ratio == pytest.approx(5 / 2)
    # another process reading the same executions adds nothing
    _broker(state, gw).reconcile()
    assert order_efficiency(state, "paper", DAY) == got
    assert order_efficiency(state, "paper", DAY + timedelta(days=1)).messages == 0


def test_a_refused_order_counts_and_the_account_id_is_never_stored(state):
    gw = FakeIbGateway()
    gw.reject_next = (201, "Order rejected")
    with pytest.raises(OrderRejectedError):
        _broker(state, gw).place_order(_buy("o1"))
    rows = [dict(r) for r in state.sql("SELECT * FROM broker_order_messages")]
    assert [r["kind"] for r in rows] == ["submitted"]
    assert rows[0]["account"].startswith("DUx") and "1234567" not in str(rows)


def test_the_stop_button_counts_one_message(state):
    broker = _broker(state, FakeIbGateway())
    broker.place_order(_buy("o1"))
    broker.cancel_all()
    assert order_efficiency(state, "paper", DAY).cancelled == 1


def test_a_failed_write_never_stops_an_order(state):
    gw = FakeIbGateway()
    broker = _broker(state, gw)
    state.execute("DROP TABLE broker_order_messages")
    broker.place_order(_buy("o1"))
    assert len(gw.sent) == 1
    assert order_efficiency(state, "paper", DAY) == OrderEfficiency("paper", DAY)


def test_optional_client_calls_stay_visible(state):
    recorder = EfficiencyRecorder(state, "paper")
    assert isinstance(CountingIbClient(FakeIbGateway(), recorder), IbShortableClient)
    assert not isinstance(CountingIbClient(object(), recorder), IbShortableClient)


def test_a_read_only_session_is_not_counted(state):
    assert not isinstance(_broker(state, FakeIbGateway(), role="health").client, CountingIbClient)
    assert isinstance(_broker(state, FakeIbGateway(), role="tick").client, CountingIbClient)


def test_the_day_is_new_yorks():
    assert broker_day(datetime(2026, 1, 6, 3, 0, tzinfo=UTC)) == date(2026, 1, 5)


@pytest.mark.parametrize(
    ("submitted", "cancelled", "executed", "status"),
    [
        (60, 30, 0, "ok"),  # under the minimum, whatever the ratio
        (100, 0, 9, "ok"),  # 10
        (150, 0, 9, "near"),  # 15
        (200, 0, 9, "near"),  # 20 is the limit, not past it
        (150, 60, 9, "over"),  # 21
    ],
)
def test_the_status_warns_before_the_limit(submitted, cancelled, executed, status):
    counted = OrderEfficiency("paper", DAY, submitted, cancelled, executed)
    assert counted.status(IbkrEfficiencySettings()) == status


def test_the_warning_must_come_before_the_limit():
    with pytest.raises(ValueError, match="warn_ratio"):
        IbkrEfficiencySettings(limit=10, warn_ratio=10)
