"""Changing a manual order at a broker (roadmap 20.1): the change books the
broker's fills before it sizes the replacement, waits a moment for a cancel
the broker only acknowledged, and a change whose cancel was confirmed too
late can be sent again, so the trader never ends with no order and never
with more than they asked for."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from stonks.execution.brokers.base import Execution
from stonks.production.manual import ManualOrderRefused, change_manual_order
from tests.unit import test_manual_orders as base
from tests.unit.test_manual_orders import NOW, WorkingBroker, _book, _order

# the fixtures of the main manual order tests
lake, state, owner, portfolio_id, tick = (
    base.lake, base.state, base.owner, base.portfolio_id, base.tick,
)  # fmt: skip

LIMIT = {"order_type": "limit", "limit_price": 95.0}


class ExecBroker(WorkingBroker):
    """Reports fills as executions (like IBKR): the order state never books
    a fill, only the executions do."""

    def __init__(self) -> None:
        super().__init__()
        self.execs: list[Execution] = []

    def executions(self, since):
        return list(self.execs)

    def fill(self, client_id: str, qty: float, price: float = 95.0) -> None:
        st = self.orders[client_id]
        self.orders[client_id] = replace(
            st, status="partially_filled", filled_quantity=st.filled_quantity + qty,
            avg_fill_price=price,
        )  # fmt: skip
        self.execs.append(
            Execution(
                broker_exec_id=f"x-{len(self.execs)}",
                client_id=client_id,
                ticker=st.ticker,
                side=st.side,
                quantity=qty,
                price=price,
                executed_at=NOW - timedelta(minutes=1),
            )
        )

    def cancel_order(self, client_id: str) -> bool:
        st = self.orders.get(client_id)
        if st is None or st.status not in ("pending", "partially_filled"):
            return False
        self.orders[client_id] = replace(st, status="cancelled")
        return True


class SlowCancel(WorkingBroker):
    """Acknowledges a cancel first (pending_cancel) and confirms it only
    after ``confirm_after`` more looks at the order."""

    def __init__(self, confirm_after: int) -> None:
        super().__init__()
        self.confirm_after = confirm_after
        self.cancelling: dict[str, int] = {}

    def cancel_order(self, client_id: str) -> bool:
        st = self.orders.get(client_id)
        if st is None or st.status != "pending":
            return False
        self.orders[client_id] = replace(st, state="pending_cancel")
        self.cancelling[client_id] = 0
        return True

    def get_order_state(self, client_id: str):
        st = self.orders.get(client_id)
        if st is not None and client_id in self.cancelling:
            seen = self.cancelling[client_id]
            if seen > self.confirm_after:
                st = self.orders[client_id] = replace(st, status="cancelled", state="cancelled")
            self.cancelling[client_id] = seen + 1
        return st


def _place(state, lake, tick, book, **kw):
    from stonks.production.manual import place_manual_order

    return place_manual_order(
        state, lake, _order(book.portfolio_id, book.owner_id, **(LIMIT | kw)), book, tick, now=NOW
    ).client_id


def _change(state, lake, tick, book, cid, **kw):
    return change_manual_order(state, lake, cid, book, tick, actor="user:x", reason="r",
                               now=NOW, **kw)  # fmt: skip


def _sent(broker: WorkingBroker, cid: str) -> float:
    return broker.orders[cid].quantity


def test_a_change_books_the_brokers_fills_before_it_sizes_the_replacement(
    state, lake, tick, portfolio_id, owner
):
    broker = ExecBroker()
    book = _book(portfolio_id, owner, broker=broker)
    cid = _place(state, lake, tick, book, quantity=10.0)
    broker.fill(cid, 6.0)  # filled at the broker, not yet booked here
    out = _change(state, lake, tick, book, cid, limit_price=96.0)
    # 10 asked: 6 filled, so the replacement is for the 4 left, not 10
    assert out.quantity == pytest.approx(4.0)
    assert _sent(broker, out.client_id) == pytest.approx(4.0)
    [booked] = state.sql("SELECT SUM(quantity) AS q FROM fills WHERE order_client_id = ?", [cid])
    assert booked["q"] == pytest.approx(6.0)


def test_a_change_books_fills_that_arrive_while_it_cancels(state, lake, tick, portfolio_id, owner):
    class FillsDuringCancel(ExecBroker):
        def cancel_order(self, client_id: str) -> bool:
            self.fill(client_id, 7.0)
            return super().cancel_order(client_id)

    broker = FillsDuringCancel()
    book = _book(portfolio_id, owner, broker=broker)
    cid = _place(state, lake, tick, book, quantity=10.0)
    out = _change(state, lake, tick, book, cid, limit_price=96.0)
    assert out.quantity == pytest.approx(3.0)
    assert _sent(broker, out.client_id) == pytest.approx(3.0)


def test_a_change_waits_briefly_for_the_cancel_to_be_confirmed(
    state, lake, tick, portfolio_id, owner
):
    broker = SlowCancel(confirm_after=2)
    book = _book(portfolio_id, owner, broker=broker)
    cid = _place(state, lake, tick, book, quantity=10.0)
    naps: list[float] = []
    out = _change(state, lake, tick, book, cid, limit_price=96.0, sleep=naps.append)
    assert out.status == "pending" and out.client_id != cid
    assert naps and sum(naps) <= 5.0
    [orig] = state.sql("SELECT status FROM orders WHERE client_id = ?", [cid])
    assert orig["status"] == "cancelled"


def test_a_change_never_waits_longer_than_its_limit(state, lake, tick, portfolio_id, owner):
    broker = SlowCancel(confirm_after=10_000)
    book = _book(portfolio_id, owner, broker=broker)
    cid = _place(state, lake, tick, book, quantity=10.0)
    naps: list[float] = []
    with pytest.raises(ManualOrderRefused, match="not confirmed yet"):
        _change(state, lake, tick, book, cid, limit_price=96.0, sleep=naps.append,
                cancel_wait=1.0)  # fmt: skip
    assert sum(naps) <= 1.0 + 1e-9
    assert [r[0] for r in state.sql("SELECT client_id FROM orders")] == [cid]


def test_a_change_confirmed_too_late_is_placed_when_sent_again(
    state, lake, tick, portfolio_id, owner
):
    broker = SlowCancel(confirm_after=10_000)
    book = _book(portfolio_id, owner, broker=broker)
    cid = _place(state, lake, tick, book, quantity=10.0)
    with pytest.raises(ManualOrderRefused, match="not confirmed yet"):
        _change(state, lake, tick, book, cid, limit_price=96.0, sleep=lambda s: None)
    broker.confirm_after = 0  # the broker confirms the cancel later
    out = _change(state, lake, tick, book, cid, limit_price=96.0, sleep=lambda s: None)
    assert out.client_id == f"{cid}.r1" and out.status == "pending"
    assert _sent(broker, out.client_id) == pytest.approx(10.0)
    # once the replacement is out, the cancelled original cannot change again
    with pytest.raises(ManualOrderRefused, match="is cancelled; only a working order"):
        _change(state, lake, tick, book, cid, limit_price=97.0, sleep=lambda s: None)


def test_a_change_confirmed_too_late_counts_the_fills_before_the_cancel(
    state, lake, tick, portfolio_id, owner
):
    class SlowExec(SlowCancel, ExecBroker):
        def __init__(self) -> None:
            ExecBroker.__init__(self)
            self.confirm_after = 10_000
            self.cancelling = {}

    broker = SlowExec()
    book = _book(portfolio_id, owner, broker=broker)
    cid = _place(state, lake, tick, book, quantity=10.0)
    with pytest.raises(ManualOrderRefused, match="not confirmed yet"):
        _change(state, lake, tick, book, cid, limit_price=96.0, sleep=lambda s: None)
    broker.fill(cid, 4.0)  # the original filled a little before the cancel took
    broker.confirm_after = 0
    out = _change(state, lake, tick, book, cid, limit_price=96.0, sleep=lambda s: None)
    assert out.quantity == pytest.approx(6.0)
