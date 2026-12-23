"""One dated futures contract, vendor neutral (REQ-LEAD-FUT-1).

A future is priced only when everything that turns its quote into money
and tells when it must be gone is known: the multiplier, the price step,
the currency, the trading session, the first notice day, the last trade
day and the settlement type. :meth:`FuturesContract.missing` names what is
not, and :meth:`FuturesContract.priceable` is false while anything is
missing, so a backtest, a paper book or a valuation gives such a contract
no price at all rather than a wrong one.

A cash-settled contract has no delivery, so its first notice day is its
last trade day. The exchange's initial margin per contract is kept too.
Sizing needs it (REQ-LEAD-FUT-3) but a price does not.

Research and paper only. Live futures are an open owner question (LEAD6).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, fields
from datetime import date
from typing import Literal

from stonks.core.instruments import InstrumentSpec
from stonks.core.types import AssetClass

__all__ = ["PRICE_FIELDS", "FuturesContract", "FuturesSettlement", "priceable"]

FuturesSettlement = Literal["cash", "physical"]

#: The fields a contract needs before it gets a price, in the order a
#: person reads them.
PRICE_FIELDS: tuple[str, ...] = (
    "multiplier",
    "tick_size",
    "currency",
    "session",
    "first_notice",
    "last_trade",
    "settlement",
)


def _positive(value: float | None) -> bool:
    return value is not None and math.isfinite(value) and value > 0


@dataclass(frozen=True)
class FuturesContract:
    """One dated contract, such as ``ESH27`` (``root`` ``ES``)."""

    symbol: str
    root: str
    asset_class: AssetClass = "equity"
    exchange: str | None = None
    multiplier: float | None = None
    tick_size: float | None = None
    currency: str | None = None
    #: The exchange calendar code of its trading session, e.g. ``CMES``.
    session: str | None = None
    first_notice: date | None = None
    last_trade: date | None = None
    settlement: FuturesSettlement | None = None
    #: Money the exchange asks per contract to open one, in ``currency``.
    initial_margin: float | None = None

    def __post_init__(self) -> None:
        if not self.symbol or not self.root:
            raise ValueError("a futures contract needs a symbol and a root")
        for name in ("multiplier", "tick_size", "initial_margin"):
            value = getattr(self, name)
            if value is not None and not _positive(value):
                raise ValueError(f"{name} must be positive, got {value}")

    def missing(self) -> tuple[str, ...]:
        """The fields in :data:`PRICE_FIELDS` that are not known."""
        return tuple(
            name
            for name in PRICE_FIELDS
            if getattr(self, name) is None or getattr(self, name) == ""
        )

    @property
    def priceable(self) -> bool:
        return not self.missing()

    @property
    def deadline(self) -> date:
        """The earlier of the first notice day and the last trade day: the
        day a holder must be out by. Only for a priceable contract."""
        if self.first_notice is None or self.last_trade is None:
            raise ValueError(f"{self.symbol} has no first notice or last trade day")
        return min(self.first_notice, self.last_trade)

    @property
    def notional_per_point(self) -> float:
        """Money per one point of price (the multiplier)."""
        if self.multiplier is None:
            raise ValueError(f"{self.symbol} has no multiplier")
        return self.multiplier

    def notional(self, quantity: float, price: float) -> float:
        """The full contract value of ``quantity`` contracts at ``price``."""
        return quantity * price * self.notional_per_point

    def to_instrument(self) -> InstrumentSpec:
        """The :class:`InstrumentSpec` of a priceable contract."""
        if not self.priceable:
            raise ValueError(f"{self.symbol} is missing {', '.join(self.missing())}")
        assert self.multiplier is not None and self.tick_size is not None
        assert self.currency is not None
        return InstrumentSpec(
            symbol=self.symbol,
            asset_class=self.asset_class,
            kind="future",
            currency=self.currency,
            exchange=self.exchange,
            tick_size=self.tick_size,
            multiplier=self.multiplier,
            underlying=self.root,
            expiry=self.last_trade,
            settlement=self.settlement,
        )

    def to_row(self) -> dict[str, object]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


def priceable(
    contracts: Iterable[FuturesContract],
) -> tuple[list[FuturesContract], dict[str, tuple[str, ...]]]:
    """``(contracts that may get a price, {symbol: missing fields})``."""
    ok: list[FuturesContract] = []
    refused: dict[str, tuple[str, ...]] = {}
    for contract in contracts:
        missing = contract.missing()
        if missing:
            refused[contract.symbol] = missing
        else:
            ok.append(contract)
    return ok, refused
