"""One way to send an order, checked for every flow that sends one.

The race tests run against all seven flows: the daily run, the submit job
(one ticket and an option combo), a manual order, an algo slice, a
protective stop and the intraday engine. While the order is on its way
another process reconciles the book, and the broker does not list it yet."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest

import tests.integration.test_tick_modes as modes
from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.config import RiskPolicy, Settings
from stonks.core.clock import FakeClock
from stonks.core.types import Order, Portfolio
from stonks.execution.brokers.base import BrokerOrderState, OrderRejectedError
from stonks.execution.order_state import current_state, write_state
from stonks.execution.reconcile import NOT_FOUND_REASON, reconcile_orders
from stonks.execution.send import send_one
from stonks.production import send_lock as locks
from stonks.production.halts import trip_halt
from stonks.store.state import SqliteState
from tests.integration.test_options_live_flow import live_book  # noqa: F401 - fixture
from tests.integration.test_options_live_unknown import gw  # noqa: F401 - fixture
from tests.integration.test_send_lock import held_elsewhere

NOW = datetime(2026, 3, 17, 14, 0, tzinfo=UTC)
PF = "pf_default"


class Broker:
    """Takes orders and keeps them working. ``during`` runs while an order
    is on its way, before the broker lists it."""

    def __init__(self) -> None:
        self.orders: dict[str, BrokerOrderState] = {}
        self.during: Callable[[], None] = lambda: None
        self.answer: Exception | None = None

    def fetch_portfolio(self):
        return Portfolio(cash=50_000.0)

    def get_order_state(self, client_id):
        return self.orders.get(client_id)

    def reconcile(self):
        return []

    def place_order(self, order):
        self.during()
        if self.answer is not None:
            raise self.answer
        self.orders[order.client_id] = BrokerOrderState(
            client_id=order.client_id, broker_order_id=f"b-{len(self.orders)}",
            ticker=order.ticker, side=order.side, status="pending", quantity=order.quantity,
            filled_quantity=0.0, avg_fill_price=None,
        )  # fmt: skip


@dataclass
class Flow:
    """One flow, ready to send its order with ``run``. ``broker`` is asked
    for ``during`` and ``answer`` on the way."""

    state: SqliteState
    portfolio_id: str
    run: Callable[[], Any]
    broker: Broker

    def row(self) -> Any:
        [row] = self.state.sql(
            "SELECT * FROM orders WHERE portfolio_id = ? ORDER BY client_id LIMIT 1",
            [self.portfolio_id],
        )
        return row


def _order(cid: str = "c1", **kw) -> Order:
    base = {"ticker": "AAPL.US", "side": "buy", "quantity": 10.0, "decision_price": 10.0}
    return Order(client_id=cid, portfolio_id=PF, **(base | kw))


def _patched(monkeypatch, cls, method: str) -> Broker:
    """``during`` and ``answer`` in front of a fake broker class's send."""
    hooks, real = Broker(), getattr(cls, method)

    def send(self, order):
        hooks.during()
        if hooks.answer is not None:
            raise hooks.answer
        return real(self, order)

    monkeypatch.setattr(cls, method, send)
    return hooks


# ---- the seven flows ---------------------------------------------------------------


def _slice(request) -> Flow:
    from stonks.production.algo_slices import send_child

    state, broker = request.getfixturevalue("state"), Broker()
    return Flow(state, PF, lambda: send_child(
        state, broker, _order("p.s01"), portfolio_id=PF, clock=FakeClock(NOW)), broker)  # fmt: skip


def _stop(request) -> Flow:
    from stonks.production.live.stops import StopPlan, send_stop_plan

    state, broker = request.getfixturevalue("state"), Broker()
    order = _order("e1:stop", side="sell", order_type="stop", stop_price=9.0,
                   time_in_force="gtc", position_effect="close")  # fmt: skip
    return Flow(state, PF, lambda: send_stop_plan(
        state, broker, StopPlan(place=(order,)), portfolio_id=PF, clock=FakeClock(NOW)), broker)  # fmt: skip


def _engine(request) -> Flow:
    from stonks.engine.router import IntradayRouter

    state, broker = request.getfixturevalue("state"), Broker()
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=FakeClock(NOW))
    router.start()
    return Flow(state, PF, lambda: router.route([_order()]), broker)


def _manual(request) -> Flow:
    from stonks.production.manual import ManualBook, ManualOrder, place_manual_order
    from stonks.production.settings_builder import build_tick_settings

    state, lake = request.getfixturevalue("state"), request.getfixturevalue("lake_trending")
    broker = Broker()
    user = UserRepository(state).create(display_name="a", role=Role.TRADER, actor="t").id
    pid = PortfolioRepository(state).create(Scope(user_id=user, role=Role.TRADER), name="B").id
    order = ManualOrder(portfolio_id=pid, ticker="UP.US", side="buy", quantity=1.0, reason="mine",
                        actor=f"user:{user}")  # fmt: skip
    book = ManualBook(pid, user, RiskPolicy(), 10_000.0, broker=broker)
    tick = build_tick_settings(Settings(), [])
    return Flow(state, pid, lambda: place_manual_order(
        state, lake, order, book, tick, now=NOW), broker)  # fmt: skip


def _world(request) -> modes.World:
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()
    world = modes.World(
        request.getfixturevalue("tmp_path"), request.getfixturevalue("lake_trending")
    )
    request.addfinalizer(world.state.close)
    request.addfinalizer(modes.reset_limiters)
    request.addfinalizer(modes.fake.FAKE_BOOKS.clear)
    return world


def _tick(request) -> Flow:
    from tests.integration.test_tick_tickets import DAY1

    world = _world(request)
    hooks = _patched(request.getfixturevalue("monkeypatch"), modes.fake.FakeTrader, "place_order")
    return Flow(world.state, world.live, lambda: world.tick(DAY1), hooks)


def _ticket(request) -> Flow:
    from tests.integration import test_tick_tickets as tickets
    from tests.integration.test_submit_gate import WINDOWED

    world = _world(request)
    tickets._tick(world, tickets.DAY1, WINDOWED)
    hooks = _patched(request.getfixturevalue("monkeypatch"), modes.fake.FakeTrader, "place_order")
    return Flow(world.state, world.live, lambda: tickets._submit(world, tickets.IN_WINDOW), hooks)


def _combo(request) -> Flow:
    from stonks.accounts.rules import AccountProfile
    from stonks.accounts.rules.profiles import set_profile
    from stonks.execution.brokers.ibkr.broker import IbkrBroker
    from tests.integration.test_options_live_flow import PID, submit
    from tests.integration.test_options_live_unknown import approved, spread

    state, gateway = request.getfixturevalue("live_book"), request.getfixturevalue("gw")
    # a US account needs no key information document to buy an option
    set_profile(state, AccountProfile(PID, "us"), actor="user:usr_owner")
    approved(state, spread("a1", "AAPL.US", 185, 180))
    hooks = _patched(request.getfixturevalue("monkeypatch"), IbkrBroker, "place_combo")
    return Flow(state, PID, lambda: submit(state, gateway), hooks)


FLOWS = {
    "tick": _tick,
    "ticket": _ticket,
    "combo": _combo,
    "manual": _manual,
    "slice": _slice,
    "stop": _stop,
    "engine": _engine,
}


@pytest.fixture(params=list(FLOWS))
def flow(request) -> Flow:
    return FLOWS[request.param](request)


def elsewhere(flow: Flow, call: Callable[[SqliteState], None]) -> Callable[[], None]:
    """``call`` in another thread with its own connection (another process)."""

    def run() -> None:
        failed: list[BaseException] = []

        def body() -> None:
            try:
                with SqliteState(flow.state.path) as other:
                    call(other)
            except BaseException as exc:
                failed.append(exc)

        t = threading.Thread(target=body)
        t.start()
        t.join()
        if failed:
            raise AssertionError(f"the other process failed: {failed[0]!r}")

    return run


# ---- an order on its way -----------------------------------------------------------


def test_a_reconcile_elsewhere_leaves_an_order_on_its_way_alone(flow):
    seen: list[tuple[bool, str]] = []

    def reconcile(other: SqliteState) -> None:
        reconcile_orders(Broker(), other, portfolio_id=flow.portfolio_id)
        [row] = other.sql(
            "SELECT status FROM orders WHERE portfolio_id = ? ORDER BY client_id LIMIT 1",
            [flow.portfolio_id],
        )
        seen.append((locks.sending_elsewhere(other, flow.portfolio_id), row["status"]))

    flow.broker.during = elsewhere(flow, reconcile)
    flow.run()
    assert set(seen) == {(True, "pending")}  # the kill switch waits for it too
    assert flow.row()["state"] in ("submitted", "accepted", "filled")
    assert not locks.sending_elsewhere(flow.state, flow.portfolio_id)


def _call_it_never_arrived(flow: Flow) -> Callable[[], None]:
    def reject(other: SqliteState) -> None:
        for r in other.sql(
            "SELECT client_id FROM orders WHERE portfolio_id = ? AND status = 'pending'",
            [flow.portfolio_id],
        ):
            write_state(other, r["client_id"], "rejected", reason=NOT_FOUND_REASON)

    return elsewhere(flow, reject)


def test_an_order_called_never_arrived_on_its_way_is_followed(flow):
    flow.broker.during = _call_it_never_arrived(flow)
    flow.run()
    row = flow.row()
    assert row["state"] in ("submitted", "accepted", "filled")
    assert row["status_reason"] != NOT_FOUND_REASON


def test_no_answer_for_an_order_called_never_arrived_is_unknown(flow):
    flow.broker.during = _call_it_never_arrived(flow)
    flow.broker.answer = TimeoutError("gateway")
    flow.run()
    assert flow.row()["state"] == "unknown"


def test_a_refusal_keeps_the_brokers_words(flow):
    flow.broker.during = _call_it_never_arrived(flow)
    flow.broker.answer = OrderRejectedError("no margin left")
    flow.run()
    row = flow.row()
    assert (row["status"], row["state"]) == ("rejected", "rejected")
    assert "no margin left" in row["status_reason"]


# ---- the lock and the halts --------------------------------------------------------


@pytest.mark.parametrize("name", ["tick", "manual", "slice", "engine"])
def test_an_order_waits_while_another_send_runs(request, monkeypatch, name):
    from stonks.engine import router
    from stonks.production.manual import ManualOrderBusy

    monkeypatch.setattr(locks, "SEND_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(router, "ROUTE_WAIT_SECONDS", 0.1)
    flow = FLOWS[name](request)
    sent: list[int] = []
    flow.broker.during = lambda: sent.append(1)
    with held_elsewhere(flow.state.path, flow.portfolio_id):
        if name == "manual":
            with pytest.raises(ManualOrderBusy, match="try again"):
                flow.run()
        else:
            out = flow.run()
    assert sent == []
    assert not flow.state.sql("SELECT 1 FROM orders WHERE portfolio_id = ?", [flow.portfolio_id])
    if name == "tick":
        assert out.status == "partial"  # never reads as a clean run
    elif name == "slice":
        assert out is None
    elif name == "engine":
        assert (out[0].status, out[0].state) == ("held", None)


def test_a_protective_stop_goes_out_while_another_send_runs(request, monkeypatch):
    monkeypatch.setattr(locks, "SEND_WAIT_SECONDS", 0.1)
    flow = _stop(request)
    with held_elsewhere(flow.state.path, flow.portfolio_id):
        assert flow.run().placed == ("e1:stop",)
    assert flow.row()["state"] == "accepted"


def test_the_stops_of_one_plan_wait_only_once(state, monkeypatch):
    """Every position is without its stop while the plan waits."""
    from contextlib import contextmanager

    from stonks.production.live.stops import StopPlan, send_stop_plan

    waits: list[float] = []

    @contextmanager
    def busy(_state, _pid, *, wait=0.0, **_):
        waits.append(wait)
        yield False

    monkeypatch.setattr(locks, "send_lock", busy)
    stops = tuple(
        _order(f"e{i}:stop", ticker=f"T{i}.US", side="sell", order_type="stop", stop_price=9.0,
               time_in_force="gtc", position_effect="close")
        for i in range(3)
    )  # fmt: skip
    sync = send_stop_plan(
        state, Broker(), StopPlan(place=stops), portfolio_id=PF, clock=FakeClock(NOW)
    )
    assert sync.placed == tuple(o.client_id for o in stops)
    assert [w for w in waits if w > 0] == [locks.SEND_WAIT_SECONDS]


def test_a_change_cancels_nothing_while_another_send_runs(request, monkeypatch):
    from stonks.production.manual import (
        ManualBook,
        ManualOrder,
        ManualOrderBusy,
        change_manual_order,
        place_manual_order,
    )
    from stonks.production.settings_builder import build_tick_settings

    monkeypatch.setattr(locks, "SEND_WAIT_SECONDS", 0.1)
    flow = _manual(request)
    cancels: list[str] = []
    monkeypatch.setattr(
        flow.broker, "cancel_order", lambda cid: cancels.append(cid) or True, raising=False
    )
    [user] = flow.state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [flow.portfolio_id])
    actor = f"user:{user['owner_id']}"
    lake = request.getfixturevalue("lake_trending")
    book = ManualBook(
        flow.portfolio_id, user["owner_id"], RiskPolicy(), 10_000.0, broker=flow.broker
    )
    tick = build_tick_settings(Settings(), [])
    order = ManualOrder(portfolio_id=flow.portfolio_id, ticker="UP.US", side="buy", quantity=2.0,
                        reason="mine", actor=actor)  # fmt: skip
    first = place_manual_order(flow.state, lake, order, book, tick, now=NOW)
    before = [tuple(r) for r in flow.state.sql("SELECT * FROM orders")]
    with held_elsewhere(flow.state.path, flow.portfolio_id), pytest.raises(ManualOrderBusy):
        change_manual_order(
            flow.state, lake, first.client_id, book, tick,
            actor=actor, reason="less", quantity=1.0, now=NOW,
        )  # fmt: skip
    assert cancels == []
    assert [tuple(r) for r in flow.state.sql("SELECT * FROM orders")] == before


def test_a_close_of_an_intraday_book_goes_out_while_another_send_runs(request, monkeypatch):
    from stonks.engine import router

    monkeypatch.setattr(router, "ROUTE_WAIT_SECONDS", 0.1)
    state, broker = request.getfixturevalue("state"), Broker()
    route = router.IntradayRouter(broker, state, portfolio_id=PF, clock=FakeClock(NOW))
    route.start()
    with held_elsewhere(state.path):
        [ack] = route.route([_order(side="sell", position_effect="close")])
    assert ack.status == "sent"


def _halt(state: SqliteState, halt: str = "all") -> None:
    trip_halt(state, "kill", reason="panic", actor="t", portfolio_id=PF, halt=halt, on=NOW.date())  # type: ignore[arg-type]


def test_a_halt_that_came_while_the_order_waited_holds_it(state):
    broker = Broker()
    _halt(state)
    out = send_one(state, broker, _order(), portfolio_id=PF, halts_on=NOW.date())
    assert out.outcome == "halted" and out.held and "panic" in (out.reason or "")
    assert broker.orders == {} and current_state(state, "c1") is None


def test_a_halt_of_buys_lets_a_close_through(state):
    broker = Broker()
    _halt(state, "buys")
    buy = send_one(state, broker, _order(), portfolio_id=PF, halts_on=NOW.date())
    sell = send_one(state, broker, _order("c2", side="sell"), portfolio_id=PF, halts_on=NOW.date())
    short = _order("c3", side="sell", position_effect="open")
    assert (buy.outcome, sell.outcome) == ("halted", "sent")
    assert send_one(state, broker, short, portfolio_id=PF, halts_on=NOW.date()).held


def test_a_slice_held_by_the_lock_stays_planned(state):
    from stonks.production.algo_slices import send_child

    _halt(state)
    out = send_child(state, Broker(), _order("p.s01"), portfolio_id=PF, clock=FakeClock(NOW))
    assert out is None and current_state(state, "p.s01") is None


# ---- one claim per client id -------------------------------------------------------


def test_the_same_client_id_is_sent_once(state):
    broker = Broker()
    assert send_one(state, broker, _order(), portfolio_id=PF).outcome == "sent"
    broker.orders.clear()
    for resend in ("none", "never_arrived", "ended"):
        again = send_one(state, broker, _order(), portfolio_id=PF, resend=resend)
        assert again.outcome == "known"
    assert broker.orders == {}


@pytest.mark.parametrize(
    ("resend", "reason", "outcome"),
    [
        ("none", NOT_FOUND_REASON, "known"),
        ("never_arrived", NOT_FOUND_REASON, "sent"),
        ("never_arrived", "no margin", "known"),
        ("ended", "no margin", "sent"),
    ],
)
def test_which_earlier_end_may_be_sent_again(state, resend, reason, outcome):
    broker = Broker()
    broker.answer = OrderRejectedError(reason)
    send_one(state, broker, _order(), portfolio_id=PF)
    if reason == NOT_FOUND_REASON:  # as a reconcile writes it, never a broker's words
        state.execute("UPDATE orders SET status_reason = ?", [reason])
    broker.answer = None
    assert send_one(state, broker, _order(), portfolio_id=PF, resend=resend).outcome == outcome


def test_a_brokers_words_never_pass_for_an_order_that_never_arrived(state):
    broker = Broker()
    broker.answer = OrderRejectedError(NOT_FOUND_REASON)
    send_one(state, broker, _order(), portfolio_id=PF)
    broker.answer = None
    again = send_one(state, broker, _order(), portfolio_id=PF, resend="never_arrived")
    assert again.outcome == "known" and broker.orders == {}


@pytest.mark.parametrize("raw", ["IBKR 201 during submit of c1: no deal for DU1234567", "boom"])
def test_a_refusal_is_one_plain_sentence_in_every_flow(flow, raw):
    """REQ-LEAD-BRK-9: no broker code and no account number."""
    flow.broker.answer = OrderRejectedError(raw)
    flow.run()
    row = flow.row()
    assert row["status"] == "rejected"
    assert row["status_reason"].startswith("The reason given was: ")
    assert "201" not in row["status_reason"] and "DU1234567" not in row["status_reason"]


def test_what_a_reconcile_already_saw_at_the_broker_is_kept(state):
    """The broker filled it before it answered the send: the ledger keeps
    the fill and does not go back to submitted."""
    broker = Broker()

    def filled_already() -> None:
        with SqliteState(state.path) as other:
            for to in ("submitted", "filled"):
                write_state(other, "c1", to)

    broker.during = filled_already
    assert send_one(state, broker, _order(), portfolio_id=PF).outcome == "sent"
    assert current_state(state, "c1") == "filled"


def test_what_goes_with_the_row_is_written_with_it_or_not_at_all(state):
    def broken() -> None:
        raise RuntimeError("no such column")

    broker = Broker()
    with pytest.raises(RuntimeError):
        send_one(state, broker, _order(), portfolio_id=PF, on_claim=broken)
    assert broker.orders == {} and current_state(state, "c1") is None
