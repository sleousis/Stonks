"""What the start-of-day check does with the orders it finds at the broker.

An order sent after the close waits for the next open and stays. An order
whose own session has ended is cancelled, and its owner is told. The
exchange calendar decides, never the date: weekends, holidays, half days,
a market that never closes and an exchange in another time zone. While a
halt blocks new buys, a waiting order that opens a position is cancelled
too. A cancel counts as done only when the broker shows it.
A real state DB, ``FakeIbGateway`` and a small cancelling fake. No network."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.core.clock import FakeClock
from stonks.core.types import Order
from stonks.execution.brokers.base import (
    BrokerError,
    BrokerOrderState,
    BrokerUnavailableError,
)
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.execution.brokers.ibkr.settings import IbkrOrderSettings
from stonks.execution.order_state import current_state, write_state
from stonks.notify.events import BODY_MAX
from stonks.production import tick
from stonks.production.halts import active_halts, trip_halt
from stonks.production.live.checks import (
    _NOT_CONFIRMED,
    _TAKEN_BACK_WORDS,
    CANCEL_CONFIRM_SECONDS,
    _name_and_say,
    list_reports,
    run_check,
)
from stonks.scheduling.config import default_jobs
from stonks.scheduling.jobs import build_trigger
from tests.fakes.ib_gateway import AAPL, FakeIbGateway
from tests.integration.test_live_checks import CID, PF, ib_broker, insert_order
from tests.integration.test_live_checks_edges import CancellingBroker


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)  # type: ignore[arg-type]


#: The check before the New York open on Tuesday 2026-09-29.
TUE_SOD = utc(2026, 9, 29, 12, 30)
#: The trading run after Monday's close (20:00 UTC).
MON_TICK = utc(2026, 9, 28, 20, 45)
MON_MIDDAY = utc(2026, 9, 28, 15, 0)


class ConfirmingBroker(CancellingBroker):
    """Shows an order it cancelled as cancelled, and sends an order with no
    time in force the way the IBKR adapter does as shipped."""

    def __init__(self, state, cancel: bool | Exception = True, positions=None) -> None:
        super().__init__(cancel, positions)
        self.state = state
        self.default_time_in_force = IbkrBroker(FakeIbGateway(), mode="paper").default_time_in_force

    def get_order_state(self, client_id: str) -> BrokerOrderState:
        [row] = self.state.sql("SELECT * FROM orders WHERE client_id = ?", [client_id])
        gone = client_id in self.asked and self.cancel is True
        return BrokerOrderState(
            client_id=client_id,
            broker_order_id=f"b-{client_id}",
            ticker=row["ticker"],
            side=row["side"],
            status="cancelled" if gone else "pending",
            quantity=float(row["quantity"]),
            filled_quantity=0.0,
            avg_fill_price=None,
            state="cancelled" if gone else "accepted",
        )


def working(state, client_id, ticker, placed, *, tif=None):
    """An order the broker works, written the way the trading run does."""
    insert_order(state, client_id, created=placed, tif=tif, ticker=ticker)
    state.execute("UPDATE orders SET state = 'accepted' WHERE client_id = ?", [client_id])


def at_gateway(state, broker, client_id, ticker, placed, *, side="buy", **fields):
    """An order sent to the gateway at ``placed`` and recorded as sent."""
    insert_order(state, client_id, created=placed, ticker=ticker, tif=fields.get("time_in_force"))
    marks = {
        "side": side,
        "position_effect": fields.get("position_effect"),
        "order_type": fields.get("order_type", "market"),
    }
    for column, value in marks.items():
        state.execute(f"UPDATE orders SET {column} = ? WHERE client_id = ?", [value, client_id])
    broker.place_order(
        Order(client_id=client_id, ticker=ticker, side=side, quantity=10, decision_price=200.0,
              **fields)
    )  # fmt: skip
    write_state(state, client_id, "submitted")


def no_waiting(_seconds: float) -> None:
    raise AssertionError("the check waited for a cancel")


def checked(state, broker, at, sent=None, *, kind="sod", sleep=no_waiting):
    return run_check(
        state,
        broker,
        PF,
        kind,
        clock=FakeClock(at),
        publish=(sent.append if sent is not None else lambda e: None),
        sleep=sleep,
    )


def start_of_day(state, broker, at, sent=None, **kw):
    return checked(state, broker, at, sent, **kw)


def cancelled_at(state, placed, at, *, ticker="AAPL.US", tif=None) -> bool:
    """Whether the check at ``at`` cancels an order placed at ``placed``."""
    working(state, CID, ticker, placed, tif=tif)
    broker = ConfirmingBroker(state)
    start_of_day(state, broker, at)
    return broker.asked == [CID]


# ---- the orders of the evening run ----------------------------------------------------


@pytest.mark.parametrize("tif", [None, "opg", "day"])
def test_an_order_of_the_evening_run_is_still_there_for_the_open(state, tif):
    """With the shipped settings the run after the close sends at once. Its
    orders, entries and exits, wait at the broker for the next open."""
    sent: list = []
    gw = FakeIbGateway(now=MON_TICK)
    broker = ib_broker(state, gw, now=TUE_SOD)
    insert_order(state, created=MON_TICK, tif=tif)
    broker.place_order(
        Order(
            client_id=CID,
            ticker="AAPL.US",
            side="buy",
            quantity=10,
            decision_price=200.0,
            time_in_force=tif,
        )
    )
    write_state(state, CID, "submitted")

    result = start_of_day(state, broker, TUE_SOD, sent)

    assert gw.cancels == []
    assert current_state(state, CID) not in ("cancelled", "expired", "pending_cancel")
    assert result.status == "clean" and result.report.items == ()
    assert sent == []


def _shipped(name):
    [job] = [j for j in default_jobs() if j.name == name]
    return build_trigger(job.trigger)


@pytest.mark.parametrize(
    "day",
    [
        utc(2026, 9, 28),  # a Monday
        utc(2026, 9, 25),  # a Friday
        utc(2026, 11, 25),  # the day before Thanksgiving
        utc(2026, 11, 27),  # a half day, then a weekend
        utc(2026, 12, 24),  # a half day, then a holiday and a weekend
        utc(2026, 10, 30),  # New York changes its clocks over the weekend
    ],
)
def test_the_shipped_schedule_never_cancels_the_last_runs_orders(state, day):
    run = _shipped("tick").next_fire(day).scheduled_for
    check = _shipped("live_sod_check").next_fire(run).scheduled_for
    assert run.date() == day.date() and check > run
    assert not cancelled_at(state, run, check)


# ---- the exchange calendar decides --------------------------------------------------------


@pytest.mark.parametrize(
    ("placed", "at", "ticker", "tif"),
    [
        pytest.param(MON_TICK, TUE_SOD, "AAPL.US", "day", id="an evening order of a person"),
        pytest.param(utc(2026, 9, 28, 20), TUE_SOD, "AAPL.US", "day", id="at the close itself"),
        pytest.param(
            utc(2026, 9, 27, 9), utc(2026, 9, 28, 12, 30), "AAPL.US", "day", id="on a Sunday"
        ),
        pytest.param(
            utc(2026, 11, 26, 15), utc(2026, 11, 27, 13, 30), "AAPL.US", "day", id="on a holiday"
        ),
        pytest.param(
            utc(2026, 11, 27, 18, 30),
            utc(2026, 11, 30, 13, 30),
            "AAPL.US",
            "day",
            id="after an early close",
        ),
        pytest.param(MON_MIDDAY, TUE_SOD, "AAPL.US", "opg", id="for the auction, sent midday"),
        pytest.param(MON_MIDDAY, TUE_SOD, "AAPL.US", None, id="the broker default is the auction"),
        # Frankfurt closed at 15:30 UTC on Monday and is open during the check
        pytest.param(utc(2026, 9, 28, 16), TUE_SOD, "SAP.XETRA", "day", id="after Frankfurt"),
        # Tuesday's session in Sydney runs from 23:00 UTC on Monday to 05:00
        pytest.param(
            utc(2026, 11, 16, 23, 30),
            utc(2026, 11, 17, 4),
            "BHP.AU",
            "day",
            id="Sydney, the same session on another UTC date",
        ),
        pytest.param(utc(2026, 9, 29, 0, 10), TUE_SOD, "BTC-USD.CC", None, id="crypto, today"),
        pytest.param(MON_TICK, TUE_SOD, "AAPL.US:2026-12-18:C:150", "day", id="an option"),
        pytest.param(utc(2026, 9, 1), TUE_SOD, "AAPL.US", "gtc", id="good till cancelled"),
    ],
)
def test_an_order_whose_session_is_not_over_stays(state, placed, at, ticker, tif):
    assert not cancelled_at(state, placed, at, ticker=ticker, tif=tif)


@pytest.mark.parametrize(
    ("placed", "at", "ticker", "tif"),
    [
        pytest.param(utc(2026, 9, 28, 19, 59), TUE_SOD, "AAPL.US", "day", id="before the close"),
        pytest.param(utc(2026, 9, 28, 13, 10), TUE_SOD, "AAPL.US", "opg", id="Monday's auction"),
        pytest.param(utc(2026, 9, 28, 13, 10), TUE_SOD, "AAPL.US", None, id="Monday's, no tif"),
        pytest.param(
            utc(2026, 9, 25, 15), utc(2026, 9, 28, 12, 30), "AAPL.US", "day", id="Friday's"
        ),
        pytest.param(
            utc(2026, 11, 25, 15),
            utc(2026, 11, 27, 13, 30),
            "AAPL.US",
            "day",
            id="over a holiday",
        ),
        pytest.param(
            utc(2026, 11, 27, 17, 30),
            utc(2026, 11, 30, 13, 30),
            "AAPL.US",
            "day",
            id="before an early close",
        ),
        pytest.param(utc(2026, 9, 28, 14), TUE_SOD, "SAP.XETRA", "day", id="before Frankfurt"),
        # the same UTC date, but Tuesday's session in Sydney ended at 05:00
        pytest.param(
            utc(2026, 11, 17, 4),
            utc(2026, 11, 17, 13, 30),
            "BHP.AU",
            "day",
            id="Sydney, the session ended before the check",
        ),
        # crypto has no open to wait for: a day is a session
        pytest.param(MON_TICK, TUE_SOD, "BTC-USD.CC", None, id="crypto, yesterday"),
        pytest.param(
            utc(2026, 9, 26, 12),
            utc(2026, 9, 28, 12, 30),
            "BTC-USD.CC",
            None,
            id="crypto, Saturday",
        ),
        pytest.param(MON_MIDDAY, TUE_SOD, "AAPL.US:2026-12-18:C:150", "day", id="an option"),
    ],
)
def test_an_order_whose_session_is_over_is_cancelled(state, placed, at, ticker, tif):
    assert cancelled_at(state, placed, at, ticker=ticker, tif=tif)


def test_a_day_stop_with_no_time_in_force_ends_with_its_session(state):
    """The broker sends a stop that names none as a day order, never to
    the auction."""
    working(state, CID, "AAPL.US", MON_MIDDAY)
    state.execute(
        "UPDATE orders SET order_type = 'stop', stop_price = 180 WHERE client_id = ?", [CID]
    )
    broker = ConfirmingBroker(state)
    start_of_day(state, broker, TUE_SOD)
    assert broker.asked == [CID]


# ---- an order sent again --------------------------------------------------------------------


def test_an_order_sent_again_is_for_the_open_after_its_last_send(state, monkeypatch):
    """A run before Tuesday's open sent an exit that was refused. The run
    after the close sent it again under the same client id, for Wednesday.
    Its first record says before the open, its last send does not."""
    order = Order(client_id=CID, ticker="AAPL.US", side="sell", quantity=10)

    def record(at, status, reason=None):
        monkeypatch.setattr(tick, "_iso_now", at.isoformat)
        tick._record_order(state, order, status, reason=reason, portfolio_id=PF)

    morning, evening = utc(2026, 9, 29, 13), utc(2026, 9, 29, 20, 45)
    record(morning, "pending")
    record(morning + timedelta(seconds=2), "rejected", "no quote")
    record(evening, "pending")
    write_state(state, CID, "submitted")

    broker = ConfirmingBroker(state)
    result = start_of_day(state, broker, utc(2026, 9, 30, 12, 30))
    assert broker.asked == [] and result.status == "clean"
    [row] = state.sql("SELECT created_at, sent_at FROM orders WHERE client_id = ?", [CID])
    # the first record stays as it was
    assert tuple(row) == (morning.isoformat(), evening.isoformat())

    # Wednesday's session is over now, so it goes
    result = start_of_day(state, broker, utc(2026, 10, 1, 12, 30))
    assert broker.asked == [CID]
    [item] = result.report.items
    assert item.detail.startswith("placed 2026-09-29: ")


def test_a_refused_send_does_not_move_the_time_of_the_send(state, monkeypatch):
    order = Order(client_id=CID, ticker="AAPL.US", side="buy", quantity=10)
    for at, status in ((MON_MIDDAY, "pending"), (MON_TICK, "rejected")):
        monkeypatch.setattr(tick, "_iso_now", at.isoformat)
        tick._record_order(state, order, status, portfolio_id=PF)
    [row] = state.sql("SELECT status, sent_at FROM orders WHERE client_id = ?", [CID])
    assert tuple(row) == ("rejected", MON_MIDDAY.isoformat())


# ---- the person is told ---------------------------------------------------------------------


def test_a_cancelled_order_alerts_its_owner(state):
    sent: list = []
    working(state, CID, "AAPL.US", MON_MIDDAY, tif="day")
    state.execute("UPDATE orders SET side = 'sell' WHERE client_id = ?", [CID])

    result = start_of_day(state, ConfirmingBroker(state), TUE_SOD, sent)

    assert result.status == "warn" and result.may_submit
    [item] = result.report.items
    assert (item.kind, item.key, item.explained, item.material) == (
        "stale_order", CID, False, False,
    )  # fmt: skip
    assert result.report.explained == ()
    [event] = sent
    assert event.title == "Old order cancelled"
    assert (event.level, event.urgency) == ("warning", "high")
    assert "sell AAPL.US" in event.body and "still hold" in event.body
    assert event.audience.portfolio_id == PF
    assert event.deep_link == f"/help/runbooks?order={CID}#stuck-order"


def test_old_orders_of_one_check_share_one_alert_and_a_later_one_still_alerts(state):
    sent: list = []
    for i, ticker in enumerate(("AAPL.US", "MSFT.US")):
        working(state, f"old-{i}", ticker, MON_MIDDAY, tif="day")
    broker = ConfirmingBroker(state)
    start_of_day(state, broker, TUE_SOD, sent)
    [event] = sent
    assert event.title == "Old orders cancelled"
    assert event.deep_link == "/help/runbooks#stuck-order"
    assert "buy AAPL.US" in event.body and "buy MSFT.US" in event.body

    state.execute("UPDATE orders SET status = 'cancelled', state = 'cancelled'")
    working(state, "old-2", "AAPL.US", MON_MIDDAY, tif="day")
    start_of_day(state, broker, TUE_SOD + timedelta(minutes=5), sent)
    assert len({e.dedupe_key for e in sent}) == len(sent) == 2


def test_an_old_order_that_could_not_be_cancelled_alerts_too(state):
    sent: list = []
    working(state, CID, "AAPL.US", MON_MIDDAY, tif="day")
    result = start_of_day(state, CancellingBroker(BrokerError("order is locked")), TUE_SOD, sent)
    assert result.status == "warn"
    [item] = result.report.items
    assert item.kind == "stale_order" and "order is locked" in item.detail
    [event] = sent
    assert event.title == "Old order still at the broker"
    assert "buy AAPL.US" in event.body and "may still fill" in event.body


def test_nothing_to_cancel_is_never_reported_as_a_cancel(state):
    """The broker says there was nothing to cancel, and the ledger still
    has the order working: nobody may read that as done."""
    sent: list = []
    working(state, CID, "AAPL.US", MON_MIDDAY, tif="day")
    start_of_day(state, CancellingBroker(False), TUE_SOD, sent)
    assert [e.title for e in sent] == ["Old order still at the broker"]


def test_an_old_order_that_filled_first_is_not_called_cancelled(state):
    sent: list = []
    gw = FakeIbGateway(now=MON_MIDDAY)
    broker = ib_broker(state, gw, now=TUE_SOD)
    insert_order(state, created=MON_MIDDAY, tif="day")
    broker.place_order(
        Order(client_id=CID, ticker="AAPL.US", side="buy", quantity=10, decision_price=200.0,
              time_in_force="day")
    )  # fmt: skip
    write_state(state, CID, "submitted")

    def filled_first(client_id):
        gw.fill(client_id, 10, 200.0, commission=1.0)
        gw.set_position(AAPL, 10)
        return False

    broker.cancel_order = filled_first  # type: ignore[method-assign]
    result = start_of_day(state, broker, TUE_SOD, sent)
    assert result.status == "clean", result.report.items
    [item] = result.report.explained
    assert (item.kind, item.broker) == ("stale_order", "filled") and "filled" in item.detail
    assert sent == []


def test_the_alert_of_many_orders_keeps_its_advice(state):
    """A long list of names is cut, never the sentence that says what to do."""
    sent: list = []
    for i in range(7):
        working(state, f"old-{i}", f"LONG{i}.XETRA", MON_MIDDAY - timedelta(hours=1), tif="day")
    start_of_day(state, ConfirmingBroker(state), TUE_SOD, sent)
    [event] = sent
    assert " more: " in event.body and event.body.endswith("if you still want it.")


def test_a_cancel_is_reported_when_the_broker_goes_away_after_it(state):
    """The first cancel went through and the second got no answer. The
    outage report must not swallow either."""
    sent: list = []
    working(state, "old-1", "AAPL.US", MON_MIDDAY, tif="day")
    working(state, "old-2", "MSFT.US", MON_MIDDAY + timedelta(minutes=1), tif="day")

    class GoesAway(ConfirmingBroker):
        def cancel_order(self, client_id: str) -> bool:
            if self.asked:
                raise BrokerUnavailableError("gateway down")
            return super().cancel_order(client_id)

    result = start_of_day(state, GoesAway(state), TUE_SOD, sent)
    assert result.status == "outage" and not result.may_submit
    assert [i.key for i in result.report.items] == ["old-1", "old-2"]
    by_title = {e.title: e.body for e in sent}
    assert set(by_title) == {
        "Broker unreachable at reconciliation",
        "Old order cancelled",
        "Old order still at the broker",
    }
    assert "AAPL.US" in by_title["Old order cancelled"]
    assert "MSFT.US" in by_title["Old order still at the broker"]
    [stored] = list_reports(state)
    assert stored == result.report


def test_a_cancel_alerts_when_the_account_drifted_too(state):
    sent: list = []
    gw = FakeIbGateway(now=MON_MIDDAY)
    broker = ib_broker(state, gw, now=TUE_SOD)
    for cid, ticker in (("held", "AAPL.US"), ("old", "MSFT.US")):
        insert_order(state, cid, created=MON_MIDDAY, tif="day", ticker=ticker)
        broker.place_order(
            Order(client_id=cid, ticker=ticker, side="buy", quantity=10, decision_price=200.0,
                  time_in_force="day")
        )  # fmt: skip
        write_state(state, cid, "submitted")
    gw.fill("held", 10, 200.0, commission=1.0)
    gw.set_position(AAPL, 9)  # one share gone

    result = start_of_day(state, broker, TUE_SOD, sent)
    assert result.status == "drift"
    assert current_state(state, "old") == "cancelled"
    assert sorted(e.title for e in sent) == [
        "Old order cancelled",
        "Trading stopped: broker drift",
    ]


# ---- a cancel is a request until the broker shows it ------------------------------------------


@pytest.fixture
def pending_cancel(state):
    """A Monday day order still working on Tuesday, at a gateway that only
    acknowledges a cancel."""
    gw = FakeIbGateway(now=MON_MIDDAY)
    broker = ib_broker(state, gw, now=TUE_SOD)
    at_gateway(state, broker, CID, "AAPL.US", MON_MIDDAY, time_in_force="day")
    gw.cancel_leaves_pending = True
    return gw, broker


def test_a_cancel_the_broker_only_took_is_never_called_done(state, pending_cancel):
    """The order can still fill, so nobody is told to place it again."""
    _, broker = pending_cancel
    sent, naps = [], []
    result = start_of_day(state, broker, TUE_SOD, sent, sleep=naps.append)

    assert current_state(state, CID) == "pending_cancel"
    assert sum(naps) == pytest.approx(CANCEL_CONFIRM_SECONDS)  # it looked again, for a while
    [item] = result.report.items
    assert item.broker == "pending_cancel" and "may still fill" in item.detail
    assert "so it was cancelled" not in item.detail
    [event] = sent
    assert event.title == "Cancel not confirmed yet"
    assert "may still fill" in event.body and "Wait until it shows as cancelled" in event.body
    assert "again" not in event.body and event.urgency == "high"


def test_a_cancel_that_shows_a_moment_later_is_done(state, pending_cancel):
    gw, broker = pending_cancel
    sent: list = []
    result = start_of_day(
        state, broker, TUE_SOD, sent, sleep=lambda _: gw.set_status(CID, "Cancelled")
    )
    assert current_state(state, CID) == "cancelled"
    [item] = result.report.items
    assert "so it was cancelled" in item.detail
    assert [e.title for e in sent] == ["Old order cancelled"]


def test_a_fill_that_beats_the_cancel_is_booked_and_not_called_cancelled(state, pending_cancel):
    gw, broker = pending_cancel
    sent: list = []
    result = start_of_day(
        state, broker, TUE_SOD, sent, sleep=lambda _: gw.fill(CID, 10, 200.0, commission=1.0)
    )
    assert current_state(state, CID) == "filled"
    assert [r["quantity"] for r in state.sql("SELECT quantity FROM fills")] == [10]
    assert result.report.items == () and sent == []
    [item] = result.report.explained
    assert (item.kind, item.broker) == ("stale_order", "filled")


def test_a_broker_that_goes_away_while_the_cancel_is_open_leaves_it_open(state, pending_cancel):
    gw, broker = pending_cancel
    sent: list = []

    def down(_seconds):
        gw.connected, gw.connect_failures = False, 10**6

    start_of_day(state, broker, TUE_SOD, sent, sleep=down)
    assert [e.title for e in sent] == ["Cancel not confirmed yet"]


# ---- new buys are blocked ----------------------------------------------------------------------


def evening_book(state, *, held=10):
    """The evening run sent a buy and an exit, and a protective stop is
    working. Stonks owns 10 AAPL and the broker holds ``held``."""
    gw = FakeIbGateway(now=MON_TICK)
    broker = ib_broker(state, gw, now=TUE_SOD)
    at_gateway(state, broker, "bought", "AAPL.US", MON_MIDDAY - timedelta(days=3))
    gw.fill("bought", 10, 200.0, commission=1.0)
    gw.set_position(AAPL, held)
    at_gateway(state, broker, "exit", "AAPL.US", MON_TICK, side="sell")
    at_gateway(state, broker, "stop", "AAPL.US", MON_TICK, side="sell", order_type="stop",
               stop_price=150.0, time_in_force="gtc", position_effect="close")  # fmt: skip
    state.execute("UPDATE orders SET protective = 1 WHERE client_id = 'stop'")
    at_gateway(state, broker, "entry", "MSFT.US", MON_TICK)
    return gw, broker


def still_working(state) -> set[str]:
    rows = state.sql("SELECT client_id FROM orders WHERE status = 'pending'")
    return {r["client_id"] for r in rows}


def test_a_waiting_buy_never_fills_under_the_halt_its_check_opened(state):
    """One share is gone, so the check blocks new buys. The buy of the
    evening run waits at the broker and would fill at the open."""
    sent: list = []
    _, broker = evening_book(state, held=9)
    result = start_of_day(state, broker, TUE_SOD, sent)

    assert result.status == "drift" and result.halt_created
    assert current_state(state, "entry") == "cancelled"
    assert still_working(state) == {"exit", "stop"}  # exits and protective stops stay
    [item] = [i for i in result.report.items if i.kind == "stale_order"]
    assert (item.key, item.material) == ("entry", False) and "new buys are blocked" in item.detail
    by_title = {e.title: e.body for e in sent}
    assert set(by_title) == {"Trading stopped: broker drift", "Waiting order cancelled"}
    body = by_title["Waiting order cancelled"]
    assert "buy MSFT.US" in body and "protective stops stay" in body


def test_a_clean_check_leaves_the_waiting_buy(state):
    _, broker = evening_book(state)
    assert start_of_day(state, broker, TUE_SOD).status == "clean"
    assert still_working(state) == {"exit", "stop", "entry"}


@pytest.mark.parametrize("mode", ["buys", "all"])
def test_any_halt_in_force_keeps_a_waiting_buy_from_filling(state, mode):
    """A halt that came after the evening run holds its buys too, as it
    does for a paper book. Exits stay, whatever the halt."""
    sent: list = []
    _, broker = evening_book(state)
    trip_halt(state, "drawdown", reason="down 20%", actor="test", portfolio_id=PF, halt=mode,
              on=TUE_SOD.date())  # fmt: skip
    result = start_of_day(state, broker, TUE_SOD, sent)
    assert result.status == "warn" and still_working(state) == {"exit", "stop"}
    assert [e.title for e in sent] == ["Waiting order cancelled"]
    assert sent[0].deep_link == "/help/runbooks#stop-trading"


def test_a_halt_cancels_a_waiting_short_sale_and_keeps_a_cover(state):
    gw = FakeIbGateway(now=MON_TICK)
    broker = ib_broker(state, gw, now=TUE_SOD)
    at_gateway(state, broker, "cover", "AAPL.US", MON_TICK, position_effect="close")
    at_gateway(state, broker, "short", "MSFT.US", MON_TICK, side="sell")
    state.execute("UPDATE orders SET position_effect = 'open' WHERE client_id = 'short'")
    trip_halt(state, "drawdown", reason="x", actor="test", portfolio_id=PF, on=TUE_SOD.date())
    start_of_day(state, broker, TUE_SOD)
    assert still_working(state) == {"cover"}


@pytest.mark.parametrize("kind", ["adhoc", "submit", "eod"])
def test_every_check_that_opens_the_halt_cancels_the_waiting_buys(state, kind):
    _, broker = evening_book(state, held=9)
    result = checked(state, broker, TUE_SOD, kind=kind)
    assert result.halt_created and still_working(state) == {"exit", "stop"}


def test_a_check_by_hand_under_an_old_halt_cancels_nothing(state):
    """Only the start of day looks again: a check by hand reads."""
    _, broker = evening_book(state)
    trip_halt(state, "drawdown", reason="x", actor="test", portfolio_id=PF, on=TUE_SOD.date())
    checked(state, broker, TUE_SOD, kind="adhoc")
    assert "entry" in still_working(state)


def test_a_waiting_buy_that_cannot_be_cancelled_is_never_silent(state):
    """The broker stops answering after the first cancel. The owner hears
    that the other buy is still there, and the halt is open."""
    sent: list = []
    gw, broker = evening_book(state, held=9)
    at_gateway(state, broker, "entry-2", "MSFT.US", MON_TICK + timedelta(seconds=1))
    cancel = broker.cancel_order

    def once(client_id):
        if client_id == "entry-2":
            raise BrokerUnavailableError("gateway down")
        return cancel(client_id)

    broker.cancel_order = once  # type: ignore[method-assign]
    result = start_of_day(state, broker, TUE_SOD, sent)
    assert result.status == "drift"
    assert active_halts(state, TUE_SOD.date(), portfolio_id=PF)
    assert {e.title for e in sent} == {
        "Trading stopped: broker drift",
        "Waiting order cancelled",
        "Waiting order still at the broker",
    }
    details = {i.key: i.detail for i in result.report.items}
    assert "gateway down" in details["entry-2"]
    [stored] = list_reports(state)
    assert stored == result.report


def test_an_outage_says_that_waiting_orders_may_still_fill(state):
    sent: list = []
    gw, broker = evening_book(state)
    gw.connected, gw.connect_failures = False, 10**6
    assert start_of_day(state, broker, TUE_SOD, sent).status == "outage"
    assert "already wait at the broker may still fill" in sent[0].body


# ---- the end of the day --------------------------------------------------------------------------

#: The check after the New York close on Tuesday (20:00 UTC).
TUE_EOD = utc(2026, 9, 29, 20, 15)


def stuck_at(state, at, placed, ticker="AAPL.US", **fields) -> list[str]:
    """What the end-of-day check at ``at`` calls stuck."""
    working(state, CID, ticker, placed)
    for column, value in fields.items():
        state.execute(f"UPDATE orders SET {column} = ? WHERE client_id = ?", [value, CID])
    result = checked(state, ConfirmingBroker(state), at, kind="eod")
    return [i.key for i in result.report.items if i.kind == "stuck_order"]


def test_an_evening_order_that_misses_its_open_is_stuck_that_same_day(state):
    """Kept for Tuesday's open and still working after Tuesday's close: the
    owner hears it on Tuesday, not at the check of the next morning."""
    sent: list = []
    gw = FakeIbGateway(now=MON_TICK)
    broker = ib_broker(state, gw, now=TUE_EOD)
    at_gateway(state, broker, CID, "AAPL.US", MON_TICK)
    assert start_of_day(state, broker, TUE_SOD).status == "clean"
    result = checked(state, broker, TUE_EOD, sent, kind="eod")
    assert [(i.kind, i.key) for i in result.report.items] == [("stuck_order", CID)]
    [event] = sent
    assert (event.title, event.urgency) == ("Stuck order at the close", "high")


@pytest.mark.parametrize(
    ("placed", "ticker", "fields"),
    [
        pytest.param(utc(2026, 9, 29, 13), "AAPL.US", {}, id="for this morning's auction"),
        pytest.param(utc(2026, 9, 29, 15), "AAPL.US", {"time_in_force": "day"}, id="midday"),
        pytest.param(utc(2026, 9, 29, 15), "AAPL.US", {"order_type": "stop"}, id="a day stop"),
        pytest.param(utc(2026, 9, 29, 15), "AAPL.US", {"exec_algo": "vwap"}, id="an algo"),
        pytest.param(utc(2026, 9, 29, 15), "AAPL.US:2026-12-18:C:150", {}, id="an option"),
        pytest.param(utc(2026, 9, 29, 15), "ABC.NOWHERE", {}, id="a market nobody knows"),
    ],
)
def test_an_order_left_after_its_session_is_stuck(state, placed, ticker, fields):
    assert stuck_at(state, TUE_EOD, placed, ticker, **fields) == [CID]


@pytest.mark.parametrize(
    ("placed", "ticker", "fields"),
    [
        pytest.param(utc(2026, 9, 29, 20, 5), "AAPL.US", {}, id="for the next open"),
        pytest.param(utc(2026, 9, 29, 16), "SAP.XETRA", {}, id="after Frankfurt closed"),
        pytest.param(
            utc(2026, 9, 29, 15),
            "AAPL.US",
            {"order_type": "stop", "time_in_force": "gtc"},
            id="a stop that works until it is hit",
        ),
    ],
)
def test_an_order_whose_session_is_to_come_is_not_stuck(state, placed, ticker, fields):
    assert stuck_at(state, TUE_EOD, placed, ticker, **fields) == []


def test_the_configured_default_says_which_session_an_order_is_for(state):
    """With ``default_time_in_force = "day"`` a midday order is for the day
    it was sent, not for the next auction."""
    gw = FakeIbGateway(now=MON_MIDDAY)
    broker = ib_broker(state, gw, now=TUE_SOD)
    broker.order_settings = IbkrOrderSettings(default_time_in_force="day")
    at_gateway(state, broker, CID, "AAPL.US", MON_MIDDAY)
    start_of_day(state, broker, TUE_SOD)
    assert current_state(state, CID) == "cancelled"


@pytest.mark.parametrize(("why", "outcome"), [*_TAKEN_BACK_WORDS, ("old", "requested")])
def test_no_alert_loses_its_advice_to_long_names(why, outcome):
    *_, words = _TAKEN_BACK_WORDS.get((why, outcome), _NOT_CONFIRMED)
    names = [f"sell GOOGL.US:2026-12-18:C:1{i}7.5" for i in range(9)]
    body = _name_and_say(names, words)
    assert len(body) <= BODY_MAX and body.endswith(words)
    assert body.startswith(names[0]) and "more: " in body


# ---- a market no calendar knows --------------------------------------------------------------


def test_an_order_no_calendar_can_place_is_left_and_the_owner_is_told(state):
    """Cancelling could drop an exit meant for this open, so the order
    stays, and the owner hears that the check could not tell."""
    sent: list = []
    working(state, CID, "ABC.NOWHERE", MON_MIDDAY, tif="day")
    broker = CancellingBroker(True)
    result = start_of_day(state, broker, TUE_SOD, sent)
    assert broker.asked == [] and result.status == "warn"
    [item] = result.report.items
    assert item.kind == "stale_order" and "trading hours" in item.detail
    assert [e.title for e in sent] == ["Old order still at the broker"]


def test_an_order_of_today_on_an_unknown_market_is_not_worth_an_alert(state):
    sent: list = []
    working(state, CID, "ABC.NOWHERE", TUE_SOD - timedelta(minutes=5), tif="day")
    result = start_of_day(state, CancellingBroker(True), TUE_SOD, sent)
    assert result.status == "clean" and sent == []
