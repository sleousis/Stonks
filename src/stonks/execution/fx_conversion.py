"""Currency conversion before a buy (REQ-EXEC-SAFE-16).

The first live account holds EUR (IBKR Ireland) and buys US stocks. With
the profile's ``fx_policy = "convert"``, a buy in a currency the account
holds too little of is funded by a conversion just before it goes out:

1. The ticket (account rule ``fx_funding``) shows the conversion and its
   estimated cost before anyone approves it (:func:`plan_conversion`,
   :func:`conversion_note`).
2. The broker converts the missing amount, plus a small buffer for the
   price to move by the open, right before it sends the buy
   (``IbkrBroker``). A buy whose conversion did not fill is not sent.

Everything here is pure: no broker, no lake. Costs are IBKR's published
FX rates by default (0.2 basis points of the value, at least 2 in the
account's currency) plus a spread estimate. They are estimates and the
ticket says "about".
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "ConversionPlan",
    "FxConversionSettings",
    "FxFunding",
    "conversion_note",
    "max_foreign_for",
    "needs_by_currency",
    "pair_for",
    "plan_conversion",
]


class FxConversionSettings(BaseModel):
    """How a conversion before a buy is sized and costed."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    #: Convert this much more than the buy needs at its decision price, so
    #: a higher open still fits (the rest stays as cash in that currency).
    buffer: float = Field(default=0.01, ge=0.0, le=0.2)
    #: The broker's commission on the converted value, in basis points.
    commission_bps: float = Field(default=0.2, ge=0.0, le=100.0)
    #: The smallest commission per conversion, in the account's currency.
    commission_min: float = Field(default=2.0, ge=0.0)
    #: The expected spread paid on the rate, in basis points.
    spread_bps: float = Field(default=1.0, ge=0.0, le=500.0)
    #: How long the broker waits for the conversion to fill before it
    #: gives up on the buy (seconds).
    fill_wait_seconds: float = Field(default=20.0, ge=0.0, le=300.0)


@dataclass(frozen=True)
class FxFunding:
    """What a broker needs to convert before a buy: the account's base
    currency, the sizing settings, a rate to fall back on when the broker
    has no quote (``(source, target) -> units of target per source``,
    from the lake), and where each conversion is recorded (the audit log,
    never pruned: REQ-EXEC-ORD-11)."""

    base_currency: str
    settings: FxConversionSettings = field(default_factory=FxConversionSettings)
    fallback_rate: Callable[[str, str], float | None] | None = None
    record: Callable[[Mapping[str, Any]], object] | None = None


@dataclass(frozen=True)
class ConversionPlan:
    """One conversion: ``base_amount`` of ``base`` into ``foreign_amount``
    of ``foreign`` at ``rate`` (units of ``base`` per one unit of
    ``foreign``), costing about ``cost`` in ``base``."""

    base: str
    foreign: str
    #: What the buy is short of, in the foreign currency.
    shortfall: float
    #: What is converted: the shortfall plus the buffer.
    foreign_amount: float
    #: Units of ``base`` per one unit of ``foreign``.
    rate: float
    base_amount: float
    cost: float

    @property
    def total(self) -> float:
        """What the conversion takes from the base currency, cost included."""
        return self.base_amount + self.cost


def _cost(base_amount: float, settings: FxConversionSettings) -> float:
    commission = max(base_amount * settings.commission_bps / 1e4, settings.commission_min)
    return commission + base_amount * settings.spread_bps / 1e4


def plan_conversion(
    shortfall: float,
    *,
    base: str,
    foreign: str,
    rate: float,
    settings: FxConversionSettings,
) -> ConversionPlan:
    """The conversion that covers ``shortfall`` (foreign currency) with the
    buffer, at ``rate`` units of ``base`` per unit of ``foreign``."""
    if not (math.isfinite(rate) and rate > 0):
        raise ValueError(f"an FX rate must be positive, got {rate!r}")
    short = max(shortfall, 0.0)
    foreign_amount = short * (1.0 + settings.buffer)
    base_amount = foreign_amount * rate
    return ConversionPlan(
        base=base.upper(),
        foreign=foreign.upper(),
        shortfall=short,
        foreign_amount=foreign_amount,
        rate=rate,
        base_amount=base_amount,
        cost=_cost(base_amount, settings) if short > 0 else 0.0,
    )


def needs_by_currency(needs: Iterable[tuple[str, float]], *, base: str) -> dict[str, float]:
    """What a batch of buys needs in each currency other than ``base``,
    summed, so a plan date converts at most once per currency
    (REQ-LEAD-COST-3). ``needs`` holds ``(currency, amount)`` pairs."""
    home = base.upper()
    out: dict[str, float] = {}
    for currency, amount in needs:
        cur = currency.upper()
        if cur == home or not (math.isfinite(amount) and amount > 0):
            continue
        out[cur] = out.get(cur, 0.0) + amount
    return dict(sorted(out.items()))


def max_foreign_for(base_cash: float, *, rate: float, settings: FxConversionSettings) -> float:
    """The largest shortfall (foreign currency) ``base_cash`` can convert,
    buffer and cost included. 0 when it cannot even pay the minimum."""
    if base_cash <= 0 or not (math.isfinite(rate) and rate > 0):
        return 0.0
    c = settings.commission_bps / 1e4
    s = settings.spread_bps / 1e4
    # B + max(cB, m) + sB <= A  <=>  B(1+c+s) <= A  and  B(1+s) + m <= A
    base_amount = min(base_cash / (1 + c + s), (base_cash - settings.commission_min) / (1 + s))
    if base_amount <= 0:
        return 0.0
    return base_amount / rate / (1.0 + settings.buffer)


def conversion_note(plan: ConversionPlan) -> str:
    """The ticket's line for a conversion, in plain words."""
    return (
        f"converts about {plan.base_amount:,.2f} {plan.base} to "
        f"{plan.foreign_amount:,.2f} {plan.foreign} before the buy "
        f"(1 {plan.foreign} = {plan.rate:.4f} {plan.base}); "
        f"estimated cost {plan.cost:,.2f} {plan.base}"
    )


#: The order of precedence for which currency comes first in a pair, as
#: the interbank market writes it (EUR.USD, GBP.USD, USD.JPY, EUR.GBP).
_PAIR_ORDER = ("EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF")


def pair_for(a: str, b: str) -> tuple[str, str]:
    """``(first, second)``: how the market quotes the pair of ``a`` and
    ``b`` (``pair_for("USD", "EUR") == ("EUR", "USD")``). Currencies not in
    the list come after it, alphabetically."""
    a, b = a.upper(), b.upper()
    if a == b:
        raise ValueError(f"no pair of {a} with itself")

    def rank(c: str) -> tuple[int, str]:
        return (_PAIR_ORDER.index(c) if c in _PAIR_ORDER else len(_PAIR_ORDER), c)

    return (a, b) if rank(a) <= rank(b) else (b, a)
