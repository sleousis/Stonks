"""Delisted holdings in a backtest (P14).

A name that stops trading must leave the book. Left alone it sits frozen at
its last mark for the rest of the run, and the trade ledger never closes
its lot. So the engine settles it for cash on the first bar after its last
bar, once the name is

- on or past ``instruments.delisted_date``, or
- past the end of its membership of ``BacktestConfig.universe_id`` with no
  later bar in the window.

The price depends on why the name delisted, ``instruments.delisting_reason``
(REQ-DATA-ADJ-4, Owner DATA7):

- ``merger``: the deal price ``instruments.delisting_price`` when stored,
  else ``last_close x (1 + merger_return)`` (default 0.0, the last close);
- ``bankruptcy``: ``last_close x (1 + failure_return)``, a heavy loss
  (default -0.5: Shumway 1997 measured about -30 % for NYSE and AMEX
  performance delistings, Shumway and Warther 1999 about -55 % on Nasdaq);
- ``other`` or no reason: ``last_close x (1 + return)`` (default 0.0).

Orders still queued for the name are dropped. Each event is listed in
``BacktestReport.delistings``, and ``stonks.backtest.trades`` closes the
lots at its price.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DelistingReason = Literal["delisted_date", "membership"]
#: Why a name delisted (``instruments.delisting_reason``).
DelistingCause = Literal["merger", "bankruptcy", "other"]
DELISTING_CAUSES: tuple[DelistingCause, ...] = ("merger", "bankruptcy", "other")


class DelistingSettings(BaseModel):
    """``[backtest.delisting]``."""

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    #: Return applied to the last close when a held name delists for a
    #: reason other than a merger or a failure, or for no stored reason
    #: (``-1``: a total loss, ``0``: the last close).
    return_: float = Field(default=0.0, ge=-1.0, alias="return")
    #: A merger with no stored deal price settles at the last close times
    #: ``1 + merger_return``.
    merger_return: float = Field(default=0.0, ge=-1.0)
    #: A bankruptcy settles at the last close times ``1 + failure_return``.
    failure_return: float = Field(default=-0.5, ge=-1.0, le=0.0)

    def settle_price(
        self, last_close: float, cause: DelistingCause | None, deal_price: float | None
    ) -> tuple[float, float]:
        """``(price, return applied)`` for a holding that delisted."""
        if cause == "merger":
            if deal_price is not None and deal_price > 0:
                return deal_price, deal_price / last_close - 1.0
            ret = self.merger_return
        elif cause == "bankruptcy":
            ret = self.failure_return
        else:
            ret = self.return_
        return last_close * (1.0 + ret), ret


@dataclass(frozen=True)
class DelistingRecord:
    """One held position settled because its name delisted."""

    timestamp: datetime
    ticker: str
    #: Signed quantity settled (negative for a short).
    quantity: float
    last_close: float
    delisting_return: float
    #: ``last_close x (1 + delisting_return)``.
    price: float
    #: Cash credited (debited for a short): ``quantity x price``.
    cash_delta: float
    reason: DelistingReason
    #: Why the name delisted, when stored (REQ-DATA-ADJ-4).
    cause: DelistingCause | None = None
    #: Client ids of the queued orders for the name that were dropped.
    dropped_orders: tuple[str, ...] = ()
