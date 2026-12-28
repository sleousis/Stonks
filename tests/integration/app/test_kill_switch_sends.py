"""The kill switch and a send in flight (finding 164): it waits for the
portfolio's send lock and sweeps again, so an order that left during the
press is cancelled too. A send that outlasts the wait is queued for the
``halt_cancels`` job."""

from __future__ import annotations

import json
import threading
import time

import pytest

from stonks.app.halts import HaltService, KillSwitchRequest
from stonks.execution import cancel
from stonks.execution.brokers.base import BrokerUnavailableError
from stonks.production import send_lock as locks
from stonks.production.halt_cancels import cancel_outcomes
from stonks.production.halts import list_halts
from stonks.store.state import SqliteState
from tests.integration.app.test_halts import _audit, _order_status, _pending_order, make_people
from tests.integration.test_cancel_working_orders import CancellingBroker


@pytest.fixture
def people(settings, services):
    return make_people(settings)


@pytest.fixture
def broker():
    return CancellingBroker()


@pytest.fixture
def live_halts(services, broker) -> HaltService:
    """pf_default trades at a (fake) external broker."""
    return HaltService(
        services.context, brokers=lambda pid: broker if pid == "pf_default" else None
    )


def _sender(settings, broker, client_id, *, hold: float, started: threading.Event):
    """A submit pass that is sending ``client_id``: its pending row is
    written, the broker lists it only once the send ends."""

    def run() -> None:
        with SqliteState(settings.state.path) as state, locks.send_lock(state, "pf_default"):
            started.set()
            threading.Event().wait(hold)
            broker.set(client_id, "pending", 0.0, None)

    return threading.Thread(target=run)


def test_a_send_in_flight_during_the_press_is_cancelled_after_it_ends(
    live_halts, people, broker, settings
):
    _pending_order(settings, "inflight")
    started = threading.Event()
    sender = _sender(settings, broker, "inflight", hold=0.5, started=started)
    sender.start()
    assert started.wait(5)
    live_halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="stop"))
    sender.join()
    assert broker.cancelled == ["inflight"]
    assert _order_status(settings, "inflight") == "cancelled"
    # the Stop and resume page says so too: the second sweep keeps the trail
    with SqliteState(settings.state.path) as state:
        [halt] = list_halts(state)
        [outcome] = cancel_outcomes(state, halt)
    assert (outcome.client_id, outcome.status) == ("inflight", "confirmed")


def test_a_send_that_outlasts_the_wait_is_queued_for_the_retry_job(
    live_halts, people, broker, settings, monkeypatch
):
    monkeypatch.setattr(locks, "KILL_WAIT_SECONDS", 0.2)
    _pending_order(settings, "slow")
    started = threading.Event()
    sender = _sender(settings, broker, "slow", hold=1.0, started=started)
    sender.start()
    assert started.wait(5)
    view = live_halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="stop"))
    sender.join()
    rows = _audit(settings, "kill_switch.cancel_orders")
    assert json.loads(rows[-1]["details_json"])["failed"] == ["slow"]
    assert live_halts.get(people["owner"], view.id).cancels_pending == ["slow"]


def test_a_dead_gateway_still_waits_for_the_send_in_flight(
    services, people, broker, settings, monkeypatch
):
    """The run that sends may reach the gateway while the press cannot: what
    it sent by the end of its send is queued too."""

    def down() -> None:
        raise BrokerUnavailableError("gateway down")

    monkeypatch.setattr(broker, "ensure_ready", down, raising=False)
    halts = HaltService(services.context, brokers=lambda p: broker if p == "pf_default" else None)
    _pending_order(settings, "before")
    started = threading.Event()
    midway: list[dict[str, str]] = []

    def send() -> None:
        with SqliteState(settings.state.path) as state, locks.send_lock(state, "pf_default"):
            started.set()
            threading.Event().wait(0.5)
            # another open console already reads what could not be cancelled
            midway.extend(
                {c.client_id: c.status for c in v.cancels} for v in halts.list(people["owner"])
            )
            _pending_order(settings, "last")

    sender = threading.Thread(target=send)
    sender.start()
    assert started.wait(5)
    view = halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="stop"))
    sender.join()
    assert midway == [{"before": "failed"}]
    assert sorted(view.cancels_pending) == ["before", "last"]
    assert broker.cancelled == []


def test_a_send_that_ends_while_the_press_looks_is_cancelled_too(
    live_halts, people, broker, settings, monkeypatch
):
    """The press reads that nothing is working, and right then the send in
    flight writes its last order and ends."""
    look = cancel.working_order_ids
    late: list[str] = []
    with SqliteState(settings.state.path) as state:
        assert locks._try_take(state, "pf_default", "the submit job", locks.LEASE)

    def looked(state, portfolio_id, **kwargs):
        found = look(state, portfolio_id, **kwargs)
        if portfolio_id == "pf_default" and not late:
            late.append("late")
            _pending_order(settings, "late")
            broker.set("late", "pending", 0.0, None)
            with SqliteState(settings.state.path) as other:
                locks._release(other, "pf_default", "the submit job")
        return found

    monkeypatch.setattr(cancel, "working_order_ids", looked)
    live_halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="stop"))
    assert broker.cancelled == ["late"]
    assert _order_status(settings, "late") == "cancelled"


def test_with_no_send_running_the_press_does_not_wait(live_halts, people, broker, settings):
    _pending_order(settings, "b1")
    broker.set("b1", "pending", 0.0, None)
    started = time.monotonic()
    live_halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="stop"))
    assert time.monotonic() - started < 5
    assert broker.cancelled == ["b1"]


def test_a_book_with_a_send_in_flight_never_delays_the_others(services, people, broker, settings):
    # the first book by id has a send in flight: the second one's order is
    # cancelled before that send ends
    busy, idle = sorted(["pf_default", people["trader_pf"]])
    other = CancellingBroker()
    other.set("idle", "pending", 0.0, None)
    _pending_order(settings, "inflight", portfolio_id=busy)
    _pending_order(settings, "idle", portfolio_id=idle)
    seen: list[list[str]] = []
    started = threading.Event()

    def send() -> None:
        with SqliteState(settings.state.path) as state, locks.send_lock(state, busy):
            started.set()
            deadline = time.monotonic() + 10
            while not other.cancelled and time.monotonic() < deadline:
                time.sleep(0.02)
            seen.append(list(other.cancelled))
            broker.set("inflight", "pending", 0.0, None)

    sender = threading.Thread(target=send)
    sender.start()
    assert started.wait(5)
    HaltService(services.context, brokers={busy: broker, idle: other}.get).engage_kill(
        people["owner"], KillSwitchRequest(scope="global", reason="stop")
    )
    sender.join()
    assert seen == [["idle"]]
    assert broker.cancelled == ["inflight"] and other.cancelled == ["idle"]
