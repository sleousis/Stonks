"""What a book may trade (REQ-EXEC-MAN-16): its asset classes and markets.

``asset_classes`` (``equity``, ``crypto``, ``commodity``, ``bond``) and
``markets`` (the code at the end of a ticker, ``US`` in ``AAPL.US``) each
list what the book may open. ``None`` is no limit. An order that opens or
grows a position outside them is dropped. A ticker whose asset class the
lake does not know is dropped too while ``asset_classes`` is set, since
nobody can say it belongs. Closing orders always pass (P28), so a book can
leave what it held before the limit was set.

The owner sets it per portfolio (``app.portfolio_access``) and it applies to
every order of the book: strategies, manual orders and rebalance plans.
Overrides only narrow it: two lists merge to what both allow.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator

from stonks.core.instruments import market_of
from stonks.core.types import AssetClass, Order
from stonks.production.rules import OrderRule, Recorder, RiskBook, RiskContext, register_rule
from stonks.production.rules._common import is_opening, settings_of


class TradableScopeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: ``None``: every asset class. Empty: none (what a merge can leave).
    asset_classes: tuple[AssetClass, ...] | None = None
    #: ``None``: every market.
    markets: tuple[str, ...] | None = None

    @field_validator("asset_classes", mode="after")
    @classmethod
    def _sorted_classes(cls, value: tuple[AssetClass, ...] | None) -> Any:
        return None if value is None else tuple(sorted(set(value)))

    @field_validator("markets", mode="after")
    @classmethod
    def _sorted_markets(cls, value: tuple[str, ...] | None) -> Any:
        if value is None:
            return None
        return tuple(sorted({m.strip().upper() for m in value if m.strip()}))

    @property
    def active(self) -> bool:
        return self.asset_classes is not None or self.markets is not None


def both_allow(a: tuple[str, ...] | None, b: tuple[str, ...] | None) -> tuple[str, ...] | None:
    """The tighter of two lists: what both allow (``None`` allows all)."""
    if a is None:
        return b
    if b is None:
        return a
    upper = {x.upper() for x in b}
    return tuple(x for x in a if x.upper() in upper)


def outside_scope(
    ticker: str, asset_classes: Mapping[str, str], settings: TradableScopeSettings | None
) -> str | None:
    """Why ``ticker`` is outside the book's scope, or ``None``."""
    if settings is None or not settings.active:
        return None
    if settings.asset_classes is not None:
        allowed = ", ".join(settings.asset_classes) or "nothing"
        # An option counts as its underlying.
        found = asset_classes.get(ticker) or asset_classes.get(ticker.split(":", 1)[0])
        if found is None:
            return f"{ticker} has no known asset class, and this portfolio trades only {allowed}"
        if found not in settings.asset_classes:
            return f"{ticker} is {found}, and this portfolio trades only {allowed}"
    if settings.markets is not None:
        market = market_of(ticker)
        if market not in settings.markets:
            allowed = ", ".join(settings.markets) or "none"
            return f"{ticker} trades on market {market}, and this portfolio trades only {allowed}"
    return None


@register_rule
class TradableScope(OrderRule):
    name = "tradable_scope"
    order = 3

    def enabled(self, policy: Any) -> bool:
        settings = settings_of(policy, self.name)
        return settings is not None and settings.active

    def check(
        self, order: Order, qty: float, book: RiskBook, ctx: RiskContext, record: Recorder
    ) -> float | None:
        if not is_opening(order, book.positions):
            return qty
        why = outside_scope(order.ticker, ctx.asset_classes, settings_of(ctx.policy, self.name))
        if why is None:
            return qty
        record(order, self.name, 0.0, why)
        return None
