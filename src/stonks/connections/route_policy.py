"""Routes Stonks refuses: a broker that an aggregator reaches in a way the
broker's own terms forbid.

An aggregator such as SnapTrade lists many brokers in its portal, and some
of them it reaches with the person's login over the broker's private web
API. When the broker's terms forbid that, Stonks never syncs the account,
even though the aggregator offers it: the person's account would be at
risk. Each entry says why, and what to do instead.

DEGIRO: SnapTrade marks its DEGIRO link ``UNOFFICIAL_API``. DEGIRO's
client agreement forbids automated tools (art. 5.6) and any use of the
login by a third party (art. 3.2 and 7.2.1). See ``docs/design/degiro.md``.

Trading 212 is refused for automatic trading only (REQ-LEAD-BRK-7): its API
terms (sections 4.2(a), 6.2 and 6.3) forbid algorithmic trading, so Stonks
may read such an account but never places orders there on its own.
Signals still reach the trader, who places the orders by hand.

Bitvavo: its developer agreement bars an app that also supports a competing
service, and Stonks supports other exchanges. There is no direct Bitvavo
route, and an aggregator's is refused too (LEAD26 in
``docs/requirements/decisions.md``).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RefusedRoute:
    #: The connection provider (``snaptrade``).
    provider: str
    #: The broker as people know it.
    broker: str
    #: Folded names the provider reports for that broker's accounts.
    institutions: tuple[str, ...]
    reason: str
    instead: str


REFUSED: tuple[RefusedRoute, ...] = (
    RefusedRoute(
        provider="snaptrade",
        broker="DEGIRO",
        institutions=("degiro", "flatexdegiro", "flatex degiro"),
        reason=(
            "SnapTrade reaches DEGIRO with your login over an unofficial route, and DEGIRO's "
            "client agreement forbids automated tools and sharing your login."
        ),
        instead="Import your DEGIRO CSV exports instead (Broker connections, Import a CSV).",
    ),
    RefusedRoute(
        provider="snaptrade",
        broker="Bitvavo",
        institutions=("bitvavo",),
        reason=(
            "Bitvavo's developer agreement does not allow an app that also supports other "
            "exchanges, and Stonks does."
        ),
        instead="Import a CSV file you exported at Bitvavo (Broker connections, Import a CSV).",
    ),
)


def refused_route(provider: str, institution: str | None) -> RefusedRoute | None:
    """The refusal for an account of ``institution`` at ``provider``, if any."""
    name = " ".join((institution or "").lower().split())
    if not name:
        return None
    for route in REFUSED:
        if route.provider == provider and any(i in name for i in route.institutions):
            return route
    return None


@dataclass(frozen=True)
class RefusedTrading:
    """A broker whose terms forbid automatic trading: Stonks reads the
    account but never places orders there on its own."""

    broker: str
    #: Folded names: the provider name of a direct link, and the
    #: institution names an aggregator reports.
    names: tuple[str, ...]
    reason: str
    instead: str


TRADING_REFUSED: tuple[RefusedTrading, ...] = (
    RefusedTrading(
        broker="Trading 212",
        names=("trading212", "trading 212", "trading_212"),
        reason=(
            "Trading 212's API terms (sections 4.2(a), 6.2 and 6.3) forbid automated trading, "
            "so Stonks never places orders there on its own."
        ),
        instead="Keep signals on and place the orders yourself in the Trading 212 app.",
    ),
)


def refused_trading(*names: str | None) -> RefusedTrading | None:
    """The refusal of automatic trading for a broker known by any of
    ``names`` (a provider name, a display name, an institution), if any."""
    for raw in names:
        name = " ".join((raw or "").lower().split())
        if not name:
            continue
        for route in TRADING_REFUSED:
            if any(n in name for n in route.names):
                return route
    return None
