"""Tick helpers at their edges: who owns a holding when its attribution is
gone, and the broker's what-if preview written on each ticket."""

from __future__ import annotations

from stonks.core.types import Order
from stonks.execution.brokers.base import MarginPreview
from stonks.logging import get_logger
from stonks.production.tick import _main_owners, _what_if


def test_a_holding_belongs_to_its_largest_share():
    shares = {"A.US": {"s_small": 0.2, "s_big": -0.8}, "C.US": {}}
    # nobody is known to own C.US and D.US
    assert _main_owners(shares, ["A.US", "C.US", "D.US"]) == {"A.US": "s_big"}


class _Previewer:
    def __init__(self) -> None:
        self.asked: list[str] = []

    def what_if(self, order: Order) -> MarginPreview:
        self.asked.append(order.client_id)
        if order.ticker == "BAD.US":
            raise TimeoutError("no answer from the gateway " + "x" * 300)
        return MarginPreview(client_id=order.client_id, initial_margin_change=100.0,
                             maintenance_margin_change=80.0, equity_with_loan_after=9_900.0,
                             commission=1.0, commission_currency="USD",
                             warning="close to the limit")  # fmt: skip


def test_the_what_if_preview_is_noted_per_order_and_a_failure_never_stops_it():
    orders = [
        Order(client_id="ok", ticker="A.US", side="buy", quantity=1.0),
        Order(client_id="bad", ticker="BAD.US", side="buy", quantity=1.0),
    ]
    broker = _Previewer()
    out = _what_if(broker, orders, get_logger("test"))  # type: ignore[arg-type]
    assert broker.asked == ["ok", "bad"]
    assert out["ok"]["what_if"] == {
        "commission": 1.0,
        "commission_currency": "USD",
        "initial_margin_change": 100.0,
        "maintenance_margin_change": 80.0,
        "equity_with_loan_after": 9_900.0,
        "warning": "close to the limit",
    }
    assert out["bad"]["what_if_error"].startswith("no answer from the gateway")
    assert len(out["bad"]["what_if_error"]) == 200
    assert _what_if(None, orders, get_logger("test")) == {}
