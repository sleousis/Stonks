"""A route takes orders only when its adapter passed the broker checks in
the installed version; otherwise the connect screen offers it read only,
with the reason (REQ-LEAD-BRK-5)."""

from __future__ import annotations

import pytest

from stonks.connections import route_gate
from stonks.connections.base import CapabilityMissing
from stonks.connections.ratelimit import reset_limiters
from stonks.connections.service import ConnectionService
from stonks.connections.settings import ConnectionsConfig
from stonks.core.types import Order
from stonks.execution.brokers.base import RouteNotProvenError
from stonks.execution.brokers.conformance import NOT_IN_SUITE, NOT_PASSED, RouteGate
from stonks.execution.brokers.etoro.instruments import reset_catalogs
from tests.fakes.etoro_server import API_KEY, USER_KEY, FakeEtoro

KEYS = {"api_key": API_KEY, "user_key": USER_KEY, "paper": "true"}


@pytest.fixture(autouse=True)
def _fresh():
    reset_catalogs()
    reset_limiters()
    yield
    reset_catalogs()
    reset_limiters()


def service(state, box, clock, fake: FakeEtoro) -> ConnectionService:
    config = ConnectionsConfig(enabled_providers=("etoro",), etoro={"trading": True})
    return ConnectionService(state, config, box=box, clock=clock,
                             transports={"etoro": fake.transport()})  # fmt: skip


def test_a_passed_route_trades(state, box, clock, alice):
    svc = service(state, box, clock, FakeEtoro())
    info = {p.name: p for p in svc.providers(alice)}["etoro"]
    assert info.can_trade and info.read_only_reason is None


def test_a_route_that_has_not_passed_only_reads_and_says_why(state, box, clock, alice, monkeypatch):
    monkeypatch.setattr(
        route_gate, "provider_gate", lambda name: RouteGate(name, False, NOT_PASSED)
    )
    svc = service(state, box, clock, FakeEtoro())
    info = {p.name: p for p in svc.providers(alice)}["etoro"]
    assert not info.can_trade and "trade" not in info.capabilities
    assert info.read_only_reason == NOT_PASSED
    # connecting still works: the account is read
    record = svc.connect_with_keys(alice, "etoro", KEYS, label="eToro")
    (acc,) = svc.accounts(alice, record.id)
    assert acc.portfolio_id is not None
    # a trader opens only to read and cancel: every new order is refused
    trader = svc.open_trader(alice, acc.portfolio_id)
    order = Order(client_id="c1", ticker="AAPL.US", side="buy", quantity=1.0)
    with pytest.raises(RouteNotProvenError, match="broker checks"):
        trader.place_order(order)
    assert trader.cancel_order("c1") is False
    assert trader.get_order_state("c1") is None


def test_a_route_no_check_covers_never_opens_a_trader(state, box, clock, alice, monkeypatch):
    svc = service(state, box, clock, FakeEtoro())
    record = svc.connect_with_keys(alice, "etoro", KEYS, label="eToro")
    (acc,) = svc.accounts(alice, record.id)
    monkeypatch.setattr(
        route_gate, "provider_gate", lambda name: RouteGate(None, False, NOT_IN_SUITE)
    )
    with pytest.raises(CapabilityMissing, match="no broker checks"):
        svc.open_trader(alice, acc.portfolio_id)


def test_a_read_only_provider_needs_no_reason(state, box, clock, alice):
    svc = service(state, box, clock, FakeEtoro())
    for p in svc.providers(alice):
        if not p.can_trade and p.name != "etoro":
            assert p.read_only_reason is None
