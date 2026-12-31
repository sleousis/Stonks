"""The intraday router: orders through the state machine, fills per event
(roadmap 21.2.3). Hermetic: the simulated intraday broker and
``FakeIbGateway`` behind ``IbkrBroker``."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Self

import pytest

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.backtest.costs import FixedCostModel
from stonks.core.clock import FakeClock
from stonks.core.interval import Interval
from stonks.core.stream import StreamBar, StreamEvent
from stonks.core.types import Fill, Order, Portfolio
from stonks.engine.driver import BarClose, EventDriver
from stonks.engine.order_words import RejectedOrder, notify_engine_reject, refused_words
from stonks.engine.recovery import ledger_portfolio
from stonks.engine.router import (
    ROUTER_PRIORITY,
    IntradayRouter,
    OrderRouter,
    RouteAck,
    as_day_order,
)
from stonks.engine.sim_broker import IntradaySimBroker
from stonks.execution.brokers.base import OrderRejectedError
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.execution.order_state import ReconciliationPendingError, current_state, write_state
from stonks.store.state import SqliteState
from stonks.streaming.base import StreamContext, StreamingSource
from tests.fakes.ib_gateway import FakeIbGateway

M0 = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)
ONE = timedelta(minutes=1)
SETTLE = timedelta(seconds=2)
PF = DEFAULT_PORTFOLIO_ID


def sbar(minute: int, ticker: str = "A.US", open_: float = 10.0, volume: int = 10_000) -> StreamBar:
    ts = M0 + minute * ONE
    return StreamBar(ticker, ts, Interval.MIN_1, open_, open_ + 0.5, open_ - 0.5, open_, volume)


def close_of(seq: int, *bars: StreamBar) -> BarClose:
    return BarClose(at=bars[0].timestamp + ONE, interval=Interval.MIN_1, bars=bars, sequence=seq)


def buy(cid: str = "c1", ticker: str = "A.US", qty: float = 100.0, **kw) -> Order:
    kw.setdefault("decision_price", 10.0)
    return Order(client_id=cid, ticker=ticker, side="buy", quantity=qty, **kw)


def same_day(ticker: str, at: datetime) -> date:
    return at.date()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(M0 + ONE + SETTLE)


def sim_router(
    state: SqliteState, clock: FakeClock, **kw
) -> tuple[IntradayRouter, IntradaySimBroker]:
    broker = IntradaySimBroker(
        Portfolio(cash=1_000_000.0, positions={}), clock=clock, session_key=same_day, **kw
    )
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock)
    router.start()
    return router, broker


def fills(state: SqliteState, cid: str) -> list[dict]:
    return [
        dict(r)
        for r in state.sql(
            "SELECT quantity, price, fee, filled_at, broker_exec_id FROM fills"
            " WHERE order_client_id = ? ORDER BY filled_at",
            [cid],
        )
    ]


def order_row(state: SqliteState, cid: str) -> dict:
    return dict(state.sql("SELECT * FROM orders WHERE client_id = ?", [cid])[0])


# ---- the interface ----------------------------------------------------------------------------


def test_router_satisfies_the_interface_the_step_calls(state, clock):
    router, _ = sim_router(state, clock)
    assert isinstance(router, OrderRouter)


def test_ack_says_whether_the_order_went_out():
    assert RouteAck("c", "A.US", "sent", "submitted").accepted
    assert RouteAck("c", "A.US", "known", "accepted").accepted
    for status in ("rejected", "unknown", "held"):
        assert not RouteAck("c", "A.US", status, None).accepted  # type: ignore[arg-type]


# ---- day orders -------------------------------------------------------------------------------


def test_as_day_order_sets_day_when_none():
    assert as_day_order(buy()).time_in_force == "day"
    assert as_day_order(buy(time_in_force="ioc")).time_in_force == "ioc"


@pytest.mark.parametrize("tif", ["opg", "gtc"])
def test_as_day_order_refuses_orders_that_outlive_the_session(tif):
    kw = {"order_type": "stop", "stop_price": 9.0} if tif == "gtc" else {}
    with pytest.raises(OrderRejectedError, match="intraday"):
        as_day_order(buy(time_in_force=tif, **kw))


# ---- the simulated broker ---------------------------------------------------------------------


def test_route_writes_the_order_submitted_and_fills_on_the_next_bar(state, clock):
    router, _ = sim_router(state, clock)
    (ack,) = router.route([buy()])
    assert (ack.client_id, ack.status, ack.state) == ("c1", "sent", "accepted")
    row = order_row(state, "c1")
    assert (row["state"], row["status"], row["time_in_force"]) == ("accepted", "pending", "day")
    assert row["broker_order_id"] == "sim-1"
    assert row["portfolio_id"] == PF
    assert fills(state, "c1") == []

    clock.set(M0 + 2 * ONE + SETTLE)
    summary = router.on_bar_close(close_of(1, sbar(1, open_=10.2)))
    assert summary.fills_inserted == 1
    (f,) = fills(state, "c1")
    assert (f["quantity"], f["price"]) == (100.0, pytest.approx(10.2))
    assert f["filled_at"].startswith("2026-09-28T13:31:00")
    assert f["broker_exec_id"] == "sim-1.1"
    assert current_state(state, "c1") == "filled"


def test_fee_of_the_cost_model_reaches_the_ledger(state, clock):
    router, _ = sim_router(state, clock, cost_model=FixedCostModel(fee_per_trade=1.25))
    router.route([buy()])
    router.on_bar_close(close_of(1, sbar(1)))
    (f,) = fills(state, "c1")
    assert f["fee"] == pytest.approx(1.25)


def test_participation_cap_books_a_partial_fill_per_bar(state, clock):
    router, _ = sim_router(state, clock)
    router.route([buy(qty=1_500.0)])
    router.on_bar_close(close_of(1, sbar(1, open_=10.0)))
    assert current_state(state, "c1") == "partially_filled"
    router.on_bar_close(close_of(2, sbar(2, open_=11.0)))
    assert current_state(state, "c1") == "filled"
    assert [f["quantity"] for f in fills(state, "c1")] == [1_000.0, 500.0]


def test_rest_of_a_day_order_expires_in_the_next_session(state, clock):
    router, _ = sim_router(state, clock)
    router.route([buy(qty=1_500.0)])
    router.on_bar_close(close_of(1, sbar(1)))
    tomorrow = StreamBar("A.US", M0 + timedelta(days=1), Interval.MIN_1, 10, 10.5, 9.5, 10, 10_000)
    router.on_bar_close(close_of(2, tomorrow))
    assert current_state(state, "c1") == "expired"
    assert order_row(state, "c1")["status"] == "cancelled"


def test_an_order_waiting_for_its_bar_is_accepted(state, clock):
    router, _ = sim_router(state, clock)
    router.route([buy()])
    router.on_bar_close(close_of(1, sbar(1, ticker="B.US")))
    assert current_state(state, "c1") == "accepted"


def test_routing_the_same_client_id_again_is_known_and_sends_nothing(state, clock):
    router, broker = sim_router(state, clock)
    router.route([buy()])
    (ack,) = router.route([buy(qty=500.0)])
    assert (ack.status, ack.state) == ("known", "accepted")
    router.on_bar_close(close_of(1, sbar(1)))
    assert [f["quantity"] for f in fills(state, "c1")] == [100.0]


def test_decision_time_defaults_to_the_clock(state, clock):
    router, _ = sim_router(state, clock)
    router.route([buy()])
    assert order_row(state, "c1")["decided_at"].startswith("2026-09-28T13:31:02")


class RejectingBroker(IntradaySimBroker):
    def place_order(self, order: Order) -> Fill | None:
        raise OrderRejectedError("no such ticker")


class TimeoutBroker(IntradaySimBroker):
    """The first A.US submit reaches the broker but its answer is lost."""

    lost = False

    def place_order(self, order: Order) -> Fill | None:
        if order.ticker == "A.US" and not self.lost:
            self.lost = True
            super().place_order(order)
            raise TimeoutError("no answer")
        return super().place_order(order)


def test_broker_rejection_ends_the_order_rejected(state, clock):
    broker = RejectingBroker(Portfolio(cash=1e6, positions={}), clock=clock, session_key=same_day)
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock)
    router.start()
    (ack,) = router.route([buy()])
    assert (ack.status, ack.state) == ("rejected", "rejected")
    assert ack.reason == 'The reason given was: "no such ticker".'
    assert current_state(state, "c1") == "rejected"


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        (
            "IBKR 201 during place_order: Order rejected - reason:The available funds in DU1234567"
            " are insufficient",
            "The account does not have enough money for this order.",
        ),
        ("IBKR 110 during place_order: The price does not conform", "The price does not fit"),
        ("IBKR 203: The security is not available or allowed for this account", "is not allowed"),
        ("IBKR 201 during place_order: Cannot trade DU1234567 now", 'given was: "Cannot trade'),
        ("", "The broker gave no reason."),
    ],
)
def test_a_refusal_reads_as_a_plain_sentence(raw, why):
    text = refused_words("buy", "A.US", raw)
    assert text.startswith("The broker refused this order to buy A.US. ")
    assert why in text and text.endswith(".")
    assert "IBKR 201" not in text and "DU1234567" not in text


def test_a_rejection_reaches_the_ledger_and_the_owner_in_plain_words(state, clock):
    """REQ-ADV-ROUTER-9."""
    heard: list[RejectedOrder] = []
    broker = RejectingBroker(Portfolio(cash=1e6, positions={}), clock=clock, session_key=same_day)
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock, on_reject=heard.append)
    router.start()
    router.route([buy()])
    reason = order_row(state, "c1")["status_reason"]
    assert reason == 'The reason given was: "no such ticker".'
    alert = f"The broker refused this order to buy A.US. {reason}"
    assert heard == [RejectedOrder("c1", "buy", "A.US", alert)]


def test_a_failing_listener_never_stops_the_router(state, clock):
    def boom(_order):
        raise RuntimeError("push service down")

    broker = RejectingBroker(Portfolio(cash=1e6, positions={}), clock=clock, session_key=same_day)
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock, on_reject=boom)
    router.start()
    assert [a.status for a in router.route([buy(), buy(cid="c2")])] == ["rejected", "rejected"]


def test_a_partial_fill_then_a_broker_cancel_keeps_only_what_filled(state, clock):
    """REQ-ADV-ROUTER-9: the ledger, the book and its P&L count the fill
    once and nothing of the cancelled rest."""
    router, gw = ib_router(state, clock)
    router.route([ib_buy()])
    gw.fill("c1", 4, 200.0, commission=0.5, at=M0 + ONE + timedelta(seconds=1))
    gw.set_status("c1", "Cancelled", "the exchange cancelled it")
    router.on_bar_close(close_of(1, sbar(1, ticker="AAPL.US", open_=210.0)))
    assert current_state(state, "c1") == "cancelled"
    assert order_row(state, "c1")["status_reason"] == (
        "The broker cancelled this order to buy AAPL.US before all of it filled."
    )
    book = ledger_portfolio(state, PF, 10_000.0, None, on=M0.date())
    assert book.positions == {"AAPL.US": 4.0}
    assert book.cash == pytest.approx(10_000.0 - 800.0 - 0.5)
    value = book.cash + 4 * 210.0
    assert value - 10_000.0 == pytest.approx(39.5)


def test_a_late_rejection_at_the_broker_is_heard_once(state, clock):
    heard: list[RejectedOrder] = []
    gw = FakeIbGateway(now=M0)
    broker = IbkrBroker(gw, mode="paper", intraday=True, clock=clock)
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock, on_reject=heard.append)
    router.start()
    router.route([ib_buy()])
    gw.set_status("c1", "Inactive", "rejected after the fact")
    for minute in (1, 2):
        router.on_bar_close(close_of(minute, sbar(minute, ticker="AAPL.US")))
    assert current_state(state, "c1") == "rejected"
    assert [(o.client_id, o.ticker) for o in heard] == [("c1", "AAPL.US")]
    reason = order_row(state, "c1")["status_reason"]
    assert reason == 'The reason given was: "rejected after the fact".'
    assert heard[0].reason == f"The broker refused this order to buy AAPL.US. {reason}"


def test_the_owner_gets_one_alert_per_ticker_and_day_without_amounts(state):
    events = []
    order = RejectedOrder("c1", "buy", "A.US", refused_words("buy", "A.US", "no such ticker"))
    notify_engine_reject(state, PF, order, on=date(2026, 9, 28), publish=events.append)
    (event,) = events
    assert event.category == "order" and event.urgency == "high"
    assert event.dedupe_key == f"engine-rejected:{PF}:2026-09-28:A.US:buy"
    assert event.body == order.reason
    assert event.deep_link == "/help/runbooks?order=c1#refused-order"


def test_an_order_that_outlives_the_session_is_rejected_before_the_broker(state, clock):
    router, broker = sim_router(state, clock)
    (ack,) = router.route([buy(time_in_force="opg")])
    assert ack.status == "rejected"
    assert "intraday" in (ack.reason or "")
    assert broker.get_order_state("c1") is None


def test_no_answer_marks_unknown_and_holds_that_ticker_only(state, clock):
    broker = TimeoutBroker(Portfolio(cash=1e6, positions={}), clock=clock, session_key=same_day)
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock)
    router.start()
    first, other = router.route([buy(), buy(cid="c2", ticker="B.US")])
    assert (first.status, first.state) == ("unknown", "unknown")
    assert other.status == "sent"
    (held,) = router.route([buy(cid="c3")])
    assert (held.status, held.state) == ("held", None)
    assert current_state(state, "c3") is None
    # reconciliation on the next event finds the order at the broker
    router.on_bar_close(close_of(1, sbar(1), sbar(1, ticker="B.US")))
    assert current_state(state, "c1") == "filled"
    (again,) = router.route([buy(cid="c4")])
    assert again.status == "sent"


def test_nothing_is_sent_before_start(state, clock):
    broker = IntradaySimBroker(Portfolio(cash=1e6, positions={}), clock=clock, session_key=same_day)
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock)
    (ack,) = router.route([buy()])
    assert ack.status == "held"
    assert "start" in (ack.reason or "")
    assert not router.ready


def test_start_refuses_while_an_order_stays_unknown(state, clock):
    broker = IntradaySimBroker(Portfolio(cash=1e6, positions={}), clock=clock, session_key=same_day)
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock)
    router.start()
    router.route([buy()])
    write_state(state, "c1", "unknown", reason="lost")
    restarted = IntradayRouter(
        IntradaySimBroker(Portfolio(cash=1e6, positions={}), clock=clock, session_key=same_day),
        state,
        portfolio_id=PF,
        clock=clock,
    )
    with pytest.raises(ReconciliationPendingError):
        restarted.start()
    assert not restarted.ready


# ---- IBKR -------------------------------------------------------------------------------------


def ib_router(state: SqliteState, clock: FakeClock, gw: FakeIbGateway | None = None):
    gw = gw or FakeIbGateway(now=M0)
    broker = IbkrBroker(gw, mode="paper", intraday=True, clock=clock)
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock)
    router.start()
    return router, gw


def ib_buy(cid: str = "c1", **kw) -> Order:
    return buy(cid=cid, ticker="AAPL.US", qty=10.0, decision_price=200.0, **kw)


def test_ibkr_route_sends_a_day_order(state, clock):
    router, gw = ib_router(state, clock)
    (ack,) = router.route([ib_buy()])
    assert (ack.status, ack.state) == ("sent", "accepted")
    _, req = gw.sent[0]
    assert (req.tif, req.order_type, req.outside_rth) == ("DAY", "LMT", False)


def test_ibkr_fills_are_reconciled_on_each_event(state, clock):
    router, gw = ib_router(state, clock)
    router.route([ib_buy()])
    gw.fill("c1", 4, 200.1, commission=0.35, at=M0 + ONE + timedelta(seconds=1))
    router.on_bar_close(close_of(1, sbar(1, ticker="AAPL.US")))
    assert current_state(state, "c1") == "partially_filled"
    gw.fill("c1", 6, 200.2, commission=0.4, at=M0 + 2 * ONE)
    router.on_bar_close(close_of(2, sbar(2, ticker="AAPL.US")))
    assert current_state(state, "c1") == "filled"
    booked = fills(state, "c1")
    assert [(f["quantity"], f["fee"]) for f in booked] == [(4.0, 0.35), (6.0, 0.4)]
    # a repeat of the same event books nothing twice
    assert router.on_bar_close(close_of(3, sbar(3, ticker="AAPL.US"))).fills_inserted == 0


def test_ibkr_day_order_expiring_at_the_close_is_reconciled(state, clock):
    router, gw = ib_router(state, clock)
    router.route([ib_buy()])
    gw.set_status("c1", "Cancelled", "day order expired")
    router.on_bar_close(close_of(1, sbar(1, ticker="AAPL.US")))
    assert current_state(state, "c1") in ("cancelled", "expired")


def test_ibkr_timeout_is_unknown_then_resolved_by_client_id(state, clock):
    router, gw = ib_router(state, clock)
    gw.submit_fault = "timeout_after"
    (ack,) = router.route([ib_buy()])
    assert ack.status == "unknown"
    assert current_state(state, "c1") == "unknown"
    assert router.route([ib_buy(cid="c2")])[0].status == "held"
    router.on_bar_close(close_of(1, sbar(1, ticker="AAPL.US")))
    assert current_state(state, "c1") == "accepted"
    assert gw.sent_count("c1") == 1
    assert router.route([ib_buy(cid="c2")])[0].status == "sent"


# ---- on the event driver ----------------------------------------------------------------------


class ListSource(StreamingSource):
    finite = True

    def __init__(self, events: Sequence[StreamEvent]) -> None:
        self.events = list(events)

    @classmethod
    def from_settings(cls, ctx: StreamContext) -> Self:
        raise NotImplementedError

    def stream(self, tickers: Sequence[str]) -> Iterator[StreamEvent]:
        yield from self.events

    def close(self) -> None:
        pass


def test_on_the_driver_a_decision_on_minute_zero_fills_at_the_open_of_minute_one(state):
    clock = FakeClock(M0)
    broker = IntradaySimBroker(Portfolio(cash=1e6, positions={}), clock=clock, session_key=same_day)
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock)
    router.start()
    driver = EventDriver(ListSource([sbar(m, open_=10.0 + m) for m in range(3)]), clock=clock)
    acks: list[RouteAck] = []

    def step(event: BarClose) -> None:
        if event.sequence == 1:  # the close of minute 0
            acks.extend(router.route([buy(decided_at=clock.now())]))

    driver.register(router, name="router", priority=ROUTER_PRIORITY)
    driver.register(step, name="step")
    assert driver.handler_names() == ["router", "step"]
    driver.run(["A.US"])
    assert acks[0].status == "sent"
    (f,) = fills(state, "c1")
    assert f["price"] == pytest.approx(11.0)  # the open of minute 1
    assert f["filled_at"].startswith("2026-09-28T13:31:00")
    assert driver.stats.total_handler_errors == 0


def test_hold_working_keeps_one_working_order_per_ticker(state, clock) -> None:
    broker = IntradaySimBroker(
        Portfolio(cash=1_000_000.0, positions={}), clock=clock, session_key=same_day
    )
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock, hold_working=True)
    router.start()
    assert [a.status for a in router.route([buy("c1")])] == ["sent"]
    # the next bar decides the same trade again: held while c1 works
    (ack,) = router.route([buy("c2")])
    assert (ack.status, ack.state) == ("held", None)
    assert "working" in (ack.reason or "")
    # both legs of one batch still go out, and another ticker is free
    acks = router.route([buy("c3", ticker="B.US"), buy("c4", ticker="B.US")])
    assert [a.status for a in acks] == ["sent", "sent"]
    # once c1 settles the ticker is free again
    router.on_bar_close(close_of(1, sbar(1)))
    assert current_state(state, "c1") == "filled"
    assert [a.status for a in router.route([buy("c5")])] == ["sent"]


def test_hold_working_ignores_a_stale_row_from_an_earlier_session(state, clock) -> None:
    """A day order cannot work past its session. A row left open from days
    ago (the broker forgot it) must not hold the ticker for ever."""
    from stonks.production.tick import _record_order

    broker = IntradaySimBroker(
        Portfolio(cash=1_000_000.0, positions={}), clock=clock, session_key=same_day
    )
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock, hold_working=True)
    _record_order(state, buy("old"), status="pending", portfolio_id=PF)
    stale = (clock.now() - timedelta(days=3)).isoformat(timespec="seconds")
    state.execute(
        "UPDATE orders SET state = 'accepted', broker_order_id = 'b-9', created_at = ?"
        " WHERE client_id = 'old'",
        [stale],
    )
    router.ready = True  # the stale row is what a failed reconcile leaves behind
    assert [a.status for a in router.route([buy("c1")])] == ["sent"]


# ---- flatten attempts ------------------------------------------------------------------


def cover(cid: str = "2026-09-28:flatten:A.US:cover", limit: float = 9.0, qty: float = 100.0):
    # the engine stores a flatten order without a registry strategy (its
    # owner goes to orders.strategy_owner), so the order carries none here
    return buy(cid, qty=qty, order_type="limit", limit_price=limit, position_effect="close")


def test_the_first_flatten_attempt_keeps_its_day_id(state, clock) -> None:
    router, _ = sim_router(state, clock)
    assert router.flatten_attempt(cover()) == cover()


def test_a_working_flatten_is_cancelled_and_sent_again_at_a_fresh_price(state, clock) -> None:
    """The limit did not fill: the next bar cancels it and sends a fresh
    attempt with its own client id at the new collar."""
    broker = IntradaySimBroker(
        Portfolio(cash=1_000_000.0, positions={}), clock=clock, session_key=same_day
    )
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock, hold_working=True)
    router.start()
    base = cover().client_id
    assert [a.status for a in router.route([cover(limit=9.0)])] == ["sent"]
    assert current_state(state, base) == "accepted"  # still working at the broker

    nxt = router.flatten_attempt(cover(limit=10.3))
    assert nxt is not None
    assert (nxt.client_id, nxt.limit_price, nxt.quantity) == (f"{base}.r2", 10.3, 100.0)
    assert current_state(state, base) == "cancelled"
    (ack,) = router.route([nxt])
    assert ack.status == "sent"
    router.on_bar_close(close_of(1, sbar(1, open_=10.2)))
    assert current_state(state, f"{base}.r2") == "filled"


def test_a_rejected_flatten_is_sent_again_with_the_next_id(state, clock) -> None:
    router, _ = sim_router(state, clock)
    base = cover().client_id
    router.route([cover()])
    write_state(state, base, "rejected", reason="price", clock=clock)
    first = router.flatten_attempt(cover())
    assert first is not None and first.client_id == f"{base}.r2"
    router.route([first])
    write_state(state, first.client_id, "rejected", reason="price", clock=clock)
    second = router.flatten_attempt(cover())
    assert second is not None and second.client_id == f"{base}.r3"


def test_a_flatten_in_an_unknown_state_waits_for_reconciliation(state, clock) -> None:
    from stonks.execution.order_state import mark_unknown

    router, _ = sim_router(state, clock)
    base = cover().client_id
    router.route([cover()])
    mark_unknown(state, base, "no answer", clock=clock)
    assert router.flatten_attempt(cover()) is None


def test_a_partial_fill_shrinks_the_next_flatten_attempt(state, clock) -> None:
    """Shares that filled while the attempt was being cancelled are not
    sent again (the position the step saw did not have them yet)."""
    router, broker = sim_router(state, clock)
    router.route([cover(limit=11.0, qty=1_500.0)])
    original = broker.cancel_order

    def fill_then_cancel(client_id: str) -> bool:  # a fill lands as the cancel goes in
        work = broker._orders[client_id]
        work.filled += 400.0
        work.remaining -= 400.0
        return original(client_id)

    broker.cancel_order = fill_then_cancel  # type: ignore[method-assign]
    nxt = router.flatten_attempt(cover(limit=11.0, qty=1_500.0))
    assert nxt is not None and nxt.quantity == pytest.approx(1_100.0)
