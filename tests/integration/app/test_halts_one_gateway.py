"""Stop trading when the default portfolio and a linked account trade at the
same IB Gateway (``deploy/ibkr/README.md`` sets it up like that).

IBKR lets one session hold an API client id. Both portfolios use the same
ids, so they share one session of this process, and it is given back after
use: the press, a resume check or a dead gateway never leaves the next one
locked out (REQ-EXEC-HALT-2, REQ-EXEC-HALT-10)."""

from __future__ import annotations

import json

import pytest

from stonks.app import halts as halts_module
from stonks.app.halts import HaltService, KillSwitchRequest, ResumeRequest
from stonks.connections.service import ConnectionService
from stonks.connections.settings import ConnectionsConfig
from stonks.core.types import Order
from stonks.execution.brokers.ibkr import factory
from stonks.execution.brokers.ibkr.settings import IbkrBrokerConfig
from stonks.execution.brokers.ibkr.shared_sessions import reset_sessions
from stonks.production.halt_cancels import retry_pending_cancels
from stonks.production.settings_builder import submit_broker_opener
from stonks.security import generate_key
from stonks.store.state import SqliteState
from tests.fakes.ib_gateway import FakeIbGateway
from tests.integration.app.test_halts import _audit, _order_status, make_people

ACCOUNT = "DU1234567"


class Shared:
    """One gateway, ``pf_default`` and a trader's linked portfolio."""

    def __init__(self, settings, people) -> None:
        self.settings = settings
        self.gateway = FakeIbGateway([ACCOUNT])
        self.gateway.set_values(
            NetLiquidation="100000", TotalCashValue="100000", BuyingPower="100000"
        )
        self.people = people
        self.linked = ""

    def open_client(self, endpoint):
        return self.gateway.session(endpoint.client_id)

    def link(self, config: ConnectionsConfig) -> None:
        with SqliteState(self.settings.state.path) as state:
            service = ConnectionService(state, config)
            record = service.connect_with_keys(self.people["owner"], "ibkr", {"gateway": "paper"})
            [account] = service.accounts(self.people["owner"], record.id)
        self.linked = account.portfolio_id
        reset_sessions()  # the sync session of the connect

    def daily_run(self, portfolio_id: str, client_id: str) -> str:
        """An order the daily run placed (client id 11) and that still waits."""
        order = Order(client_id=client_id, ticker="AAPL.US", side="buy", quantity=10.0,
                      order_type="limit", limit_price=1.0, time_in_force="day",
                      decision_price=200.0)  # fmt: skip
        with SqliteState(self.settings.state.path) as state:
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
                " portfolio_id, created_at, updated_at) VALUES (?, 'AAPL.US', 'buy', 10, 'limit',"
                " 'pending', 'pending', ?, 'x', 'x')",
                [client_id, portfolio_id],
            )
            broker = submit_broker_opener(self.settings, state)(portfolio_id)
            broker.place_order(order)
            broker.close()
        return client_id

    def connected(self) -> list[int]:
        return sorted(s.client_id for s in self.gateway.sessions if s.connected)

    def retry(self) -> tuple[int, int]:
        """The ``halt_cancels`` job: ``(cancelled, still waiting)``."""
        with SqliteState(self.settings.state.path) as state:
            run = retry_pending_cancels(state, submit_broker_opener(self.settings, state))
        return run.cancelled, run.pending


@pytest.fixture
def shared(settings, services, monkeypatch):
    gateways = {"paper": {"host": "gw", "port": 4004, "mode": "paper", "account_id": ACCOUNT,
                          "portfolios": ["pf_default"]}}  # fmt: skip
    ibkr = IbkrBrokerConfig(gateways=gateways, reconnect_deadline_seconds=0.001)
    config = ConnectionsConfig(enabled_providers=("ibkr",), ibkr=ibkr)
    monkeypatch.setenv("STONKS_SECRET_KEYS", f"k1:{generate_key()}")
    monkeypatch.setattr(ConnectionsConfig, "load", classmethod(lambda _cls: config))
    settings.brokers.kind = "ibkr"
    settings.brokers.ibkr = ibkr
    world = Shared(settings, make_people(settings))
    monkeypatch.setattr(factory, "default_client_factory", world.open_client)
    reset_sessions()
    world.link(config)
    yield world
    reset_sessions()


@pytest.fixture
def halts(services) -> HaltService:
    return HaltService(services.context)


@pytest.fixture(params=["linked first", "default first"])
def order_of_work(request, monkeypatch) -> str:
    """Portfolios are handled in id order, and a linked one has a random id."""
    covered = halts_module.covered_portfolios

    def ordered(state, halt):
        found = sorted(covered(state, halt), key=lambda pid: pid == "pf_default")
        return found if request.param == "linked first" else found[::-1]

    monkeypatch.setattr(halts_module, "covered_portfolios", ordered)
    return request.param


def _stop(halts, shared, **more):
    request = KillSwitchRequest(scope="global", reason="stop", **more)
    return halts.engage_kill(shared.people["owner"], request)


@pytest.mark.usefixtures("order_of_work")
def test_one_press_cancels_the_orders_of_both_portfolios(halts, shared, settings):
    shared.daily_run("pf_default", "sys-1")
    shared.daily_run(shared.linked, "lnk-1")
    # buys only: no global cancel of the whole account can hide a failure
    view = _stop(halts, shared, buys_only=True)
    assert view.cancels_pending == []
    assert _order_status(settings, "sys-1") == _order_status(settings, "lnk-1") == "cancelled"
    assert shared.gateway.global_cancels == 0
    rows = _audit(settings, "kill_switch.cancel_orders")
    said = {r["portfolio_id"]: json.loads(r["details_json"]) for r in rows}
    assert {pid: (d["cancelled"], d["failed"]) for pid, d in said.items()} == {
        "pf_default": (["sys-1"], []),
        shared.linked: (["lnk-1"], []),
    }


def test_the_press_gives_every_client_id_back(halts, shared, settings):
    """The submit, stop and retry jobs open their broker as client 11."""
    shared.daily_run(shared.linked, "lnk-1")
    _stop(halts, shared)
    assert shared.connected() == []
    with SqliteState(settings.state.path) as state:
        for portfolio_id in ("pf_default", shared.linked):
            broker = submit_broker_opener(settings, state)(portfolio_id)
            broker.ensure_ready()
            broker.close()


def test_a_resume_check_never_locks_the_next_stop_out(halts, shared, settings):
    first = _stop(halts, shared)
    assert halts.resume_checks(shared.people["owner"], first.id).passed
    assert shared.connected() == []
    halts.resume_kill(
        shared.people["owner"], first.id, ResumeRequest(reason="back", confirmation="")
    )
    shared.daily_run("pf_default", "sys-1")
    assert _stop(halts, shared, buys_only=True).cancels_pending == []
    assert _order_status(settings, "sys-1") == "cancelled"


def test_the_resume_checks_connect_once_per_gateway(halts, shared):
    """IBKR may refuse an id that comes back at once, and a check that fails
    for that alone would teach people to resume anyway."""
    view = _stop(halts, shared)
    before = len(shared.gateway.sessions)
    found = halts.resume_checks(shared.people["owner"], view.id)
    assert found.passed
    assert {c.portfolio_id for c in found.checks} == {"pf_default", shared.linked}
    assert [s.client_id for s in shared.gateway.sessions[before:]] == [16]
    assert shared.connected() == []


def test_the_press_cancels_through_the_daily_run_that_holds_the_id(halts, shared, settings):
    """In one process the run and the press share client 11, and the run
    keeps its session."""
    shared.daily_run(shared.linked, "lnk-1")
    with SqliteState(settings.state.path) as state:
        run = submit_broker_opener(settings, state)("pf_default")
        run.ensure_ready()
        assert _stop(halts, shared, buys_only=True).cancels_pending == []
        assert shared.connected() == [11]
        assert run.login_check().connected
        run.close()
    assert shared.connected() == []


def _tries(shared: Shared, monkeypatch) -> list[int]:
    """The gateway is down. Every attempt to connect is counted."""
    from stonks.execution.brokers.ibkr.client import IbConnectionError

    tried: list[int] = []

    def refuse() -> None:
        tried.append(shared.gateway._view().client_id)
        raise IbConnectionError("connection refused")

    monkeypatch.setattr(shared.gateway, "connect", refuse)
    return tried


def test_a_dead_gateway_is_tried_once_however_many_orders_wait(halts, shared, monkeypatch):
    ids = [shared.daily_run(shared.linked, f"lnk-{n:02d}") for n in range(10)]
    with monkeypatch.context() as down:
        tried = _tries(shared, down)
        view = _stop(halts, shared)
        assert tried == [16]
        assert view.cancels_pending == ids
        # the retry job, too, asks once and leaves them queued
        tried.clear()
        assert shared.retry() == (0, 10)
        assert tried == [11]
    assert shared.retry() == (10, 0)
    assert halts.get(shared.people["owner"], view.id).cancels_pending == []
    assert shared.connected() == []
