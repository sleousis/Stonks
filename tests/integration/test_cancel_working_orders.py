"""execution.cancel: the kill switch cancels orders still working at an
external broker, through the broker interface, and books the outcome by
reconciling each order (TO-08)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from stonks.execution.brokers.base import BrokerUnavailableError, OrderCanceller
from stonks.execution.cancel import (
    CANCEL_REASON,
    CancelSummary,
    cancel_working_orders,
    sweep_after_sends,
)
from tests.integration.test_reconcile import (
    FakeStateBroker,
    fills_for,
    insert_order,
    order_row,
)


class CancellingBroker(FakeStateBroker):
    """A broker with an order book that can cancel working orders."""

    def __init__(self) -> None:
        super().__init__()
        self.cancelled: list[str] = []
        self.cancel_errors: set[str] = set()

    def cancel_order(self, client_id: str) -> bool:
        if client_id in self.cancel_errors:
            raise RuntimeError("broker down")
        order = self.book.get(client_id)
        if order is None or order.status not in ("pending", "partially_filled"):
            return False
        self.cancelled.append(client_id)
        self.book[client_id] = replace(order, status="cancelled")
        return True


def _pf_default(state) -> None:
    state.execute("UPDATE orders SET portfolio_id = 'pf_default'")


def test_the_capability_is_detected():
    assert isinstance(CancellingBroker(), OrderCanceller)
    assert not isinstance(FakeStateBroker(), OrderCanceller)


def test_every_working_order_is_cancelled_and_booked(state):
    broker = CancellingBroker()
    insert_order(state, "buy1", side="buy")
    insert_order(state, "sell1", side="sell")
    insert_order(state, "done", status="filled")
    _pf_default(state)
    broker.set("buy1", "pending", 0.0, None)
    broker.set("sell1", "partially_filled", 4.0, 100.0, side="sell")
    broker.set("done", "filled", 10.0, 100.0)

    summary = cancel_working_orders(broker, state, portfolio_id="pf_default")

    assert sorted(summary.cancelled) == ["buy1", "sell1"]
    assert broker.cancelled == ["buy1", "sell1"]
    assert order_row(state, "buy1")["status"] == "cancelled"
    assert order_row(state, "buy1")["status_reason"] == CANCEL_REASON
    # the partial fill made before the cancel is booked, once
    assert order_row(state, "sell1")["status"] == "cancelled"
    assert [f["quantity"] for f in fills_for(state, "sell1")] == pytest.approx([4.0])
    assert order_row(state, "done")["status"] == "filled"


def test_flatten_cancels_only_working_buys(state):
    broker = CancellingBroker()
    insert_order(state, "buy1", side="buy")
    insert_order(state, "sell1", side="sell")
    _pf_default(state)
    broker.set("buy1", "pending", 0.0, None)
    broker.set("sell1", "pending", 0.0, None, side="sell")

    summary = cancel_working_orders(broker, state, portfolio_id="pf_default", sides=("buy",))

    assert summary.cancelled == ("buy1",)
    assert order_row(state, "sell1")["status"] == "pending"


def test_be12_reduce_only_cancels_short_sales_and_keeps_covers(state):
    broker = CancellingBroker()
    insert_order(state, "short1", side="sell")
    insert_order(state, "cover1", side="buy")
    insert_order(state, "sell1", side="sell")
    insert_order(state, "buy1", side="buy")  # no effect recorded: a buy opens
    _pf_default(state)
    state.execute("UPDATE orders SET position_effect = 'open' WHERE client_id = 'short1'")
    state.execute("UPDATE orders SET position_effect = 'close' WHERE client_id = 'cover1'")
    for cid, side in [("short1", "sell"), ("cover1", "buy"), ("sell1", "sell"), ("buy1", "buy")]:
        broker.set(cid, "pending", 0.0, None, side=side)

    summary = cancel_working_orders(broker, state, portfolio_id="pf_default", openings_only=True)

    assert sorted(summary.cancelled) == ["buy1", "short1"]
    assert order_row(state, "cover1")["status"] == "pending"
    assert order_row(state, "sell1")["status"] == "pending"


def test_other_portfolios_orders_are_left_alone(state):
    broker = CancellingBroker()
    insert_order(state, "mine")
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
        " VALUES ('pf_other', 'usr_owner', 'Other', 'simulated', 'x')"
    )
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
        " created_at, updated_at, portfolio_id)"
        " VALUES ('theirs', 'AAPL.US', 'buy', 10, 'market', 'pending', 'x', 'x', 'pf_other')"
    )
    broker.set("mine", "pending", 0.0, None)
    broker.set("theirs", "pending", 0.0, None)

    cancel_working_orders(broker, state, portfolio_id="pf_default")

    assert broker.cancelled == ["mine"]


def test_one_failed_cancel_does_not_stop_the_rest(state):
    broker = CancellingBroker()
    insert_order(state, "a")
    insert_order(state, "b")
    _pf_default(state)
    broker.set("a", "pending", 0.0, None)
    broker.set("b", "pending", 0.0, None)
    broker.cancel_errors.add("a")

    summary = cancel_working_orders(broker, state, portfolio_id="pf_default")

    assert summary.failed == ("a",) and summary.cancelled == ("b",)
    assert order_row(state, "a")["status"] == "pending"


def test_an_order_that_filled_before_the_cancel_is_booked_as_filled(state):
    broker = CancellingBroker()
    insert_order(state, "late")
    _pf_default(state)
    broker.set("late", "filled", 10.0, 100.0)

    summary = cancel_working_orders(broker, state, portfolio_id="pf_default")

    assert summary.cancelled == () and summary.not_cancelled == ("late",)
    assert order_row(state, "late")["status"] == "filled"
    assert len(fills_for(state, "late")) == 1


def test_a_broker_that_cannot_cancel_is_reported(state):
    insert_order(state, "a")
    _pf_default(state)
    summary = cancel_working_orders(FakeStateBroker(), state, portfolio_id="pf_default")
    assert summary.unsupported and summary.cancelled == ()
    assert order_row(state, "a")["status"] == "pending"


def test_a_split_adjusted_partial_fill_gets_no_fake_delta_at_reconcile(state):
    """A working order 4/10 filled before a 2:1 split: the ledger is moved
    to post-split shares (order 20, booked fill 8 at half the price), as the
    broker does, so the next reconcile books no phantom 4 shares."""
    from datetime import date

    from stonks.core.corporate_actions import Split
    from stonks.execution.reconcile import reconcile_orders
    from stonks.production.corporate_actions import adjust_orders_for_splits

    broker = CancellingBroker()
    insert_order(state, "2026-03-17:x:AAPL.US:buy", qty=10.0)
    _pf_default(state)
    broker.set("2026-03-17:x:AAPL.US:buy", "partially_filled", 4.0, 100.0)
    reconcile_orders(broker, state)
    assert [f["quantity"] for f in fills_for(state, "2026-03-17:x:AAPL.US:buy")] == [4.0]

    split = Split("AAPL.US", date(2026, 3, 18), 2.0)
    adjust_orders_for_splits(state, ["2026-03-17:x:AAPL.US:buy"], [split], now="now")
    broker.set("2026-03-17:x:AAPL.US:buy", "partially_filled", 8.0, 50.0, qty=20.0)
    summary = reconcile_orders(broker, state)

    assert summary.fills_inserted == 0
    [fill] = fills_for(state, "2026-03-17:x:AAPL.US:buy")
    assert (fill["quantity"], fill["price"]) == (8.0, 50.0)
    assert order_row(state, "2026-03-17:x:AAPL.US:buy")["quantity"] == 20.0


def test_a_split_moves_the_stored_arrival_quote_with_the_shares(state):
    """REQ-EXEC-TCA-3: post-split fills are judged on a post-split quote."""
    from datetime import date

    from stonks.core.corporate_actions import Split
    from stonks.production.corporate_actions import adjust_orders_for_splits

    cid = "2026-03-17:x:AAPL.US:buy"
    insert_order(state, cid, qty=10.0)
    state.execute("UPDATE orders SET arrival_bid = 99, arrival_ask = 101")
    split = Split("AAPL.US", date(2026, 3, 18), 2.0)
    adjust_orders_for_splits(state, [cid], [split], now="now")
    row = order_row(state, cid)
    assert (row["arrival_bid"], row["arrival_ask"]) == (49.5, 50.5)


class GlobalCancellingBroker(CancellingBroker):
    """Single cancels can fail (another client owns the order), but a
    global cancel reaches every working order (roadmap 19.17)."""

    def __init__(self, *, global_fails: bool = False) -> None:
        super().__init__()
        self.global_cancels = 0
        self.global_fails = global_fails

    def cancel_all(self) -> int:
        if self.global_fails:
            raise RuntimeError("gateway down")
        self.global_cancels += 1
        working = [c for c, o in self.book.items() if o.status in ("pending", "partially_filled")]
        for client_id in working:
            self.book[client_id] = replace(self.book[client_id], status="cancelled")
        return len(working)


def test_the_global_fallback_cancels_what_single_cancels_could_not(state):
    broker = GlobalCancellingBroker()
    broker.cancel_errors = {"b1"}
    insert_order(state, "b1")
    insert_order(state, "b2")
    _pf_default(state)
    broker.set("b1", "pending", 0.0, None)
    broker.set("b2", "pending", 0.0, None)

    summary = cancel_working_orders(broker, state, portfolio_id="pf_default", global_fallback=True)

    assert broker.global_cancels == 1
    assert sorted(summary.cancelled) == ["b1", "b2"] and summary.failed == ()
    assert order_row(state, "b1")["status"] == "cancelled"
    assert order_row(state, "b1")["status_reason"] == CANCEL_REASON


def test_no_global_cancel_without_the_fallback_or_failures(state):
    broker = GlobalCancellingBroker()
    broker.cancel_errors = {"b1"}
    insert_order(state, "b1")
    _pf_default(state)
    broker.set("b1", "pending", 0.0, None)
    summary = cancel_working_orders(broker, state, portfolio_id="pf_default")
    assert summary.failed == ("b1",) and broker.global_cancels == 0
    broker.cancel_errors = set()
    cancel_working_orders(broker, state, portfolio_id="pf_default", global_fallback=True)
    assert broker.global_cancels == 0


def test_a_failed_global_cancel_leaves_the_rows_failed(state):
    broker = GlobalCancellingBroker(global_fails=True)
    broker.cancel_errors = {"b1"}
    insert_order(state, "b1")
    _pf_default(state)
    broker.set("b1", "pending", 0.0, None)
    summary = cancel_working_orders(broker, state, portfolio_id="pf_default", global_fallback=True)
    assert summary.failed == ("b1",)
    assert order_row(state, "b1")["status"] == "pending"


# ---- nothing left working goes unsaid ----------------------------------------------


@pytest.mark.parametrize("listed", [False, True])
def test_an_order_left_working_after_nothing_to_cancel_is_reported(state, listed):
    """The broker does not list the order yet (its submit timed out), or it
    refuses the cancel while the order still works."""
    broker = CancellingBroker()
    insert_order(state, "a")
    _pf_default(state)
    if listed:
        broker.set("a", "pending", 0.0, None)
        broker.cancel_order = lambda _cid: False  # type: ignore[method-assign]
    summary = cancel_working_orders(broker, state, portfolio_id="pf_default")
    assert (summary.cancelled, summary.not_cancelled, summary.failed) == ((), (), ("a",))
    assert order_row(state, "a")["status"] == "pending"


def test_an_unlisted_order_alone_never_cancels_everything(state):
    """The global cancel also hits orders placed by hand, so only a cancel
    that failed asks for it. It then covers the unlisted order too."""
    broker = GlobalCancellingBroker()
    insert_order(state, "unlisted")
    _pf_default(state)
    summary = cancel_working_orders(broker, state, portfolio_id="pf_default", global_fallback=True)
    assert summary.failed == ("unlisted",) and broker.global_cancels == 0

    insert_order(state, "b1")
    _pf_default(state)
    broker.set("b1", "pending", 0.0, None)
    broker.cancel_errors = {"b1"}
    summary = cancel_working_orders(broker, state, portfolio_id="pf_default", global_fallback=True)
    assert broker.global_cancels == 1
    assert (summary.cancelled, summary.failed) == (("b1",), ("unlisted",))


class SilentBroker(CancellingBroker):
    """Does not answer for the orders in ``silent``."""

    def __init__(self, silent: set[str]) -> None:
        super().__init__()
        self.silent = silent
        self.asked: list[str] = []

    def cancel_order(self, client_id: str) -> bool:
        self.asked.append(client_id)
        if client_id in self.silent:
            raise BrokerUnavailableError("no answer in time")
        return super().cancel_order(client_id)


def _five(state, broker) -> list[str]:
    ids = [f"o{n}" for n in range(5)]
    for client_id in ids:
        insert_order(state, client_id)
        broker.set(client_id, "pending", 0.0, None)
    _pf_default(state)
    return ids


def test_a_broker_that_stopped_answering_is_not_asked_about_every_order(state):
    broker = SilentBroker({f"o{n}" for n in range(1, 5)})
    ids = _five(state, broker)
    results: dict[str, str] = {}
    first = cancel_working_orders(
        broker, state, portfolio_id="pf_default", on_result=results.__setitem__
    )
    assert broker.asked == ["o0", "o1", "o2"]
    # the orders it was not asked about have their result too, at once
    assert results == {"o0": "cancelled", **dict.fromkeys(ids[1:], "failed")}
    assert first.unreachable and first.cancelled == ("o0",)
    assert list(first.failed) == ids[1:]
    # the second sweep of the press does not start over
    again = sweep_after_sends(broker, state, first, portfolio_id="pf_default")
    assert broker.asked == ["o0", "o1", "o2"]
    assert again.cancelled == ("o0",) and list(again.failed) == ids[1:]


def test_one_answer_that_did_not_come_does_not_hold_back_the_rest(state):
    broker = SilentBroker({"o1", "o3"})
    _five(state, broker)
    summary = cancel_working_orders(broker, state, portfolio_id="pf_default")
    assert broker.asked == ["o0", "o1", "o2", "o3", "o4"]
    assert not summary.unreachable
    assert summary.cancelled == ("o0", "o2", "o4") and summary.failed == ("o1", "o3")


def test_the_second_sweep_keeps_an_accepted_cancel_that_is_not_done_yet(state):
    """The broker took the cancel and still lists the order. Asked again it
    has nothing more to cancel, which is no failure."""
    broker = CancellingBroker()
    insert_order(state, "a")
    _pf_default(state)
    broker.set("a", "pending", 0.0, None)
    insert_order(state, "b")
    _pf_default(state)
    broker.set("b", "filled", 10.0, 100.0)
    first = CancelSummary(cancelled=("a",))
    broker.cancel_order = lambda _cid: False  # type: ignore[method-assign]
    results: dict[str, str] = {}
    summary = sweep_after_sends(
        broker, state, first, portfolio_id="pf_default", on_result=results.__setitem__
    )
    assert summary.cancelled == ("a",) and summary.failed == ()
    assert summary.not_cancelled == ("b",)
    assert results == {"a": "cancelled", "b": "gone"}
