"""What kind of order reached the market (REQ-EXEC-TCA-3, REQ-EXEC-TCA-5).

Execution quality is judged per kind, and the stored ``order_type`` alone
does not say it: Interactive Brokers gets a limit for a market order that
has a reference price (the collar), and an order with no time in force
joins the opening auction there (``[brokers.ibkr.orders]
default_time_in_force``, the default the stage gates assume too).

- ``algo``: an execution algo worked it (:func:`kind_key` names the algo).
- ``stop``: a stop or stop limit.
- ``limit_on_open``: a limit for the opening auction, collars included.
- ``collared_limit``: a limit Stonks set around its reference price.
- ``limit``: a limit a person chose.
- ``market``: everything else, every simulated market order included.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal, get_args

from stonks.accounts import DEFAULT_PORTFOLIO_ID
from stonks.core.options import is_option_id

if TYPE_CHECKING:
    from stonks.execution.brokers.ibkr.settings import IbkrOrderSettings
    from stonks.store.state import SqliteState

OrderKind = Literal["limit_on_open", "collared_limit", "limit", "stop", "algo", "market"]
ORDER_KINDS: tuple[OrderKind, ...] = get_args(OrderKind)

#: The kinds in a trader's words, as a notification names them.
KIND_WORDS: dict[str, str] = {
    "limit_on_open": "limit on open",
    "collared_limit": "limit with a price collar",
    "limit": "limit",
    "stop": "stop",
    "market": "market",
}


@dataclass(frozen=True)
class OrderRoute:
    """How a portfolio's broker treats an order that leaves a choice open."""

    #: The time in force of an order that names none.
    default_tif: str = "day"
    #: A market order with a reference price goes out as a limit.
    collars_market: bool = False

    def time_in_force(self, ticker: str, order_type: str, algo: str | None) -> str:
        """What the broker sends for an order that names no time in force: a
        stop, an option and an algo order are day orders everywhere."""
        if order_type in ("stop", "stop_limit") or algo is not None or is_option_id(ticker):
            return "day"
        return self.default_tif


PLAIN_ROUTE = OrderRoute()
_ROUTES = {"ibkr": OrderRoute(default_tif="opg", collars_market=True)}


def order_routes(
    state: SqliteState, default_broker: str = "simulated", *, ibkr: IbkrOrderSettings | None = None
) -> dict[str, OrderRoute]:
    """The route per portfolio at a broker that fills in a choice.
    ``default_broker`` is ``[brokers] kind``, the default portfolio's.
    ``ibkr`` is ``[brokers.ibkr.orders]`` (as shipped when left out)."""
    known = dict(_ROUTES)
    if ibkr is not None:
        known["ibkr"] = replace(known["ibkr"], default_tif=ibkr.default_time_in_force)
    routes = {
        str(r["id"]): known[r["provider"]]
        for r in state.sql(
            "SELECT p.id, c.provider FROM portfolios p"
            " JOIN broker_connections c ON c.id = p.broker_connection_id"
        )
        if r["provider"] in known
    }
    if default_broker in known:
        routes[DEFAULT_PORTFOLIO_ID] = known[default_broker]
    return routes


def order_kind(row: Mapping[str, Any], route: OrderRoute = PLAIN_ROUTE) -> OrderKind:
    """The kind of one ``orders`` row."""
    if row.get("exec_algo"):
        return "algo"
    order_type = row.get("order_type")
    if order_type in ("stop", "stop_limit"):
        return "stop"
    collared = (
        order_type == "market" and route.collars_market and row.get("decision_price") is not None
    )
    if order_type != "limit" and not collared:
        return "market"
    if (row.get("time_in_force") or route.default_tif) == "opg":
        return "limit_on_open"
    if order_type == "limit" and row.get("origin") == "manual":
        return "limit"
    return "collared_limit"


def kind_key(kind: OrderKind, algo: str | None) -> str:
    """The group an order belongs to: its kind, or ``algo:<name>``."""
    return f"algo:{algo}" if kind == "algo" and algo else kind


def kind_words(key: str) -> str:
    """A :func:`kind_key` in plain words."""
    kind, _, algo = key.partition(":")
    if kind == "algo":
        return f"{algo} algo" if algo else "algo"
    return KIND_WORDS.get(kind, kind.replace("_", " "))
