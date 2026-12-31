"""Plain sentences for an engine order that did not go through
(REQ-ADV-ROUTER-9).

A broker answers a refused order with its own codes and text. The ledger's
``orders.status_reason`` is read by the portfolio's owner, so it holds one
sentence from ``execution.refusals`` that says why, the same as every other
order path stores. The raw text goes to the log only. The alert, which
stands alone, also names the order (:func:`refused_words`).

:func:`notify_engine_reject` tells the owner, once per ticker, side and
day, since an intraday book can decide the same order every minute.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import quote

from stonks.core.types import OrderSide
from stonks.execution.brokers.base import OrderState
from stonks.execution.refusals import NO_REASON, SENTENCES, refusal_sentence
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.engine.order_words")


#: How a refusal by the engine's own price band starts (``price_collar.py``).
PRICE_BAND_PREFIX = "price band: "


@dataclass(frozen=True)
class RejectedOrder:
    """One refused order, for the owner."""

    client_id: str
    side: OrderSide
    ticker: str
    #: What to tell the owner: the order, and why it was refused.
    reason: str


def refused_words(side: str, ticker: str, why: str | None) -> str:
    """The alert for an order that did not go through: which one, then
    ``why`` (the sentence in ``orders.status_reason``, or a broker's raw
    words). The engine's own price band stopped it before it was sent."""
    sentence = refusal_sentence(why)
    if sentence == SENTENCES["price_band"]:
        return sentence.replace("this order", f"this order to {side} {ticker}", 1)
    return f"The broker refused this order to {side} {ticker}. {sentence}"


def ended_words(side: str, ticker: str, state: OrderState) -> str | None:
    """Why an order the broker ended shows as ended (``None``: it did not
    end early)."""
    if state == "rejected":
        return NO_REASON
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
