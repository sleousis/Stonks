"""Result views shared by backtests (``app.lab``) and stored lab run
results (``app.lab_outcome``)."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field

from stonks.app.serialize import FiniteFloat, UtcDatetime
from stonks.backtest.benchmark import BenchmarkResult
from stonks.backtest.costs_paid import CostSource, CostsPaid
from stonks.backtest.market_taxes import TaxGap


class EquityPoint(BaseModel):
    timestamp: UtcDatetime
    value: float = Field(
        description="An amount in the `currency` of the result, or a fraction in a drawdown curve."
    )


class BenchmarkStatsView(BaseModel):
    """A backtest against its benchmark (``backtest.benchmark.BenchmarkStats``).
    Ratios are ``None`` when not finite."""

    #: Display name (a ticker or ``EW``).
    name: str
    #: The spec it was resolved from (``auto``, ``EW``, a ticker).
    spec: str
    #: Paired return observations the stats use.
    n_obs: int
    benchmark_cagr: FiniteFloat
    #: Strategy CAGR minus benchmark CAGR.
    excess_cagr: FiniteFloat
    benchmark_sharpe: FiniteFloat
    benchmark_max_dd: FiniteFloat
    beta: FiniteFloat
    alpha_annual: FiniteFloat
    #: HAC (Newey-West) t-statistic of the alpha.
    alpha_tstat: FiniteFloat
    r2: FiniteFloat
    residual_sharpe: FiniteFloat
    tracking_error: FiniteFloat
    information_ratio: FiniteFloat
    up_capture: FiniteFloat
    down_capture: FiniteFloat
    correlation: FiniteFloat
    #: Names held by an equal-weight benchmark.
    members: list[str] = Field(default_factory=list)
    #: Universe names left out (not priced at the first date).
    excluded: list[str] = Field(default_factory=list)

    @classmethod
    def of(cls, result: BenchmarkResult) -> BenchmarkStatsView:
        stats = {k: v for k, v in result.metrics().items() if k != "n_obs"}
        return cls(
            name=result.curve.name,
            spec=result.curve.spec,
            n_obs=int(result.stats.n_obs),
            members=list(result.curve.members),
            excluded=list(result.curve.excluded),
            **stats,
        )


class MarketTaxRateView(BaseModel):
    """A market tax's rate from the day it started."""

    since: date
    bps: float = Field(description="The rate in basis points of the trade, 50 for 0.5%.")
    source: str = Field(description="The official page the rate was read from.")


class MarketTaxPaidView(BaseModel):
    """What one market took as tax from a backtest's trades."""

    name: str = Field(description="The tax, such as uk_stamp_duty.")
    label: str = Field(description="Its name in English.")
    country: str = Field(description="The country of the companies it covers, as an ISO code.")
    amount: FiniteFloat = Field(description="The money it took.")
    currency: str | None = Field(description="Of amount, null when it is not known.")
    rates: list[MarketTaxRateView] = Field(description="The rates that were charged, oldest first.")


class MarketTaxGapView(BaseModel):
    """A traded ticker whose tax rests on something the data lacks."""

    ticker: str
    reason: TaxGap = Field(
        description="company_unknown: nothing says where the company is based, so no tax was "
        "charged. size_unknown: small companies are spared and this one's value is not known, so "
        "it was charged. kind_unknown: nothing says it is a share, so it was charged."
    )


class BacktestCostsView(BaseModel):
    """What a backtest's trades cost and which fee rules priced them."""

    source: CostSource = Field(
        description="Where the rules came from: configured (the admin's default costs), preset "
        "(a named cost model), flat (a flat slippage and fee) or custom (settings in the request)."
    )
    preset: str | None = Field(
        default=None, description="The preset's name, such as ibkr_tiered, when one was picked."
    )
    schedules: list[str] = Field(
        default=[],
        description="Broker fee schedules that priced at least one trade, such as ibkr_tiered. "
        "Empty when the trades paid a percentage or a flat fee.",
    )
    currency: str | None = Field(
        default=None,
        description="The currency of every amount here, the same as the result's. Null when "
        "a ticker's currency is unknown.",
    )
    total: FiniteFloat = Field(description="Everything the trades cost.")
    fees: FiniteFloat = Field(description="Commissions, percentage fees and regulatory fees.")
    taxes: list[MarketTaxPaidView] = Field(
        default=[],
        description="Taxes markets took on the trades, such as UK stamp duty, largest first. "
        "They are in the total and not in the fees.",
    )
    tax_gaps: list[MarketTaxGapView] = Field(
        default=[], description="Traded tickers whose tax rests on something the data lacks."
    )
    conversion: FiniteFloat = Field(
        default=0.0,
        description="What changing currency took, for shares that trade in another one than the "
        "test's money. It is in the total and not in the fees.",
    )
    spread_and_impact: FiniteFloat = Field(
        description="What the spread and the price impact of the orders took."
    )
    share_of_start: FiniteFloat = Field(
        description="The total as a share of the starting cash (0.01 is 1%)."
    )

    @classmethod
    def of(cls, paid: CostsPaid, currency: str | None = None) -> BacktestCostsView:
        return cls(
            source=paid.source,
            preset=paid.preset,
            schedules=list(paid.schedules),
            currency=currency,
            total=paid.total,
            fees=paid.fees,
            taxes=[
                MarketTaxPaidView(
                    name=t.tax.name,
                    label=t.tax.label,
                    country=t.tax.country,
                    amount=t.amount,
                    currency=currency,
                    rates=[MarketTaxRateView(**r.model_dump()) for r in t.rates],
                )
                for t in paid.taxes
            ],
            tax_gaps=[MarketTaxGapView(ticker=t, reason=r) for t, r in paid.tax_gaps],
            conversion=paid.conversion,
            spread_and_impact=paid.spread_and_impact,
            share_of_start=paid.share_of_start,
        )
