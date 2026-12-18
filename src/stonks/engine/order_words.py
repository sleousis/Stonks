"""Plain sentences for an engine order that did not go through
(REQ-ADV-ROUTER-9).

A broker answers a refused order with its own codes and text. The ledger's
``orders.status_reason`` is read by the portfolio's owner, so it holds one
sentence that names the order and says why in plain words. An answer this
module does not know is quoted without its code and with account numbers
hidden. The raw text goes to the log only.

:func:`notify_engine_reject` tells the owner, once per ticker, side and
day, since an intraday book can decide the same order every minute.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import quote

from stonks.core.types import OrderSide
from stonks.execution.brokers.base import OrderState
from stonks.logging import get_logger
from stonks.notify.store import redact_text
from stonks.store.state import SqliteState

_log = get_logger("stonks.engine.order_words")

#: The longest broker text quoted to a person.
QUOTE_MAX = 200

#: ``IBKR 201 during place_order: `` and the like in front of the message.
_CODE = re.compile(r"^\s*(?:IBKR\s+)?\d+(?:\s+during\s+[\w ]+)?\s*:\s*", re.IGNORECASE)
_REASON = re.compile(r"^\s*order rejected\s*-?\s*reason\s*:?\s*", re.IGNORECASE)
_ACCOUNT = re.compile(r"\b[A-Z]{1,3}\d{5,}\b")

#: What the broker's words mean, first match wins.
_WHY: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"insufficient|buying power|available funds|exceeds .*(cash|margin)", re.I),
        "because the account does not have enough money for it",
    ),
    (
        re.compile(r"minimum (price )?(variation|tick)|price does not conform", re.I),
        "because its price does not fit the steps this market trades in",
    ),
    (
        re.compile(r"\b(short|shortable|borrow|locate)\b", re.I),
        "because the shares cannot be sold short now",
    ),
    (
        re.compile(r"not (available or )?allowed|no trading permission|not permitted", re.I),
        "because the account does not allow trading it",
    ),
    (
        re.compile(r"\bhalt(ed)?\b", re.I),
        "because the exchange has halted trading in it",
    ),
)


#: How a refusal by the engine's own price band starts (``price_collar.py``).
PRICE_BAND_PREFIX = "price band: "


@dataclass(frozen=True)
class RejectedOrder:
    """One refused order, for the owner."""

    client_id: str
    side: OrderSide
    ticker: str
    #: The plain sentence, also in ``orders.status_reason``.
    reason: str


def refused_words(side: str, ticker: str, raw: str | None) -> str:
    """Why ``side`` ``ticker`` was refused, as one or two plain sentences:
    by the broker, or by the price band before it was sent."""
    if (raw or "").startswith(PRICE_BAND_PREFIX):
        return (
            f"Stonks did not send this order to {side} {ticker}. Its price moved too far, "
            "or there was no price to check it against."
        )
    head = f"The broker refused this order to {side} {ticker}"
    text = _REASON.sub("", _CODE.sub("", raw or ""))
    for pattern, why in _WHY:
        if pattern.search(text):
            return f"{head} {why}."
    text = _ACCOUNT.sub("(account)", redact_text(" ".join(text.split()))).strip(" .")
    if not text:
        return f"{head}. It gave no reason."
    if len(text) > QUOTE_MAX:
        text = text[: QUOTE_MAX - 3].rstrip() + "..."
    return f'{head}. It said: "{text}".'


def ended_words(side: str, ticker: str, state: OrderState) -> str | None:
    """Why an order the broker ended shows as ended (``None``: it did not
    end early)."""
    if state == "rejected":
        return refused_words(side, ticker, None)
    if state == "cancelled":
        return f"The broker cancelled this order to {side} {ticker} before all of it filled."
    if state == "expired":
        return f"This order to {side} {ticker} expired at the broker before all of it filled."
    return None


def notify_engine_reject(
    state: SqliteState,
    portfolio_id: str,
    order: RejectedOrder,
    *,
    on: date,
    publish: Callable[[Any], Any] | None = None,
) -> None:
    """Tell ``portfolio_id``'s owner about a refused order. Never raises."""
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    try:
        event = Event(
            category="order",
            level="warning",
            urgency="high",
            title="Order refused",
            body=order.reason,
            audience=Audience.owner_of(portfolio_id),
            dedupe_key=(
                f"engine-rejected:{portfolio_id}:{on.isoformat()}:{order.ticker}:{order.side}"
            ),
            # the runbook section, whose button opens this order
            deep_link=f"/help/runbooks?order={quote(order.client_id, safe='')}#refused-order",
            portfolio_id=portfolio_id,
        )
        (publish or configured_router(state).publish)(event)
    except Exception as exc:  # the rejection is in the ledger either way
        _log.error("engine.reject_alert_failed", portfolio_id=portfolio_id, error=str(exc))
