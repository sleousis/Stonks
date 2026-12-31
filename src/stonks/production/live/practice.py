"""Which way a portfolio walks to real money, and what it owns once it is
there (REQ-LEAD-COIN-18, owner decision LEAD24).

**The way.** A broker with a test account practises in ``broker_paper``. An
exchange with none practises in ``exchange_practice``, where orders fill
inside Stonks from its live quotes. The provider of the linked account says
which one it is (``BrokerConnection.test_account``), so nobody can pick the
easier way. An account Stonks knows nothing about keeps ``broker_paper``.

**What it owns.** Practice fills are in the same ledger as the real ones.
They never reached the exchange, so once the portfolio trades there its
positions, settled cash, stops and tax lots leave them out
(:func:`own_fills`). While it practises, only the current practice book
counts.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from stonks.core.clock import Clock
from stonks.production.live.stages import PRACTICE, LiveStage, get_stage
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.connections.settings import ConnectionsConfig

__all__ = [
    "BrokerRoute",
    "own_fills",
    "portfolio_route",
    "practice_enabled",
    "practice_stay",
    "provider_route",
    "trader_without_test_account",
]


@dataclass(frozen=True)
class BrokerRoute:
    """What the gates ask about a portfolio's broker, read from its class
    without opening it."""

    name: str = "this broker"
    test_account: bool = True
    #: Order types that have to pass the exchange's check-only mode. Empty:
    #: it has none.
    checked_orders: tuple[str, ...] = ()
    #: The currency practice cash is in (``None``: the account says).
    currency: str | None = None


def provider_route(provider: str, config: ConnectionsConfig) -> BrokerRoute:
    """The route of a connection provider."""
    from stonks.connections.base import ProviderDisabled
    from stonks.connections.registry import provider_class

    try:
        cls = provider_class(provider)
    except ProviderDisabled:
        return BrokerRoute()
    return BrokerRoute(
        cls.display_name, cls.test_account, cls.checked_orders, cls.cash_currency(config)
    )


def portfolio_route(state: SqliteState, settings: Any, portfolio_id: str) -> BrokerRoute:
    """The route of the broker ``portfolio_id`` trades at."""
    from stonks.production.portfolio_broker import is_system_book

    if is_system_book(settings, portfolio_id):
        return BrokerRoute()
    rows = state.sql(
        "SELECT c.provider, p.base_currency FROM portfolios p"
        " JOIN broker_connections c ON c.id = p.broker_connection_id WHERE p.id = ?",
        [portfolio_id],
    )
    if not rows:
        return BrokerRoute()
    from stonks.connections.settings import ConnectionsConfig

    route = provider_route(str(rows[0]["provider"]), ConnectionsConfig.load())
    if route.currency is None:
        return route
    # the currency chosen for this connection, which its portfolio keeps
    return replace(route, currency=str(rows[0]["base_currency"]).upper())


def practice_enabled(state: SqliteState) -> bool:
    """The state DB carries the practice tables."""
    rows = state.sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'practice_orders'"
    )
    return bool(rows)


def practice_stay(state: SqliteState, portfolio_id: str) -> int | None:
    """The stage change that began the portfolio's current stay at the
    practice stage (``None``: it is not there)."""
    if not practice_enabled(state) or get_stage(state, portfolio_id) != PRACTICE:
        return None
    rows = state.sql(
        "SELECT MAX(id) AS id FROM live_stage_changes WHERE portfolio_id = ? AND to_stage = ?",
        [portfolio_id, PRACTICE],
    )
    return int(rows[0]["id"] or 0)


def own_fills(
    state: SqliteState,
    portfolio_id: str | None,
    *,
    order_id: str = "f.order_client_id",
    stage: LiveStage | None = None,
) -> str:
    """An SQL condition (`` AND ...``, or nothing) that keeps the fills of
    the book the portfolio trades now: the current practice book at the
    practice stage, the real ones anywhere else. ``order_id`` is the column
    that holds the order's client id."""
    if portfolio_id is None or not practice_enabled(state):
        return ""
    if not state.sql("SELECT 1 FROM practice_books WHERE portfolio_id = ? LIMIT 1", [portfolio_id]):
        return ""
    if (stage or get_stage(state, portfolio_id)) != PRACTICE:
        return f" AND {order_id} NOT IN (SELECT client_id FROM practice_orders)"
    return (
        f" AND {order_id} IN (SELECT p.client_id FROM practice_orders p"
        " JOIN practice_books b ON b.id = p.book_id"
        f" WHERE b.stage_change_id = {practice_stay(state, portfolio_id) or 0})"
    )


def trader_without_test_account(
    trader: Any, state: SqliteState, portfolio_id: str, clock: Clock
) -> Any:
    """The broker a portfolio trades with at an exchange that has no test
    account. At the practice stage it is a :class:`PracticeBroker` that
    starts with the allocation. Anywhere else it is ``trader`` with its
    first real orders held to the smallest size. The stage guard is on the
    real one either way, and it speaks first: at a stage that sends no order
    the size does not matter. Raises :class:`ValueError` when practice has
    no cash to start from."""
    from stonks.execution.brokers.practice import PracticeBroker, open_practice_book
    from stonks.production.live.allocation import get_allocation
    from stonks.production.live.first_orders import first_orders_left, hold_first_orders
    from stonks.production.live.stage_guard import guard_live_stage, portfolio_stage_lookup

    stage = portfolio_stage_lookup(state, portfolio_id)

    if get_stage(state, portfolio_id) != PRACTICE:
        held = hold_first_orders(trader, lambda: first_orders_left(state, portfolio_id))
        return guard_live_stage(held, stage)
    found = get_allocation(state, portfolio_id)
    currency = str(trader.currency)
    if found is None or found.amount <= 0 or found.currency.upper() != currency.upper():
        raise ValueError(f"set the allocation in {currency} first: practice starts with it")
    book = open_practice_book(
        state, portfolio_id, cash=found.amount, currency=currency, clock=clock
    )
    guarded = guard_live_stage(trader, stage)
    return PracticeBroker(guarded, state, portfolio_id=portfolio_id, book_id=book, clock=clock)
