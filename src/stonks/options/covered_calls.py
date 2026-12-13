"""Covered call yield on held shares (REQ-ADV-OPTVIEW-8, design s7).

For one underlying a trader holds, :func:`covered_call_yield` picks the
call nearest a stated delta and days to expiry from the stored chain (the
same liquid-quote filters as the strategies, :class:`LegSelector`) and
reports what selling it would pay:

- ``premium``: the call's bid per share, what a sale would get now;
- ``premium_yield``: the premium over the spot;
- ``annualized_yield``: that yield times ``365 / days`` (simple, no
  compounding);
- ``contracts``: how many contracts the shares cover, and ``income`` the
  premium of all of them.

Research only: nothing here places an order.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Literal

from stonks.options.chain import ChainSnapshot
from stonks.options.market import PricingMarket
from stonks.options.selector import LegSelector

CoveredCallStatus = Literal["ok", "too_few_shares", "no_call"]


@dataclass(frozen=True)
class CoveredCallYield:
    underlying: str
    shares: float
    as_of: date
    status: CoveredCallStatus
    spot: float | None = None
    contracts: int = 0
    contract_id: str | None = None
    strike: float | None = None
    expiry: date | None = None
    days: int | None = None
    delta: float | None = None
    premium: float | None = None
    premium_yield: float | None = None
    annualized_yield: float | None = None
    income: float = 0.0


def covered_call_yield(
    chain: ChainSnapshot,
    shares: float,
    *,
    delta: float = 0.30,
    dte: int = 30,
    selector: LegSelector | None = None,
    market: PricingMarket | None = None,
) -> CoveredCallYield:
    """The covered call of ``shares`` of the chain's underlying (see the
    module doc). ``no_call`` when no liquid call with a bid is near the
    targets, ``too_few_shares`` when the shares cover no whole contract
    (the yield is still shown)."""
    pick = selector or LegSelector(market=market)
    quote = pick.by_delta(chain, "call", delta, dte) if chain.spot else None
    if quote is None or not quote.bid or quote.bid <= 0 or not chain.spot:
        return CoveredCallYield(chain.underlying, shares, chain.as_of, "no_call", chain.spot)
    contract = quote.contract
    days = (contract.expiry - chain.as_of).days
    premium = float(quote.bid)
    contracts = max(math.floor(shares / contract.multiplier + 1e-9), 0)
    premium_yield = premium / chain.spot
    return CoveredCallYield(
        underlying=chain.underlying,
        shares=shares,
        as_of=chain.as_of,
        status="ok" if contracts > 0 else "too_few_shares",
        spot=chain.spot,
        contracts=contracts,
        contract_id=contract.contract_id,
        strike=contract.strike,
        expiry=contract.expiry,
        days=days,
        delta=pick.delta(quote, chain.spot),
        premium=premium,
        premium_yield=premium_yield,
        annualized_yield=premium_yield * 365.0 / days if days > 0 else None,
        income=premium * contract.multiplier * contracts,
    )
