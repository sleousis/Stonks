"""Whether a portfolio's broker can hold a protective stop, asked without
opening the broker (REQ-EXEC-DOWN-10).

Each adapter says it once (``execution.brokers.base.StopSupport``) and a
connection provider repeats its adapter's word. This module only finds the
broker: the system broker (``[brokers].kind``) for the default portfolio,
as in the daily run, else the provider of the linked account. The gate to
real money, the Going live page, the list of positions with no stop and the
missing stop alert all read the answer here, so none of them promises a
stop the broker would refuse.
"""

from __future__ import annotations

from typing import Any

from stonks.execution.brokers.base import StopSupport
from stonks.store.state import SqliteState

#: Why no stop waits at an account Stonks only reads.
READ_ONLY_ACCOUNT = "Stonks sends no orders to it"


def portfolio_stop_support(
    state: SqliteState, settings: Any, portfolio_id: str
) -> StopSupport | None:
    """The word of the broker ``portfolio_id`` trades at, or ``None`` when
    no broker is linked (a paper portfolio keeps its stops in the ledger)."""
    from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
    from stonks.execution.brokers import kind_stop_support

    if portfolio_id == DEFAULT_PORTFOLIO_ID and settings.brokers.kind != "simulated":
        return kind_stop_support(settings.brokers.kind)
    rows = state.sql(
        "SELECT c.provider FROM portfolios p"
        " JOIN broker_connections c ON c.id = p.broker_connection_id WHERE p.id = ?",
        [portfolio_id],
    )
    return provider_stop_support(str(rows[0]["provider"])) if rows else None


def stop_note(state: SqliteState, settings: Any, portfolio_id: str) -> str | None:
    """Why no stop can wait at the portfolio's broker, for people to read
    (``None``: one can, or no broker is linked)."""
    said = portfolio_stop_support(state, settings, portfolio_id)
    return None if said is None else said.sentence


def provider_stop_support(provider: str) -> StopSupport:
    """The word of a connection provider. One that takes no orders from
    Stonks (read-only accounts, imported statements) holds no stop."""
    from stonks.connections.base import ProviderDisabled
    from stonks.connections.registry import provider_class

    try:
        cls = provider_class(provider)
    except ProviderDisabled:
        return StopSupport("This account", holds=False, why_not=READ_ONLY_ACCOUNT)
    return cls.stop_support or StopSupport(cls.display_name, holds=False, why_not=READ_ONLY_ACCOUNT)
