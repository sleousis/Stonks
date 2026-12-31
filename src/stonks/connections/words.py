"""What went wrong with a broker connection, as one plain sentence
(REQ-LEAD-BRK-9).

A provider's error names the call, the HTTP status and sometimes the
vendor's own text. That goes to the log and the audit log. People read one
of these sentences instead, the same for every provider. The console shows
them in Greek through its catalogue (``web/src/app/core/i18n/el.json``),
whose keys are these English sentences. A test fails when one has no Greek.
"""

from __future__ import annotations

from stonks.connections.base import (
    KeyCannotTrade,
    ProviderAuthError,
    ProviderError,
    ProviderUnavailable,
    RateLimited,
    UnknownGateway,
)

LOGIN_REFUSED = (
    "The broker did not accept these login details. Check them, then connect the broker again."
)
READ_ONLY_KEY = (
    "The key of this connection can only read. Make one that can also trade at the broker, then"
    " connect it again."
)
SLOW_DOWN = "The broker asked Stonks to wait. Try again in a few minutes."
NO_ANSWER = "The broker did not answer. Try again in a few minutes."
ACCOUNT_GONE = "The broker no longer shows this account on the connection."
REQUEST_REFUSED = "The broker refused this request."
NO_GATEWAY = "Stonks has no gateway with this name. Check the name, or ask your admin."
UNREADABLE = "The broker sent an answer that Stonks could not read. Try again in a few minutes."
NOT_FINISHED = "The connection was not finished at the broker."

SENTENCES = (
    LOGIN_REFUSED,
    READ_ONLY_KEY,
    SLOW_DOWN,
    NO_ANSWER,
    ACCOUNT_GONE,
    REQUEST_REFUSED,
    NO_GATEWAY,
    UNREADABLE,
    NOT_FINISHED,
)


def connection_words(exc: BaseException) -> str:
    """The sentence for a failed provider call. Anything that is not a
    provider's answer keeps its own message."""
    if isinstance(exc, UnknownGateway):
        return NO_GATEWAY
    if isinstance(exc, KeyCannotTrade):
        return READ_ONLY_KEY
    if isinstance(exc, ProviderAuthError):
        return LOGIN_REFUSED
    if isinstance(exc, RateLimited):
        return SLOW_DOWN
    if isinstance(exc, ProviderUnavailable):
        return NO_ANSWER
    if isinstance(exc, ProviderError):
        if exc.status == 404:
            return ACCOUNT_GONE
        refused = exc.status is not None and 400 <= exc.status < 500
        return REQUEST_REFUSED if refused else UNREADABLE
    return str(exc)


__all__ = [
    "ACCOUNT_GONE",
    "LOGIN_REFUSED",
    "NOT_FINISHED",
    "NO_ANSWER",
    "NO_GATEWAY",
    "READ_ONLY_KEY",
    "REQUEST_REFUSED",
    "SENTENCES",
    "SLOW_DOWN",
    "UNREADABLE",
    "connection_words",
]
