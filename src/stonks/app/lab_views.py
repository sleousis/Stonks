"""Result views shared by backtests (``app.lab``) and stored lab run
results (``app.lab_outcome``)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from stonks.app.serialize import FiniteFloat
from stonks.backtest.benchmark import BenchmarkResult


class EquityPoint(BaseModel):
    timestamp: datetime
    value: float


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
