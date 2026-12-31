"""What the broker says about a manual order before it is sent
(REQ-EXEC-MAN-11, REQ-EXEC-MAN-12).

A preview of a book at a broker carries the broker's own answers next to
Stonks' estimate:

- the **commission, margin and buying power** the order will use, from the
  broker's what-if (``MarginPreviewer``), in the book's currency at the
  day's FX rate. Nothing is transmitted. An amount with no rate keeps its
  own currency and says which one;
- the **latest quote** (bid, ask, last, and whether it is delayed) next to
  the lake's close the order was checked at. The quote is the one the live
  safeguards just read, so the broker is asked once;
- the **order against the order book**, when the login has market depth: the
  spread and what filling the order through the levels costs
  (:mod:`stonks.execution.depth`).

Each part is optional: a broker without the capability or a failed answer
leaves its part out with a plain reason, and the preview still stands on
its own checks. Only an account that cannot be read at all fails it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from stonks.core.protocols import Broker
from stonks.core.types import Order
from stonks.execution.brokers.base import (
    LiveAccountState,
    MarginPreview,
    MarginPreviewer,
    OrderBook,
    Quote,
)
from stonks.execution.depth import FillCost, fill_cost, read_book
from stonks.fx import load_fx_rates
from stonks.fx.units import instrument_currencies
from stonks.logging import get_logger
from stonks.production.live.context import LiveContext

_log = get_logger("stonks.production.manual_preview")

#: ``(amount, its currency) -> (amount, currency)``, the book's currency
#: when a rate is stored.
_ToBook = Callable[[float, str], tuple[float, str]]

NO_WHAT_IF = "This broker gives no cost or margin preview, so the costs are Stonks' own estimate."
WHAT_IF_FAILED = (
    "The broker could not preview this order, so the costs are Stonks' own estimate"
    " and the margin is not known."
)


@dataclass(frozen=True)
class MarginUse:
    """What the order takes from the account. ``currency`` is the book's,
    or the account's own when no FX rate is stored."""

    currency: str
    initial_margin_change: float
    maintenance_margin_change: float
    #: The buying power before, what the order uses (0 when it frees some)
    #: and what is left. ``None``: the account could not be read.
    buying_power: float | None = None
    buying_power_used: float | None = None
    buying_power_after: float | None = None


@dataclass(frozen=True)
class BrokerPreview:
    quote: Quote | None
    #: The currency the quote (and the lake's close) is in, when known.
    quote_currency: str | None
    #: The broker's commission for this order, and its currency.
    commission: float | None = None
    commission_currency: str | None = None
    margin: MarginUse | None = None
    #: The broker's own warning about the order.
    warning: str | None = None
    #: Why there is no what-if answer, in plain words.
    note: str | None = None
    #: The order against the broker's order book, when the login has market
    #: depth and the book is fresh (REQ-LEAD-TICK-5).
    depth: FillCost | None = None


def broker_preview(
    broker: Broker,
    order: Order,
    live: LiveContext | None,
    lake: Any,
    *,
    currency: str,
    as_of: date,
) -> BrokerPreview:
    """The broker's answers for ``order`` in a book kept in ``currency``.
    Sends nothing and never raises for a what-if that failed."""
    account = live.account if live is not None else None
    quote = live.quotes.get(order.ticker) if live is not None else None
    book = read_book(broker, order.ticker)
    base = BrokerPreview(
        quote=quote,
        quote_currency=instrument_currencies(lake, [order.ticker]).get(order.ticker),
        depth=_against(book, order) if book is not None else None,
    )
    if not isinstance(broker, MarginPreviewer):
        return replace(base, note=NO_WHAT_IF)
    try:
        answer = broker.what_if(order)
    except Exception as exc:
        _log.warning("manual_preview.what_if_failed", client_id=order.client_id, error=str(exc))
        return replace(base, note=WHAT_IF_FAILED)
    own = account.currency if account is not None else currency
    to_book = _converter(lake, currency, {own, answer.commission_currency or own}, as_of)
    commission: float | None = None
    commission_currency: str | None = None
    if answer.commission is not None:
        commission, commission_currency = to_book(
            answer.commission, answer.commission_currency or own
        )
    return replace(
        base,
        commission=commission,
        commission_currency=commission_currency,
        margin=_margin(answer, account, own, to_book),
        warning=answer.warning,
    )


def _against(book: OrderBook, order: Order) -> FillCost | None:
    """``order`` through the book. A stop waits for its price, so today's
    book says nothing about it."""
    if order.order_type not in ("market", "limit"):
        return None
    limit = order.limit_price if order.order_type == "limit" else None
    return fill_cost(book, order.side, order.quantity, limit)


def _margin(
    answer: MarginPreview, account: LiveAccountState | None, own: str, to_book: _ToBook
) -> MarginUse:
    """The margin change, and the buying power it takes. A margin account's
    buying power is a multiple of its free funds, so the same margin uses
    that multiple of it."""
    initial, currency = to_book(answer.initial_margin_change, own)
    maintenance, _ = to_book(answer.maintenance_margin_change, own)
    if account is None:
        return MarginUse(currency, initial, maintenance)
    leverage = (
        account.buying_power / account.available_funds
        if account.available_funds > 0 and account.buying_power > 0
        else 1.0
    )
    change = answer.initial_margin_change * leverage
    return MarginUse(
        currency=currency,
        initial_margin_change=initial,
        maintenance_margin_change=maintenance,
        buying_power=to_book(account.buying_power, own)[0],
        buying_power_used=to_book(max(change, 0.0), own)[0],
        buying_power_after=to_book(account.buying_power - change, own)[0],
    )


def _converter(lake: Any, target: str, sources: set[str], day: date) -> _ToBook:
    """Amounts into ``target`` at the rate known on ``day`` (P12). Without
    one the amount stays in its own currency: never a guess."""
    foreign = {s for s in sources if s.upper() != target.upper()}
    fx = None
    if foreign:
        try:
            fx = load_fx_rates(lake, {*foreign, target}, end=day)
        except Exception as exc:
            _log.warning("manual_preview.fx_unreadable", error=str(exc))

    def convert(amount: float, source: str) -> tuple[float, str]:
        if source.upper() == target.upper():
            return amount, target
        value = fx.convert(amount, source, target, day) if fx is not None else None
        return (value, target) if value is not None else (amount, source)

    return convert
