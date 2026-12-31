"""Which broker a portfolio trades at, and how it is opened: one rule for
the jobs, the kill switch, manual orders and the live pages.

- The default portfolio while ``[brokers].kind`` is external: that broker.
- A portfolio linked to a broker account: its connection's trading adapter
  (``ConnectionService.open_trader``).
- Every other one, simulated or read from imported statements: none.

``None`` only ever says that a portfolio trades at no broker. One that does
and whose broker cannot be opened raises, so a caller never takes an outage
for "nothing to do".

A gateway knows its callers by session (IBKR: one API client id each):
``tick`` for the scheduled jobs, ``api`` for what a person does, so both can
be connected at once (roadmap 19.17).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Literal

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.accounts.models import Portfolio as AccountPortfolio
from stonks.config import Settings
from stonks.connections.activity_match import CSV_PROVIDER
from stonks.connections.settings import ConnectionsConfig
from stonks.core.protocols import Broker
from stonks.execution.brokers.ibkr.settings import IbkrBrokerConfig
from stonks.store.state import SqliteState

BrokerSession = Literal["tick", "api"]
#: The trading adapter of a portfolio's linked account.
Trader = Callable[[AccountPortfolio], Broker]


def is_system_book(settings: Settings, portfolio_id: str) -> bool:
    """The default portfolio, traded at the broker of ``[brokers]``."""
    return portfolio_id == DEFAULT_PORTFOLIO_ID and settings.brokers.kind != "simulated"


def imported_only(state: SqliteState, portfolio_id: str) -> bool:
    """True when the portfolio is fed by CSV statement imports only."""
    rows = state.sql(
        "SELECT c.provider FROM portfolios p"
        " JOIN broker_connections c ON c.id = p.broker_connection_id WHERE p.id = ?",
        [portfolio_id],
    )
    return bool(rows) and rows[0]["provider"] == CSV_PROVIDER


def trades_at_broker(state: SqliteState, settings: Settings, portfolio_id: str) -> bool:
    """Whether the orders of ``portfolio_id`` go to a broker."""
    if is_system_book(settings, portfolio_id):
        return True
    rows = state.sql("SELECT kind FROM portfolios WHERE id = ?", [portfolio_id])
    return bool(rows) and rows[0]["kind"] == "broker" and not imported_only(state, portfolio_id)


def linked_trader(
    state: SqliteState,
    account: AccountPortfolio,
    *,
    session: BrokerSession = "tick",
    one_try: bool = False,
    lake_path: str | Path | None = None,
) -> Broker:
    """The trading adapter of ``account``'s connection. The connections
    config and the master key load here, on first use, so a broken
    connection fails its own portfolio and no other."""
    from stonks.accounts.scope import Scope
    from stonks.connections.service import ConnectionService

    config = ConnectionsConfig.load()
    if one_try:
        config = config.model_copy(update={"ibkr": _tried_once(config.ibkr)})
    service = ConnectionService(state, config)
    actor = Scope.service("scheduler" if session == "tick" else "api")
    return service.open_trader(actor, account.id, session=session, lake_path=lake_path)


def open_portfolio_broker(
    settings: Settings,
    state: SqliteState,
    portfolio_id: str,
    *,
    session: BrokerSession = "tick",
    one_try: bool = False,
    trader: Trader | None = None,
) -> Broker | None:
    """The broker ``portfolio_id`` trades at, or ``None`` when it trades at
    none. Raises when it should have one and it cannot be opened.

    ``state`` must stay open while the broker is used: the adapters read
    their orders and the live stage from it. ``one_try``: no reconnect with
    backoff, for a caller a person waits on. ``trader`` replaces the linked
    connection (tests and the drill)."""
    if is_system_book(settings, portfolio_id):
        return _system_broker(settings, session, one_try)
    rows = state.sql("SELECT * FROM portfolios WHERE id = ?", [portfolio_id])
    if not rows:
        raise ValueError(f"portfolio {portfolio_id!r} not found")
    if not trades_at_broker(state, settings, portfolio_id):
        return None
    account = AccountPortfolio.from_row(rows[0])
    if trader is not None:
        return trader(account)
    return linked_trader(
        state, account, session=session, one_try=one_try, lake_path=settings.lake.path
    )


def open_api_broker(
    settings: Settings, portfolio_id: str, *, one_try: bool = False
) -> Broker | None:
    """:func:`open_portfolio_broker` on the API's session, with a state
    connection of its own that lives as long as the broker. The caller
    closes the broker (``close_broker``) when done."""
    state = SqliteState(settings.state.path)
    try:
        broker = open_portfolio_broker(
            settings, state, portfolio_id, session="api", one_try=one_try
        )
    except BaseException:
        state.close()
        raise
    if broker is None:
        state.close()
        return None
    _close_together(broker, state)
    return broker


def _system_broker(settings: Settings, session: BrokerSession, one_try: bool) -> Broker:
    from stonks.core.types import Portfolio
    from stonks.execution.brokers import make_broker

    if one_try:
        brokers = settings.brokers.model_copy(update={"ibkr": _tried_once(settings.brokers.ibkr)})
        settings = settings.model_copy(update={"brokers": brokers})
    return make_broker(settings, Portfolio(cash=0.0), ibkr_role=session)


def _tried_once(config: IbkrBrokerConfig) -> IbkrBrokerConfig:
    """``config`` whose gateway is tried once, with no backoff."""
    return config.model_copy(update={"reconnect_deadline_seconds": 0.0})


def _close_together(broker: Broker, state: SqliteState) -> None:
    """Closing ``broker`` closes ``state`` too. Set on this very object, so
    every capability check (``isinstance`` against the broker protocols)
    still sees the adapter."""
    release = getattr(broker, "close", None)

    def close() -> None:
        try:
            if callable(release):
                release()
        finally:
            state.close()

    setattr(broker, "close", close)  # noqa: B010 - an instance attribute
