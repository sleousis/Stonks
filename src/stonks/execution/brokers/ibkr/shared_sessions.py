"""One gateway session per API client id in this process, shared by every
broker that needs it.

IBKR lets one session hold a client id. The default portfolio's broker and
the accounts linked to the same gateway use the same ids (tick 11, api 16),
so a second session of this process would be refused (326) for as long as
the first is open. Here they borrow one: :func:`shared` wraps a client
factory, and :func:`~stonks.execution.brokers.ibkr.factory.connect_ibkr`
wraps the one it is given, for its own session and for the short ones that
cancel another client's order.

The session closes when its last borrower closes, so no process keeps an id
another one is waiting for.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any, cast

from stonks.execution.brokers.ibkr.client import IbClient, IbEndpoint
from stonks.execution.brokers.ibkr.efficiency import OPTIONAL_CALLS
from stonks.logging import get_logger

_log = get_logger("stonks.execution.brokers.ibkr.shared_sessions")

ClientFactory = Callable[[IbEndpoint], IbClient]
_Key = tuple[str, int, int, ClientFactory]


class _Session:
    def __init__(self, client: IbClient) -> None:
        self.client = client
        self.borrowers = 0


_sessions: dict[_Key, _Session] = {}
#: Held while a session closes too: who asks for its id next waits, and never
#: meets the old socket (326).
_lock = threading.Lock()


class BorrowedClient:
    """One borrower's view of a shared ``IbClient``. ``close`` gives the
    session back and ends it when nobody else has it. It connects within the
    deadline its own borrower asked for, whoever opened the session first:
    the kill switch tries a dead gateway once, a scheduled job waits for it
    to come back."""

    def __init__(self, key: _Key, session: _Session, deadline: float) -> None:
        self._key = key
        self._session = session
        self._deadline = deadline
        self._closed = False
        # own attributes, so ``isinstance`` against the protocols sees them
        for name in OPTIONAL_CALLS:
            if hasattr(session.client, name):
                setattr(self, name, getattr(session.client, name))

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._session.client, name)

    def connect(self) -> None:
        client = self._session.client
        within = getattr(client, "connect_within", None)
        if callable(within):
            within(self._deadline)
        else:
            client.connect()

    def disconnect(self) -> None:
        """A borrower never cuts the others off."""
        self.close()

    def close(self) -> None:
        with _lock:
            if self._closed:
                return
            self._closed = True
            session = self._session
            session.borrowers -= 1
            if session.borrowers or _sessions.get(self._key) is not session:
                return
            del _sessions[self._key]
            _end(session.client)


def shared(factory: ClientFactory) -> ClientFactory:
    """``factory`` whose clients are borrowed: one session per host, port and
    client id."""

    def borrow(endpoint: IbEndpoint) -> IbClient:
        key = (endpoint.host, endpoint.port, endpoint.client_id, factory)
        with _lock:
            session = _sessions.get(key)
            if session is None:
                session = _sessions[key] = _Session(factory(endpoint))
            session.borrowers += 1
        return cast(IbClient, BorrowedClient(key, session, endpoint.reconnect_deadline))

    return borrow


def reset_sessions() -> None:
    """Close and forget every shared session (tests, shutdown)."""
    with _lock:
        sessions = list(_sessions.values())
        _sessions.clear()
        for session in sessions:
            try:
                _end(session.client)
            except Exception as exc:  # a dead session must not block the others
                _log.warning("ibkr.session_close_failed", error=type(exc).__name__)


def _end(client: IbClient) -> None:
    close = getattr(client, "close", None)
    if callable(close):
        close()
    else:
        client.disconnect()


__all__ = ["BorrowedClient", "ClientFactory", "reset_sessions", "shared"]
