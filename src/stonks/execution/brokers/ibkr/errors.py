"""IBKR error codes onto our broker exceptions (roadmap 19.2).

``docs/design/live-trading.md`` section 2 lists the codes that matter. Only
this module knows them. :func:`classify` names what a code means and
:func:`to_broker_error` turns a client error into the exception the rest of
Stonks handles:

- an outage (502, 504, 1100, a closed socket, a timeout) is a
  ``BrokerUnavailableError``: the book skips and alerts;
- a competing session (10197) is one too, with the cause in the text;
- a rejection (201, 110 and the other order errors) is an
  ``OrderRejectedError`` with IBKR's text, and with the plain reason from
  :data:`REFUSAL_REASONS` when the code alone says it.
"""

from __future__ import annotations

import re
from typing import Literal

from stonks.execution.brokers.base import (
    BrokerError,
    BrokerUnavailableError,
    OrderRejectedError,
)
from stonks.execution.brokers.ibkr.client import IbApiError, IbConnectionError
from stonks.execution.refusals import RefusalReason

ErrorKind = Literal[
    "unavailable",
    "link_lost",
    "link_restored",
    "competing_session",
    "info",
    "rejected",
    "bad_tick",
    "no_market_data",
    "duplicate_order_id",
    "not_found",
    "other",
]

#: The codes the adapter reacts to. Anything else is ``other``.
ERROR_KINDS: dict[int, ErrorKind] = {
    502: "unavailable",  # could not connect
    504: "unavailable",  # not connected
    326: "unavailable",  # the client id is already in use
    1100: "link_lost",  # the gateway lost its link to IBKR
    1101: "link_restored",  # restored, market data lost
    1102: "link_restored",  # restored, data kept
    2103: "info",  # a market data farm is broken (it reconnects itself)
    2104: "info",  # market data farm OK
    2105: "info",  # historical data farm broken
    2106: "info",  # historical data farm OK
    2107: "info",
    2108: "info",
    2158: "info",  # sec-def data farm OK
    10197: "competing_session",
    201: "rejected",  # order rejected
    202: "rejected",  # order cancelled (with a reason)
    203: "rejected",  # the security is not allowed for this account
    110: "bad_tick",  # the price does not fit the minimum tick
    354: "no_market_data",  # no market data subscription
    10167: "no_market_data",  # delayed data shown instead
    10168: "no_market_data",
    309: "no_market_data",  # too many market depth requests at once
    10089: "no_market_data",  # the data needs its own subscription for the API
    10090: "no_market_data",  # part of the data is not subscribed
    10092: "no_market_data",  # no market depth for this contract
    103: "duplicate_order_id",
    135: "not_found",  # no such order id
    161: "not_found",  # cancel of an order that is not open
    200: "not_found",  # no security definition found
}


#: What each order code means for the person who placed the order
#: (REQ-LEAD-BRK-9), from IBKR's published list of message codes
#: (https://interactivebrokers.github.io/tws-api/message_codes.html, read
#: 2026-12-25). IBKR answers a refused order with one of these, at once or
#: on the order's log.
REFUSAL_REASONS: dict[int, RefusalReason] = {
    109: "price_too_far",
    110: "price_step",
    111: "order_type",
    113: "order_type",
    116: "not_offered",
    152: "order_type",
    154: "halted",
    163: "price_too_far",
    168: "price_step",
    200: "not_offered",
    203: "not_allowed",
    325: "order_type",
    328: "order_type",
    355: "size_step",
    382: "price_too_far",
    383: "too_large",
    387: "order_type",
    388: "too_small",
    392: "not_offered",
    404: "no_short",
    412: "not_offered",
    426: "not_enough_shares",
    434: "incomplete",
    435: "no_account",
    436: "no_account",
    10015: "api_off",
}
#: Codes that carry the reason in their text ("Order rejected - Reason: ...").
SAYS_WHY_IN_TEXT = frozenset({201, 202})


def refusal_reason(code: int | None) -> RefusalReason | None:
    """Why an order was refused, when the code alone says it."""
    return None if code is None else REFUSAL_REASONS.get(code)


class OrderOwnedElsewhereError(BrokerError):
    """IBKR lets only the API client that placed an order (or the master
    client) cancel it, and that client id is busy (roadmap 19.17)."""


def classify(code: int) -> ErrorKind:
    return ERROR_KINDS.get(code, "other")


def is_info(code: int) -> bool:
    """A notice that is never an error (farm OK, link restored)."""
    return classify(code) in ("info", "link_restored")


#: What IBKR says when it will not take an order's time in force or the
#: opening auction (a paper account often does not simulate it).
_AUCTION_WORDS = re.compile(
    r"\b(opg|opening auction|auction|time in force|time-in-force|tif)\b", re.IGNORECASE
)


def refuses_auction(exc: IbApiError) -> bool:
    """IBKR rejected an order for its opening-auction time in force, not for
    funds, permissions or the price (REQ-EXEC-BRK-19)."""
    return classify(exc.code) in ("rejected", "other") and bool(
        _AUCTION_WORDS.search(exc.message or "")
    )


def to_broker_error(exc: BaseException, *, action: str) -> BrokerError:
    """The broker exception for a client failure during ``action``."""
    if isinstance(exc, IbConnectionError):
        return BrokerUnavailableError(f"IB Gateway not reachable during {action}: {exc}")
    if isinstance(exc, TimeoutError):
        return BrokerUnavailableError(f"IB Gateway did not answer {action} in time")
    if isinstance(exc, IbApiError):
        kind = classify(exc.code)
        text = f"IBKR {exc.code} during {action}: {exc.message}"
        if kind in ("unavailable", "link_lost"):
            return BrokerUnavailableError(text)
        if kind == "competing_session":
            return BrokerUnavailableError(
                f"{text}. Someone logged in with the gateway's username elsewhere "
                "(TWS, the web portal or the phone app). Use a separate username for the API."
            )
        if kind in ("rejected", "bad_tick"):
            return OrderRejectedError(text, reason=refusal_reason(exc.code))
        return BrokerError(text)
    return BrokerError(f"IBKR {action} failed: {type(exc).__name__}: {exc}")
