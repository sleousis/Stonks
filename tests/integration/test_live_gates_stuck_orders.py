"""Which orders make a session of a live book not clean: only those the
session should have finished. A stop that rests at the broker and an order
sent for the next open are at work as meant."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.core.clock import FixedClock
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.execution.brokers.ibkr.settings import IbkrOrderSettings
from stonks.production.live.gates import compute_gate_day, record_gate_days
from stonks.production.live.settings import StageGateSettings
from stonks.production.order_kinds import order_routes
from tests.fakes.ib_gateway import FakeIbGateway
from tests.integration import test_live_gates as base

PF = base.PF
#: Tuesday. New York closes at 20:00 UTC, the job runs 75 minutes later.
DAY = date(2026, 9, 29)
GATE = FixedClock(datetime(2026, 9, 29, 21, 15, tzinfo=UTC))


def _working(state, cid, at, *, state_="accepted", **fields):
    status = "partially_filled" if state_ == "partially_filled" else "pending"
    base._order(state, cid, status=status, state_=state_, created_at=at, **fields)


def _gate(state, *, clock=GATE, day=DAY, **kw):
    return compute_gate_day(
        state, PF, day, drift=base.NO_DRIFT, model=base.NO_MODEL, clock=clock, **kw
    )


STOP = {"order_type": "stop", "time_in_force": "gtc", "stop_price": 90.0, "side": "sell"}


@pytest.mark.parametrize("protective", [1, 0], ids=["a protective stop", "a stop of one's own"])
def test_a_resting_stop_leaves_the_session_clean(state, protective):
    base._order(state, "entry", day=DAY)
    base._fill(state, "entry", day=DAY)
    _working(state, "stop", "2026-09-29T14:00:00+00:00", protective=protective, **STOP)
    gate = _gate(state)
    assert gate.stuck_orders == 0
    assert gate.clean and gate.dirty_reasons(StageGateSettings()) == []


def test_a_book_with_a_resting_stop_collects_clean_sessions(state):
    base._promote(state, "broker_paper")
    _working(state, "stop", "2026-09-29T14:00:00+00:00", protective=1, **STOP)
    for i in range(3):
        run = record_gate_days(
            state,
            DAY + timedelta(days=i),
            drift=base.NO_DRIFT,
            model=base.NO_MODEL,
            clock=FixedClock(GATE.now() + timedelta(days=i)),
        )
        assert [g.clean for g in run.recorded] == [True]


def test_an_evening_order_waits_for_its_open(state):
    """Sent 45 minutes after the close, for Wednesday's open."""
    _working(state, "evening", "2026-09-29T20:45:00+00:00")
    assert _gate(state).clean


@pytest.mark.parametrize("state_", ["pending", "accepted", "partially_filled", "unknown"])
def test_an_evening_order_that_misses_its_open_makes_that_session_not_clean(state, state_):
    """Sent on Tuesday evening and still open after Wednesday's close: it
    counts on Wednesday, although it was sent the day before."""
    _working(state, "evening", "2026-09-29T20:45:00+00:00", state_=state_)
    wednesday = _gate(
        state, day=DAY + timedelta(days=1), clock=FixedClock(GATE.now() + timedelta(days=1))
    )
    assert wednesday.stuck_orders == 1 and not wednesday.clean


@pytest.mark.parametrize(
    ("at", "fields"),
    [
        pytest.param("2026-09-29T13:00:00+00:00", {}, id="for this morning's open"),
        pytest.param("2026-09-29T15:00:00+00:00", {"time_in_force": "day"}, id="midday"),
        pytest.param("2026-09-29T15:00:00+00:00", {"ticker": "ABC.NOWHERE"}, id="unknown market"),
        pytest.param(
            "2026-09-29T20:45:00+00:00", {"state_": "unknown"}, id="nobody knows what became of it"
        ),
        pytest.param("2026-09-29T14:00:00+00:00", {**STOP, "state_": "unknown"}, id="a lost stop"),
        pytest.param(
            "2026-09-29T14:00:00+00:00", {**STOP, "state_": "pending"}, id="a stop never sent"
        ),
        pytest.param(
            "2026-09-29T14:00:00+00:00",
            {**STOP, "state_": "pending_cancel"},
            id="a stop whose cancel is not confirmed",
        ),
    ],
)
def test_an_order_the_session_should_have_finished_is_stuck(state, at, fields):
    _working(state, "o", at, **fields)
    gate = _gate(state)
    assert gate.stuck_orders == 1 and not gate.clean


def test_an_order_sent_again_is_judged_by_the_last_time_it_was_sent(state):
    _working(state, "o", "2026-09-29T13:00:00+00:00", sent_at="2026-09-29T20:45:00+00:00")
    assert _gate(state).clean


def test_a_late_run_reads_the_session_as_it_ended(state):
    """The job of Tuesday that runs on Thursday does not hold Tuesday's
    evening order against Tuesday."""
    _working(state, "evening", "2026-09-29T20:45:00+00:00")
    _working(state, "later", "2026-09-30T14:00:00+00:00", time_in_force="day")
    late = FixedClock(GATE.now() + timedelta(days=2))
    assert _gate(state, clock=late).clean


@pytest.mark.parametrize(
    ("configured", "stuck"), [("opg", 0), ("day", 1)], ids=["auction", "day order"]
)
def test_the_broker_says_which_session_a_midday_order_is_for(state, configured, stuck):
    """Interactive Brokers gets an order with no time in force for the next
    opening auction, unless the setting makes it a day order."""
    _working(state, "o", "2026-09-29T15:00:00+00:00")
    routes = order_routes(state, "ibkr", ibkr=IbkrOrderSettings(default_time_in_force=configured))
    assert _gate(state, routes=routes).stuck_orders == stuck


@pytest.mark.parametrize("configured", ["opg", "day"])
@pytest.mark.parametrize(
    ("ticker", "order_type", "algo"),
    [
        ("AAPL.US", "market", None),
        ("AAPL.US", "limit", None),
        ("AAPL.US", "stop", None),
        ("AAPL.US", "stop_limit", None),
        ("AAPL.US", "limit", "vwap"),
        ("AAPL.US:2026-12-18:C:150", "limit", None),
    ],
)
def test_the_route_names_what_the_broker_sends(state, configured, ticker, order_type, algo):
    """The gate asks no broker, so its answer must be the adapter's own."""
    orders = IbkrOrderSettings(default_time_in_force=configured)
    broker = IbkrBroker(FakeIbGateway(), mode="paper", order_settings=orders)
    route = order_routes(state, "ibkr", ibkr=orders)[PF]
    assert route.time_in_force(ticker, order_type, algo) == broker.default_time_in_force(
        ticker, order_type, algo
    )
