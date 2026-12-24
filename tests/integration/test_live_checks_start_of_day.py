"""What the start-of-day check does with the orders it finds at the broker.

An order sent after the close waits for the next open and stays. An order
whose own session has ended is cancelled, and its owner is told. The
exchange calendar decides, never the date: weekends, holidays, half days,
a market that never closes and an exchange in another time zone.
A real state DB, ``FakeIbGateway`` and a small cancelling fake. No network."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.core.clock import FakeClock
from stonks.core.types import Order
from stonks.execution.brokers.base import BrokerError, BrokerUnavailableError
from stonks.execution.order_state import current_state, write_state
from stonks.production.live.checks import list_reports, run_check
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


def working(state, client_id, ticker, placed, *, tif=None):
    """An order the broker works, written the way the trading run does."""
    insert_order(state, client_id, created=placed, tif=tif, ticker=ticker)
    state.execute("UPDATE orders SET state = 'accepted' WHERE client_id = ?", [client_id])


def start_of_day(state, broker, at, sent=None):
    return run_check(
        state,
        broker,
        PF,
        "sod",
        clock=FakeClock(at),
        publish=(sent.append if sent is not None else lambda e: None),
    )


def cancelled_at(state, placed, at, *, ticker="AAPL.US", tif=None) -> bool:
    """Whether the check at ``at`` cancels an order placed at ``placed``."""
    working(state, CID, ticker, placed, tif=tif)
    broker = CancellingBroker(True)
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
    broker = CancellingBroker(True)
    start_of_day(state, broker, TUE_SOD)
    assert broker.asked == [CID]


# ---- the person is told ---------------------------------------------------------------------


def test_a_cancelled_order_alerts_its_owner(state):
    sent: list = []
    working(state, CID, "AAPL.US", MON_MIDDAY, tif="day")
    state.execute("UPDATE orders SET side = 'sell' WHERE client_id = ?", [CID])

    result = start_of_day(state, CancellingBroker(True, {}), TUE_SOD, sent)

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
    assert event.deep_link == f"/orders/{CID}"


def test_old_orders_of_one_check_share_one_alert_and_a_later_one_still_alerts(state):
    sent: list = []
    for i, ticker in enumerate(("AAPL.US", "MSFT.US")):
        working(state, f"old-{i}", ticker, MON_MIDDAY, tif="day")
    broker = CancellingBroker(True)
    start_of_day(state, broker, TUE_SOD, sent)
    [event] = sent
    assert event.title == "Old orders cancelled" and event.deep_link == "/orders"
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
    start_of_day(state, CancellingBroker(True), TUE_SOD, sent)
    [event] = sent
    assert "and 2 more" in event.body and event.body.endswith("if you still want it.")


def test_a_cancel_is_reported_when_the_broker_goes_away_after_it(state):
    """The first cancel went through and the second got no answer. The
    outage report must not swallow either."""
    sent: list = []
    working(state, "old-1", "AAPL.US", MON_MIDDAY, tif="day")
    working(state, "old-2", "MSFT.US", MON_MIDDAY + timedelta(minutes=1), tif="day")

    class GoesAway(CancellingBroker):
        def cancel_order(self, client_id: str) -> bool:
            if self.asked:
                raise BrokerUnavailableError("gateway down")
            return super().cancel_order(client_id)

    result = start_of_day(state, GoesAway(True), TUE_SOD, sent)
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
