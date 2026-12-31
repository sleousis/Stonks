"""A person's own IBKR login on a gateway of their own (REQ-EXEC-CONN-10).
The gateways are fakes, nothing logs in anywhere."""

from __future__ import annotations

import pytest

from stonks.accounts.erasure import AccountErasure
from stonks.connections.base import ConnectionInUse, ConnectionsError, ProviderError
from stonks.connections.gateway_claims import (
    claim_gateway,
    release_gateway,
    spare_gateways,
    usable_gateways,
    with_claims,
)
from stonks.connections.providers import ibkr as provider
from stonks.connections.service import ConnectionService
from stonks.connections.settings import ConnectionsConfig
from stonks.execution.brokers.ibkr.factory import pick_gateway
from stonks.execution.brokers.ibkr.settings import IbkrBrokerConfig, IbkrGatewayConfig
from stonks.production.broker_health import gateway_targets
from tests.fakes.ib_gateway import FakeIbGateway

ALICE, BOB = "DU1111111", "DU2222222"

GATEWAYS = {
    "shared": {"host": "gw0", "port": 4004, "mode": "paper"},
    "spare-1": {"host": "gw1", "port": 4004, "mode": "paper", "claimable": True},
    "spare-2": {"host": "gw2", "port": 4004, "mode": "paper", "claimable": True},
    "spare-3": {"host": "gw3", "port": 4003, "mode": "live", "claimable": True},
}


@pytest.fixture(autouse=True)
def _fresh_sessions():
    provider.reset_sessions()
    yield
    provider.reset_sessions()


@pytest.fixture
def config() -> IbkrBrokerConfig:
    return IbkrBrokerConfig.model_validate({"gateways": GATEWAYS})


@pytest.fixture
def connections(state, box, clock):
    """A service over the spare gateways, each logged in to one account."""
    accounts = {"gw0": "DU9999999", "gw1": ALICE, "gw2": BOB}
    gateways = {}
    for host, account in accounts.items():
        gateways[host] = FakeIbGateway([account])
        gateways[host].set_values(NetLiquidation="1000", TotalCashValue="1000", BuyingPower="1000")

    def build() -> ConnectionService:
        cfg = ConnectionsConfig(enabled_providers=("ibkr",), ibkr={"gateways": GATEWAYS})
        return ConnectionService(state, cfg, box=box, clock=clock,
                                 transports={"ibkr": lambda e: gateways[e.host]})  # fmt: skip

    return build


def test_a_claimable_gateway_names_no_person():
    with pytest.raises(ValueError, match="names no owner"):
        IbkrGatewayConfig(host="g", port=1, mode="paper", claimable=True, owner="user_a")


def test_a_spare_gateway_serves_nobody(state, config, alice):
    assert usable_gateways(with_claims(config, state), alice.user_id) == ["shared"]
    assert [t.name for t in gateway_targets(config)] == ["shared"]
    assert (
        pick_gateway(config, portfolio_id="pf_any")[0] == "shared"
    )  # the only one the admin set up


def test_a_claimed_gateway_is_its_persons_only(state, config, alice, bob):
    claim_gateway(state, alice, config, "spare-1", f" {ALICE.lower()} ")
    laid = with_claims(config, state)
    assert (laid.gateways["spare-1"].owner, laid.gateways["spare-1"].account_id) == (
        alice.user_id, ALICE)  # fmt: skip
    assert usable_gateways(laid, alice.user_id) == ["shared", "spare-1"]
    assert usable_gateways(laid, bob.user_id) == ["shared"]
    assert sorted(spare_gateways(config, state)) == ["spare-2", "spare-3"]
    # no login yet: no "gateway down" alert while the person types it
    assert [t.name for t in gateway_targets(laid)] == ["shared"]


def test_what_a_claim_refuses(state, config, alice, bob):
    claim_gateway(state, alice, config, "spare-1", ALICE)
    with pytest.raises(ConnectionsError, match="not free"):
        claim_gateway(state, bob, config, "spare-1", BOB)
    with pytest.raises(ConnectionsError, match="not free"):
        claim_gateway(state, bob, config, "shared", BOB)
    with pytest.raises(ConnectionInUse, match="already has a gateway"):
        claim_gateway(state, bob, config, "spare-2", ALICE)
    with pytest.raises(ConnectionInUse, match="paper gateway of your own"):
        claim_gateway(state, alice, config, "spare-2", "DU3333333")
    for gateway, account in (("spare-2", "U1234567"), ("spare-3", BOB), ("spare-2", "x y")):
        with pytest.raises(ConnectionsError):
            claim_gateway(state, bob, config, gateway, account)


def test_connect_links_the_portfolio_and_keeps_others_out(state, config, connections, alice, bob):
    claim_gateway(state, alice, config, "spare-1", ALICE)
    with pytest.raises(ProviderError, match="no IB Gateway"):
        connections().connect_with_keys(bob, "ibkr", {"gateway": "spare-1"})
    rec = connections().connect_with_keys(alice, "ibkr", {"gateway": "spare-1"})
    (account,) = connections().accounts(alice, rec.id)

    laid = with_claims(config, state)
    assert laid.gateways["spare-1"].portfolios == [account.portfolio_id]
    assert with_claims(laid, state).gateways["spare-1"].portfolios == [account.portfolio_id]
    assert pick_gateway(laid, portfolio_id=account.portfolio_id)[0] == "spare-1"
    assert [t.name for t in gateway_targets(laid)] == ["shared", "spare-1"]
    assert connections().sync(alice, rec.id).status == "ok"

    with pytest.raises(ConnectionInUse, match="disconnect"):
        release_gateway(state, alice, "spare-1")


def test_the_wrong_login_never_connects(state, config, connections, alice):
    """The gateway is logged in to another account than the claimed one."""
    claim_gateway(state, alice, config, "spare-2", ALICE)
    with pytest.raises(ConnectionsError):
        connections().connect_with_keys(alice, "ibkr", {"gateway": "spare-2"})


def test_a_sync_stops_when_the_gateway_is_no_longer_theirs(state, config, connections, alice, bob):
    claim_gateway(state, alice, config, "spare-1", ALICE)
    rec = connections().connect_with_keys(alice, "ibkr", {"gateway": "spare-1"})
    (account,) = connections().accounts(alice, rec.id)
    state.execute("UPDATE gateway_claims SET user_id = ?", [bob.user_id])
    result = connections().sync(alice, rec.id)
    assert result.status == "error" and "no gateway with this name" in (result.error or "")
    with pytest.raises(ProviderError):
        connections().open_trader(alice, account.portfolio_id)


def test_a_released_gateway_is_never_handed_on(state, config, alice, bob):
    claim_gateway(state, alice, config, "spare-1", ALICE)
    assert release_gateway(state, bob, "spare-1") is False
    assert release_gateway(state, alice, "spare-1") is True
    assert release_gateway(state, alice, "spare-1") is False
    assert "spare-1" not in spare_gateways(config, state)
    assert usable_gateways(with_claims(config, state), alice.user_id) == ["shared"]
    claim_gateway(state, alice, config, "spare-2", ALICE)  # free to start again
    actions = [r["action"] for r in state.sql("SELECT action FROM audit_log ORDER BY id")]
    assert [a for a in actions if a.startswith("gateway.")] == [
        "gateway.claim", "gateway.release", "gateway.claim"]  # fmt: skip


def test_deleting_the_account_ends_the_claim_and_drops_the_number(state, config, alice):
    claim_gateway(state, alice, config, "spare-1", ALICE)
    AccountErasure(state).erase(alice.user_id, actor=alice.actor, by="self")
    [row] = state.sql("SELECT account_id, released_at FROM gateway_claims")
    assert row["account_id"] == "" and row["released_at"]
    assert "spare-1" not in spare_gateways(config, state)
