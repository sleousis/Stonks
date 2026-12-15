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
from stonks.app.halts import HaltService, KillSwitchRequest, route_opener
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


def test_the_route_opener_opens_each_linked_portfolios_connection(
    services, people, settings, monkeypatch
):
    """A portfolio linked to a broker account is reached through its own
    connection, not only the system broker of the default portfolio."""
    from stonks.connections.service import ConnectionService

    trader = people["trader"]
    pid = people["trader_pf"]
    opened: list[tuple[str, str]] = []
    marker = CancellingBroker()

    def open_trader(self, scope, portfolio_id, *, session="tick"):
        opened.append((portfolio_id, session))
        return marker

    monkeypatch.setattr(ConnectionService, "open_trader", open_trader)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
            " updated_at) VALUES ('con_x', ?, 'fake', 'active', 'x', 'x')",
            [trader.user_id],
        )
        state.execute(
            "UPDATE portfolios SET kind = 'broker', broker_connection_id = 'con_x',"
            " external_account_id = 'acct' WHERE id = ?",
            [pid],
        )
        _pending_order(settings, "w1", portfolio_id=pid)
        opener = route_opener(services.context)
        assert opener(state, pid) is marker
        assert opened == [(pid, "api")]
        # a linked portfolio with nothing working is left alone
        state.execute("UPDATE orders SET status = 'cancelled' WHERE client_id = 'w1'")
        assert opener(state, pid) is None
        assert len(opened) == 1
        # a portfolio with no broker account has no route
        other = _books(settings, trader, ["plain"])[0]
        assert opener(state, other) is None
