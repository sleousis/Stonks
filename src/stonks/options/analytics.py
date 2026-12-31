"""Our own implied vol and Greeks for a chain (roadmap 17.2).

Vendors send Greeks in different units and some send none, so risk uses
Greeks we compute: the vendor's implied vol when it sent one, else the vol
implied by the quote's mark, then the pricing model's Greeks at that vol.
A quote whose vol cannot be found has no Greeks (never a guess) and says
why in ``iv_reason`` (REQ-ADV-OPTVIEW-12).

Every function takes a :class:`~stonks.options.market.PricingMarket`
(Treasury rates to each expiry and the dividends known on the day,
roadmap 17.7). Without one it prices in a flat market of ``rate``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Literal

from stonks.core.options import OptionContract
from stonks.options.chain import ChainSnapshot, OptionQuote
from stonks.options.data.quality import quote_flag
from stonks.options.market import PricingMarket, market_or_flat
from stonks.options.pricing import (
    Greeks,
    PricingInputs,
    PricingModel,
    default_model_for,
    pricing_model,
)
from stonks.options.pricing.base import MIN_VOL
from stonks.options.risk import OptionRiskView

#: Why a quote has no implied vol:
#: ``no_spot`` the underlying has no price that day, ``expired`` no time is
#: left, ``no_two_sided_quote`` no bid and ask to price from,
#: ``below_intrinsic`` the price is at or below what exercise is worth, so
#: no vol explains it, ``no_solution`` no vol in the model's range does.
IvReason = Literal["no_spot", "expired", "no_two_sided_quote", "below_intrinsic", "no_solution"]

#: The reasons in words, for a terminal.
IV_REASON_TEXT: dict[IvReason, str] = {
    "no_spot": "no underlying price",
    "expired": "expired",
    "no_two_sided_quote": "no two-sided quote",
    "below_intrinsic": "at or below intrinsic",
    "no_solution": "no vol fits the price",
}

_MARK_TOLERANCE = 1e-6


@dataclass(frozen=True)
class QuoteAnalytics:
    iv: float | None
    greeks: Greeks | None
    mark: float | None
    #: Set exactly when ``iv`` is ``None``.
    iv_reason: IvReason | None = None


def _unsolved_reason(
    quote: OptionQuote, spot: float, model: PricingModel, base: PricingInputs
) -> IvReason:
    """Why no vol was found. A last trade may stand in for a missing market,
    but when it solves to nothing the missing market is the reason."""
    mark = quote.mark
    if mark is None or not quote.two_sided:
        return "no_two_sided_quote"
    floor = max(quote.contract.intrinsic(spot), model.price(base.with_vol(MIN_VOL)))
    return "below_intrinsic" if mark <= floor + _MARK_TOLERANCE else "no_solution"


def analyze(
    quote: OptionQuote,
    spot: float | None,
    *,
    rate: float = 0.0,
    dividend_yield: float = 0.0,
    model_name: str | None = None,
    market: PricingMarket | None = None,
    with_greeks: bool = True,
) -> QuoteAnalytics:
    """The quote's vol, Greeks and mark. ``with_greeks=False`` leaves the
    Greeks out for a caller that reads only the vol or the mark."""
    mark = quote.mark
    spot = spot or quote.underlying_price
    contract = quote.contract
    if not spot:
        return QuoteAnalytics(None, None, mark, "no_spot")
    if contract.year_fraction(quote.as_of) <= 0:
        return QuoteAnalytics(None, None, mark, "expired")
    model = pricing_model(model_name) if model_name else default_model_for(contract)
    base = market_or_flat(market, rate, dividend_yield).inputs(
        contract, quote.as_of, spot=spot, vol=0.2
    )
    # some vendors send 0 for a vol they could not work out: that is no vol
    iv = quote.iv if quote.iv is not None and math.isfinite(quote.iv) and quote.iv > 0 else None
    # a crossed, one-sided or below-intrinsic market is never solved for a
    # vol (REQ-ADV-OPTDATA-11); the vendor's own vol is still the vendor's
    flag = quote_flag(contract, quote.bid, quote.ask, spot)
    if iv is None and flag is not None:
        reason: IvReason = "below_intrinsic" if flag == "below_intrinsic" else "no_two_sided_quote"
        return QuoteAnalytics(None, None, mark, reason)
    if iv is None and mark is not None:
        iv = model.implied_vol(base, mark)
    if iv is None:
        return QuoteAnalytics(None, None, mark, _unsolved_reason(quote, spot, model, base))
    greeks = model.greeks(base.with_vol(iv)) if with_greeks else None
    return QuoteAnalytics(iv, greeks, mark)


def shown_iv(a: QuoteAnalytics) -> tuple[float | None, IvReason | None]:
    """The vol a person sees, and why there is none. A price at exactly
    intrinsic solves to the bottom of the model's range, which would read as
    0 percent: it shows as no vol. The Greeks keep it, since risk needs the
    delta of a contract that moves like the stock."""
    if a.iv is not None and a.iv <= MIN_VOL:
        return None, "below_intrinsic"
    return a.iv, a.iv_reason


def model_mark(
    contract: OptionContract,
    as_of: date,
    spot: float,
    iv: float | None,
    *,
    rate: float = 0.0,
    market: PricingMarket | None = None,
) -> float:
    """A fallback mark when the day has no quote: the model at the last
    known vol, or the intrinsic value without one."""
    if iv is None or contract.year_fraction(as_of) <= 0:
        return contract.intrinsic(spot)
    inputs: PricingInputs = market_or_flat(market, rate).inputs(contract, as_of, spot=spot, vol=iv)
    return default_model_for(contract).price(inputs)


def risk_view(
    as_of: date,
    chains: Mapping[str, ChainSnapshot],
    spots: Mapping[str, float],
    *,
    contracts: Mapping[str, OptionContract] | None = None,
    marks: Mapping[str, float] | None = None,
    ivs: Mapping[str, float] | None = None,
    groups: Iterable[Mapping[str, float]] = (),
    rate: float = 0.0,
    only: Iterable[str] | None = None,
    market: PricingMarket | None = None,
) -> OptionRiskView:
    """The option risk view of one day: the chain quotes analysed (only the
    contract ids in ``only`` when given, which keeps a backtest fast), plus
    held contracts with no quote priced at the ``marks`` and ``ivs`` given."""
    pricing = market_or_flat(market, rate)
    wanted = None if only is None else set(only)
    all_contracts: dict[str, OptionContract] = dict(contracts or {})
    greeks: dict[str, Greeks] = {}
    out_marks: dict[str, float] = dict(marks or {})
    out_ivs: dict[str, float] = dict(ivs or {})
    for underlying, chain in chains.items():
        spot = spots.get(underlying, chain.spot or 0.0) or None
        for quote in chain:
            cid = quote.contract_id
            if wanted is not None and cid not in wanted:
                continue
            a = analyze(quote, spot, market=pricing)
            all_contracts[cid] = quote.contract
            if a.mark is not None:
                out_marks.setdefault(cid, a.mark)
            if a.iv is not None:
                out_ivs[cid] = a.iv
            if a.greeks is not None:
                greeks[cid] = a.greeks
    for cid, contract in all_contracts.items():
        if cid in greeks:
            continue
        spot = spots.get(contract.underlying)
        iv = out_ivs.get(cid)
        if spot is None or iv is None or contract.year_fraction(as_of) <= 0:
            continue
        greeks[cid] = default_model_for(contract).greeks(
            pricing.inputs(contract, as_of, spot=spot, vol=iv)
        )
    return OptionRiskView(
        as_of=as_of,
        contracts=all_contracts,
        greeks=greeks,
        marks=out_marks,
        ivs=out_ivs,
        spots=dict(spots),
        rate=rate,
        groups=tuple(dict(g) for g in groups),
        market=pricing,
    )


def analyze_chain(
    chain: ChainSnapshot,
    *,
    market: PricingMarket | None = None,
    model_name: str | None = None,
) -> dict[str, QuoteAnalytics]:
    """Our implied vol and Greeks for every quote of one day's chain, by
    contract id, priced in ``market`` (a flat zero rate without one)."""
    pricing = market_or_flat(market)
    return {
        q.contract_id: analyze(q, chain.spot, market=pricing, model_name=model_name) for q in chain
    }
