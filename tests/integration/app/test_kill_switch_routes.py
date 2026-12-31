"""One trader's kill switch reaches every route they connected in time
(REQ-LEAD-BRK-8, P40).

Each portfolio's broker is opened and its working orders cancelled on its
own worker, so a route that does not answer never holds the others back.
After the time limit the silent route's working orders are queued for the
``halt_cancels`` job (REQ-EXEC-HALT-10), and the halt stands either way.
"""

from __future__ import annotations

import json
import threading
import time

import pytest

from stonks.accounts.portfolios import PortfolioRepository
from stonks.app.halts import HaltService, KillSwitchRequest
from stonks.store.state import SqliteState
from tests.integration.app.test_halts import _audit, _order_status, _pending_order, make_people
from tests.integration.test_cancel_working_orders import CancellingBroker

LIMIT = 0.6


class SilentBroker(CancellingBroker):
    """A route that takes the call and never answers until released."""

    def __init__(self) -> None:
        super().__init__()
        self.release = threading.Event()
        self.called = threading.Event()

    def cancel_order(self, client_id: str) -> bool:
        self.called.set()
        self.release.wait(10)
        return super().cancel_order(client_id)


@pytest.fixture
def people(settings, services):
    return make_people(settings)


def _books(settings, trader, names):
    with SqliteState(settings.state.path) as state:
        repo = PortfolioRepository(state)
        return [repo.create(trader, name=n).id for n in names]


def test_the_kill_switch_reaches_every_route_in_time_when_one_is_silent(services, people, settings):
    trader = people["trader"]
    pids = [people["trader_pf"], *_books(settings, trader, ["B", "C", "D"])]
    routes = {pid: CancellingBroker() for pid in pids[:3]}
    silent = SilentBroker()
    routes[pids[3]] = silent
    for i, pid in enumerate(pids):
        _pending_order(settings, f"o{i}", portfolio_id=pid)
        routes[pid].set(f"o{i}", "pending", 0.0, None)

    halts = HaltService(services.context, brokers=routes.get, route_seconds=LIMIT)
    started = time.monotonic()
    try:
        view = halts.engage_kill(trader, KillSwitchRequest(scope="user", reason="stop all"))
        took = time.monotonic() - started
    finally:
        silent.release.set()

    assert silent.called.is_set()
    assert took < LIMIT + 1.0
    assert view.active
    for i in range(3):
        assert _order_status(settings, f"o{i}") == "cancelled"
    # the silent route's order waits for the retry job, named on the halt
    assert view.cancels_pending == ["o3"]
    rows = {
        r["portfolio_id"]: json.loads(r["details_json"])
        for r in _audit(settings, "kill_switch.cancel_orders")
    }
    assert rows[pids[3]]["failed"] == ["o3"]
    assert all(rows[pid]["cancelled"] == [f"o{i}"] for i, pid in enumerate(pids[:3]))


def test_routes_are_cancelled_side_by_side(services, people, settings):
    """Three slow routes take about as long as one, not three times as long."""
    trader = people["trader"]
    pids = [people["trader_pf"], *_books(settings, trader, ["B", "C"])]

    class SlowBroker(CancellingBroker):
        def cancel_order(self, client_id: str) -> bool:
            time.sleep(0.4)
            return super().cancel_order(client_id)

    routes = {pid: SlowBroker() for pid in pids}
    for i, pid in enumerate(pids):
        _pending_order(settings, f"s{i}", portfolio_id=pid)
        routes[pid].set(f"s{i}", "pending", 0.0, None)
    halts = HaltService(services.context, brokers=routes.get, route_seconds=5.0)
    started = time.monotonic()
    view = halts.engage_kill(trader, KillSwitchRequest(scope="user", reason="stop all"))
    assert time.monotonic() - started < 1.1
    assert view.cancels_pending == []


def test_the_brokers_are_closed_together_after_the_last_route(services, people, settings):
    """Routes on one gateway share its session. IBKR may refuse an id that
    comes back at once, so no route gives it up while another works."""
    trader = people["trader"]
    quick, slow = people["trader_pf"], _books(settings, trader, ["B"])[0]
    said: list[str] = []

    class Noted(CancellingBroker):
        def __init__(self, name: str, wait: float) -> None:
            super().__init__()
            self.name, self.wait = name, wait

        def cancel_order(self, client_id: str) -> bool:
            time.sleep(self.wait)
            said.append(f"{self.name} cancelled")
            return super().cancel_order(client_id)

        def close(self) -> None:
            said.append("closed")

    routes = {quick: Noted("quick", 0.0), slow: Noted("slow", 0.3)}
    for pid, name in ((quick, "q"), (slow, "s")):
        _pending_order(settings, name, portfolio_id=pid)
        routes[pid].set(name, "pending", 0.0, None)
    halts = HaltService(services.context, brokers=routes.get, route_seconds=5.0)
    halts.engage_kill(trader, KillSwitchRequest(scope="user", reason="stop all"))
    assert said == ["quick cancelled", "slow cancelled", "closed", "closed"]


def test_more_portfolios_than_workers_are_all_cancelled(services, people, settings, monkeypatch):
    monkeypatch.setattr("stonks.app.halts.ROUTE_WORKERS", 2)
    trader = people["trader"]
    pids = _books(settings, trader, ["B", "C", "D", "E", "F"])
    routes = {pid: CancellingBroker() for pid in pids}
    for i, pid in enumerate(pids):
        _pending_order(settings, f"m{i}", portfolio_id=pid)
        routes[pid].set(f"m{i}", "pending", 0.0, None)
    halts = HaltService(services.context, brokers=routes.get, route_seconds=5.0)
    started = time.monotonic()
    view = halts.engage_kill(trader, KillSwitchRequest(scope="user", reason="stop all"))
    assert time.monotonic() - started < 4.0
    assert view.cancels_pending == []
    assert {_order_status(settings, f"m{i}") for i in range(5)} == {"cancelled"}


def test_a_late_route_never_touches_an_order_placed_after_the_stop(services, people, settings):
    """The press moved on, so the halt may be lifted by the time a silent
    route answers. What it was asked to cancel goes, and nothing newer."""
    pid = people["trader_pf"]
    silent = SilentBroker()
    ended = threading.Event()
    silent.close = ended.set  # type: ignore[attr-defined]
    _pending_order(settings, "old", portfolio_id=pid)
    silent.set("old", "pending", 0.0, None)
    halts = HaltService(services.context, brokers={pid: silent}.get, route_seconds=LIMIT)
    view = halts.engage_kill(people["trader"], KillSwitchRequest(scope="user", reason="stop"))
    assert view.cancels_pending == ["old"]
    _pending_order(settings, "new", portfolio_id=pid)
    silent.set("new", "pending", 0.0, None)
    silent.release.set()
    assert ended.wait(10)
    assert _order_status(settings, "old") == "cancelled"
    assert _order_status(settings, "new") == "pending"
    assert halts.get(people["trader"], view.id).cancels_pending == []
