"""The broker's part of a manual order preview, as the API shows it, and the
deadline a preview at a broker keeps (REQ-EXEC-MAN-11, MAN-12, MAN-19)."""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel, Field

from stonks.app.serialize import UtcDatetime
from stonks.app.upstream import UpstreamUnavailable, call_upstream
from stonks.execution.brokers.base import BrokerUnavailableError
from stonks.production.manual_preview import BrokerPreview


class BrokerQuoteView(BaseModel):
    """The broker's latest quote for the ticker."""

    bid: float | None
    ask: float | None
    last: float | None
    as_of: UtcDatetime
    delayed: bool = Field(description="Not a real-time price: the data feed runs late.")
    currency: str | None = Field(default=None, description="The instrument's own currency.")


class MarginUseView(BaseModel):
    """The margin and buying power the order would use, from the broker's
    what-if."""

    currency: str = Field(
        description="The portfolio's currency, or the account's when no FX rate is stored."
    )
    initial_margin_change: float
    maintenance_margin_change: float
    buying_power: float | None = Field(default=None, description="Before the order.")
    buying_power_used: float | None = Field(
        default=None, description="What the order takes. 0 when it frees buying power."
    )
    buying_power_after: float | None = None


class DepthView(BaseModel):
    """The order against the broker's order book at the time shown. Prices
    are in the instrument's own currency."""

    bid: float
    ask: float
    spread: float
    spread_bps: float
    levels: int = Field(description="Price levels the order takes, at most 10.")
    quantity: float = Field(description="What those levels fill of the order.")
    beyond: float = Field(description="What is left of the order after them.")
    average_price: float
    worst_price: float
    cost: float = Field(description="Paid over the middle of the spread, for the filled part.")
    cost_bps: float
    currency: str | None = None
    as_of: UtcDatetime


class BrokerPreviewView(BaseModel):
    """What the broker says about the order. Nothing was sent."""

    quote: BrokerQuoteView | None = Field(
        default=None, description="null: the broker gave no quote."
    )
    commission: float | None = Field(default=None, description="The broker's own estimate.")
    commission_currency: str | None = None
    margin: MarginUseView | None = None
    warning: str | None = Field(default=None, description="The broker's warning on the order.")
    note: str | None = Field(default=None, description="Why the cost or margin is missing.")
    depth: DepthView | None = Field(
        default=None,
        description="Filling the order through the order book. null: the login has no market "
        "depth, or no book of the last 5 seconds.",
    )


class BrokerSilentError(UpstreamUnavailable):
    """503 ``upstream_unavailable``: a preview the broker did not answer in
    time. A preview never sends an order, and the message says so."""

    def __init__(self) -> None:
        super().__init__("The broker")
        self.args = ("The broker did not answer. Nothing was sent. Try again in a minute.",)


def broker_preview_view(preview: BrokerPreview) -> BrokerPreviewView:
    quote, margin = preview.quote, preview.margin
    return BrokerPreviewView(
        quote=BrokerQuoteView(
            bid=quote.bid,
            ask=quote.ask,
            last=quote.last,
            as_of=quote.as_of,
            delayed=quote.delayed,
            currency=preview.quote_currency,
        )
        if quote is not None
        else None,
        commission=preview.commission,
        commission_currency=preview.commission_currency,
        margin=MarginUseView(
            currency=margin.currency,
            initial_margin_change=margin.initial_margin_change,
            maintenance_margin_change=margin.maintenance_margin_change,
            buying_power=margin.buying_power,
            buying_power_used=margin.buying_power_used,
            buying_power_after=margin.buying_power_after,
        )
        if margin is not None
        else None,
        warning=preview.warning,
        note=preview.note,
        depth=_depth_view(preview),
    )


def _depth_view(preview: BrokerPreview) -> DepthView | None:
    found = preview.depth
    if found is None:
        return None
    return DepthView(
        bid=found.bid,
        ask=found.ask,
        spread=found.spread,
        spread_bps=found.spread_bps,
        levels=found.levels,
        quantity=found.quantity,
        beyond=found.beyond,
        average_price=found.average_price,
        worst_price=found.worst_price,
        cost=found.cost,
        cost_bps=found.cost_bps,
        currency=preview.quote_currency,
        as_of=found.as_of,
    )


def within_broker_deadline[T](fn: Callable[[], T], *, timeout: float) -> T:
    """``fn()`` (a preview: it writes and sends nothing) within ``timeout``
    seconds, else :class:`BrokerSilentError`. A late answer is dropped."""
    try:
        return call_upstream("broker", fn, timeout=timeout)
    except (UpstreamUnavailable, BrokerUnavailableError):
        raise BrokerSilentError from None
