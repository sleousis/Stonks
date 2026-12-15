"""What a provider offers in this install, after the broker checks
(REQ-LEAD-BRK-5).

A provider that can trade places orders only when its adapter passed the
conformance suite in the installed version (``execution.brokers.conformance``).
Otherwise it is offered read only, and the connect screen shows why. Every
place that asks what a provider offers goes through :func:`offered`, so a
route that only reads can never be handed a trader.

A broker whose terms forbid automatic trading (Trading 212,
``route_policy.TRADING_REFUSED``) only reads too, with its terms as the
reason (REQ-LEAD-BRK-7).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from stonks.connections.base import BrokerConnection, Capability
from stonks.connections.route_policy import refused_trading
from stonks.execution.brokers.conformance import provider_gate

if TYPE_CHECKING:
    from stonks.connections.settings import ConnectionsConfig


def read_only_reason(cls: type[BrokerConnection], config: ConnectionsConfig) -> str | None:
    """Why ``cls`` only reads although it could trade. ``None`` when it
    trades, or when it never could (a read-only provider needs no reason)."""
    if Capability.TRADE not in cls.capabilities_for(config):
        return None
    refused = refused_trading(cls.provider, cls.display_name)
    if refused is not None:
        return refused.reason
    return provider_gate(cls.provider).reason


def offered(cls: type[BrokerConnection], config: ConnectionsConfig) -> frozenset[Capability]:
    """The provider's capabilities under ``config``, with trading taken
    away when its adapter has not passed the broker checks."""
    caps = cls.capabilities_for(config)
    if Capability.TRADE in caps and (
        refused_trading(cls.provider, cls.display_name) is not None
        or not provider_gate(cls.provider).may_trade
    ):
        return caps - {Capability.TRADE}
    return caps
