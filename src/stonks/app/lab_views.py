"""Result views shared by backtests (``app.lab``) and stored lab run
results (``app.lab_outcome``)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from stonks.app.serialize import FiniteFloat, UtcDatetime
from stonks.backtest.benchmark import BenchmarkResult
from stonks.backtest.costs_paid import CostSource, CostsPaid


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
        description="The currency of every amount here, the same as the result's. Null when the "
        "basket mixes currencies or one is unknown.",
    )
    total: FiniteFloat = Field(description="Everything the trades cost.")
    fees: FiniteFloat = Field(description="Commissions, percentage fees and regulatory fees.")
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
            spread_and_impact=paid.spread_and_impact,
            share_of_start=paid.share_of_start,
        )
