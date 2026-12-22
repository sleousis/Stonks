"""The market a contract is priced in (roadmap 17.7).

:class:`PricingMarket` pairs a :class:`~stonks.options.rates.RateCurve`
with a :class:`~stonks.options.dividends.DividendForecast` and builds the
:class:`~stonks.options.pricing.PricingInputs` of a contract on a pricing
day: the zero rate at its expiry and the dividend yield until its expiry.
Chains, Greeks, implied vol, risk and the options backtest all take one,
so no caller passes a flat rate by hand. ``PricingMarket.flat`` is the old
behaviour (one rate, one yield).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date

from stonks.core.options import OptionContract
from stonks.options.dividends import DividendForecast, FlatDividendYield, NoDividends
from stonks.options.pricing import PricingInputs
from stonks.options.rates import FlatRateCurve, RateCurve, TreasuryRateCurve


@dataclass(frozen=True)
class PricingMarket:
    rates: RateCurve = field(default_factory=FlatRateCurve)
    dividends: DividendForecast = field(default_factory=NoDividends)

    @classmethod
    def flat(cls, rate: float = 0.0, dividend_yield: float = 0.0) -> PricingMarket:
        dividends: DividendForecast = (
            FlatDividendYield(dividend_yield) if dividend_yield else NoDividends()
        )
        return cls(FlatRateCurve(rate), dividends)

    def rate(self, contract: OptionContract, as_of: date) -> float:
        """The zero rate from ``as_of`` to the contract's expiry."""
        return self.rates.zero_rate(as_of, contract.year_fraction(as_of))

    def inputs(
        self, contract: OptionContract, as_of: date, *, spot: float, vol: float
    ) -> PricingInputs:
        time = contract.year_fraction(as_of)
        rate = self.rates.zero_rate(as_of, time)
        q = (
            self.dividends.dividend_yield(
                contract.underlying, as_of, contract.expiry, spot, self.rates
            )
            if time > 0
            else 0.0
        )
        cash = (
            tuple(
                ((ex - as_of).days / 365.0, amount)
                for ex, amount in self.dividends.cash_dividends(
                    contract.underlying, as_of, contract.expiry
                )
                if 0 < (ex - as_of).days / 365.0 <= time
            )
            if time > 0
            else ()
        )
        return PricingInputs(
            right=contract.right,
            spot=spot,
            strike=contract.strike,
            time=time,
            rate=rate,
            dividend_yield=q,
            vol=vol,
            cash_dividends=cash,
        )

    def held_inputs(
        self,
        contract: OptionContract,
        known_on: date,
        value_date: date,
        *,
        spot: float,
        vol: float,
    ) -> PricingInputs:
        """:meth:`inputs` on ``value_date`` with only what was known on
        ``known_on``: the yields and dividends of that day are held while time
        passes, so a value on a past day reads nothing published after the
        chain (P12), and one in the future does not fall back to the flat rate."""
        known = self.inputs(contract, known_on, spot=spot, vol=vol)
        passed = (value_date - known_on).days / 365.0
        time = contract.year_fraction(value_date)
        return replace(
            known,
            time=time,
            rate=self.rates.zero_rate(known_on, time),
            cash_dividends=tuple(
                (when - passed, amount)
                for when, amount in known.cash_dividends
                if 0 < when - passed <= time
            ),
        )


def pricing_note(market: PricingMarket | None, as_of: date | None) -> str | None:
    """The one line a view shows when its prices fell back to the flat
    rate (REQ-ADV-OPTPRICE-11). A market built flat on purpose says nothing."""
    if market is None or as_of is None or not isinstance(market.rates, TreasuryRateCurve):
        return None
    return market.rates.fallback_note(as_of)


def market_or_flat(
    market: PricingMarket | None, rate: float = 0.0, dividend_yield: float = 0.0
) -> PricingMarket:
    """``market`` when given, else a flat market of ``rate`` and ``dividend_yield``."""
    return market if market is not None else PricingMarket.flat(rate, dividend_yield)
