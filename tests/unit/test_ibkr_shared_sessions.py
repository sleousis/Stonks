"""One gateway session per API client id in this process
(``execution/brokers/ibkr/shared_sessions.py``): IBKR refuses a second one
(326), so the brokers on one id borrow it, and the last one ends it."""

from __future__ import annotations

import pytest

from stonks.execution.brokers.ibkr.client import (
    IbEndpoint,
    IbOptionDataClient,
    IbOptionEventClient,
    IbShortableClient,
)
from stonks.execution.brokers.ibkr.factory import Role, connect_ibkr
from stonks.execution.brokers.ibkr.settings import IbkrBrokerConfig
from stonks.execution.brokers.ibkr.shared_sessions import reset_sessions, shared
from tests.fakes.ib_gateway import FakeIbGateway

GATEWAY = {"host": "gw", "port": 4004, "mode": "paper", "portfolios": ["pf_default"]}


@pytest.fixture(autouse=True)
def _fresh():
    reset_sessions()
    yield
    reset_sessions()


@pytest.fixture
def gw() -> FakeIbGateway:
    return FakeIbGateway()


@pytest.fixture
def opener(gw):
    """The one client factory of a process, and its brokers."""

    def client(endpoint):
        return gw.session(endpoint.client_id)

    def broker(role: Role = "api", port: int = 4004):
        config = IbkrBrokerConfig(gateways={"paper": {**GATEWAY, "port": port}})
        return connect_ibkr(config, role=role, client_factory=client)

    return broker


def test_two_brokers_on_one_id_share_a_session(gw, opener):
    first, second = opener(), opener()
    first.ensure_ready()
    second.ensure_ready()
    [session] = gw.sessions
    assert session.connected and session.connects == 1


def test_the_session_ends_with_its_last_borrower(gw, opener):
    first, second = opener(), opener()
    first.ensure_ready()
    second.ensure_ready()
    first.close()
    first.close()  # closing twice gives back one borrow, not the other's
    second.ensure_ready()
    [session] = gw.sessions
    assert session.connected and not session.closed
    second.close()
    assert session.closed
    # whoever comes next opens a fresh one
    opener().ensure_ready()
    assert [s.closed for s in gw.sessions] == [True, False]


def test_another_id_or_gateway_has_its_own_session(gw, opener):
    api, tick, other = opener("api"), opener("tick"), opener("api", port=4003)
    for broker in (api, tick, other):
        assert broker.client.status() is not None
    assert [s.client_id for s in gw.sessions] == [16, 11, 16]


def test_a_borrower_never_cuts_the_others_off(gw, opener):
    first, second = opener(), opener()
    second.ensure_ready()
    first.client.disconnect()
    assert second.client.status().connected


def test_a_borrowed_session_keeps_the_optional_calls(opener):
    """The broker asks its client what it can do (borrow, options)."""
    client = opener().client
    for protocol in (IbShortableClient, IbOptionDataClient, IbOptionEventClient):
        assert isinstance(client, protocol)
    bare = shared(lambda _endpoint: _Client([]))(IbEndpoint("gw", 4004, 16))  # type: ignore[arg-type, return-value]
    assert not isinstance(bare, IbShortableClient)


class _Client:
    def __init__(self, waited: list[float]) -> None:
        self.waited = waited

    def connect_within(self, deadline: float) -> None:
        self.waited.append(deadline)

    def close(self) -> None:
        raise OSError("already gone")


def test_each_borrower_waits_its_own_time():
    """The scheduled run and the kill switch may share one session: the first
    waits for a gateway to come back, the second never does."""
    waited: list[float] = []
    borrow = shared(lambda _endpoint: _Client(waited))  # type: ignore[arg-type, return-value]
    job = borrow(IbEndpoint("gw", 4004, 16, reconnect_deadline=120.0))
    press = borrow(IbEndpoint("gw", 4004, 16, reconnect_deadline=0.0))
    press.connect()
    job.connect()
    assert waited == [0.0, 120.0]


def test_a_session_that_fails_to_close_is_forgotten():
    made: list[_Client] = []

    def factory(_endpoint):
        made.append(_Client([]))
        return made[-1]

    borrow = shared(factory)
    endpoint = IbEndpoint("gw", 4004, 16)
    with pytest.raises(OSError, match="already gone"):
        borrow(endpoint).close()  # type: ignore[attr-defined]
    borrow(endpoint)
    assert len(made) == 2
