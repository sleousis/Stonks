"""SignalService: signal research jobs (BL-33). ``signal_ic`` scores a
strategy's ``estimate_return`` across a universe and window and reports
how well it ranks forward returns (see :mod:`stonks.lab.signal_eval`).

Research only: reads the lake, writes nothing but the job row.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from stonks.app.catalog import class_path_of
from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.fair_tests import TestCheck, counted_signals
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.strategies import StrategyRef, StrategyService
from stonks.app.universe_access import UniverseAccess
from stonks.core.interval import Interval
from stonks.lab.dataset import LabDataset
from stonks.lab.research_trials import record_signal_ic
from stonks.lab.signal_eval import DEFAULT_HORIZONS, signal_ic
from stonks.lab.trials import TrialLedger
from stonks.logging import get_logger

SIGNAL_IC_JOB = "signal_ic"

_log = get_logger("stonks.app.signals")

MAX_HORIZON_BARS = 504


class SignalICRequest(BaseModel):
    strategy: StrategyRef
    universe: list[str] = Field(min_length=1, max_length=5000)
    start: date
    end: date
    interval: str = "1d"
    #: Forward-return horizons in bars (the decay curve).
    horizons: list[int] = Field(default=list(DEFAULT_HORIZONS), min_length=1, max_length=20)
    #: Score every this many bars of the window.
    every_bars: int = Field(default=5, ge=1, le=MAX_HORIZON_BARS)
    n_quantiles: int = Field(default=5, ge=2, le=20)
    #: Fewest names with a score and a return for a date's IC.
    min_names: int = Field(default=5, ge=2, le=1000)

    @field_validator("horizons")
    @classmethod
    def _horizons(cls, value: list[int]) -> list[int]:
        if any(h < 1 or h > MAX_HORIZON_BARS for h in value):
            raise ValueError(f"horizons must be 1-{MAX_HORIZON_BARS} bars")
        return sorted(set(value))

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.start >= self.end:
            raise ValueError("start must be before end")
        return self


class HorizonICView(BaseModel):
    horizon: int
    n_dates: int
    mean_ic: float | None
    ic_std: float | None
    icir: float | None
    #: Share of dates with a positive IC.
    hit_rate: float | None
    se_iid: float | None
    se_hac: float | None
    hac_lags: int
    t_stat_hac: float | None
    #: Mean forward return per score bucket, lowest scores first.
    quantile_means: list[float | None]
    #: Mean top-minus-bottom bucket return, and its HAC t-stat.
    spread_mean: float | None
    spread_t_hac: float | None


class SignalICView(BaseModel):
    """:class:`stonks.lab.signal_eval.SignalICResult`; NaN is null."""

    strategy_id: str
    window: tuple[str, str]
    n_tickers: int
    n_dates: int
    every_bars: int
    n_quantiles: int
    #: ``ok`` or ``n/a`` (see ``note``).
    status: str
    note: str = ""
    horizons: list[HorizonICView] = Field(default_factory=list)
    score_turnover: float | None = None
    top_quantile_turnover: float | None = None
    #: Sampled dates on which too few distinct scores filled every bucket.
    #: Names with the same score then share the buckets between them.
    tied_dates: int = 0
    ic_horizon: int | None = None
    #: Mean IC at ``ic_horizon``: the strategy's IC estimate.
    ic_estimate: float | None = None
    #: Set for a rule strategy: where its window stopped and how often it was checked.
    checks: TestCheck | None = None


def _interval(code: str) -> Interval:
    try:
        return Interval.parse(code)
    except (ValueError, TypeError) as exc:
        raise ValidationError(f"invalid interval {code!r}: {exc}") from None


class SignalService:
    def __init__(self, context: AppContext, strategies: StrategyService, runner: JobRunner) -> None:
        self._ctx = context
        self._strategies = strategies
        self._runner = runner
        runner.register(SIGNAL_IC_JOB, self._handle_signal_ic, restart="wait", fair_share=True)

    def submit_signal_ic(self, request: SignalICRequest, *, owner_id: str | None = None) -> Job:
        _interval(request.interval)
        request = self._strategies.pinned(request, owner_id)
        self._strategies.resolve(request.strategy)  # validate before queueing
        UniverseAccess(self._ctx).check_strategy(owner_id, request.strategy)
        return self._runner.submit(
            SIGNAL_IC_JOB, request.model_dump(mode="json"), owner_id=owner_id
        )

    def run_signal_ic(self, request: SignalICRequest, *, job_id: str | None = None) -> SignalICView:
        """Score the signal and count the look as a trial of its strategy
        class (REQ-LAB-SIG-6), under the job's owner when it runs as a job."""
        strategy = self._strategies.resolve(request.strategy)
        settings = self._ctx.settings
        with (
            self._ctx.lake() as lake,
            counted_signals(
                settings,
                strategy,
                request,
                job_id=job_id,
                strategy_id=request.strategy.strategy_id,
            ) as (request, watch),
        ):
            dataset = LabDataset(
                lake=lake,
                universe=list(request.universe),
                start=request.start,
                end=request.end,
                interval=_interval(request.interval),
            )
            result = signal_ic(
                strategy,
                dataset,
                request.horizons,
                request.every_bars,
                n_quantiles=request.n_quantiles,
                min_names=request.min_names,
                max_workers=settings.lab.parallel.max_workers or None,
            )
            checks = watch.show()
        payload = result.to_dict()
        self._record(class_path_of(type(strategy)), payload, request, job_id)
        return SignalICView.model_validate(payload | {"checks": checks})

    def _record(
        self,
        strategy_class: str,
        payload: dict[str, Any],
        request: SignalICRequest,
        job_id: str | None,
    ) -> None:
        """A failed ledger write is logged; the IC still returns."""
        try:
            with self._ctx.state() as state:
                state.migrate()  # idempotent: a fresh install may not have the ledger yet
                ledger = TrialLedger(state, self._ctx.settings.registry.artifacts_dir)
                record_signal_ic(
                    ledger,
                    strategy_class,
                    payload,
                    params=request.strategy.params,
                    interval=request.interval,
                    job_id=job_id,
                )
        except Exception as exc:
            _log.warning("signal_ic.trial_failed", error=str(exc), job_id=job_id)

    def _handle_signal_ic(self, params: dict[str, Any], ctx: JobContext) -> SignalICView:
        return self.run_signal_ic(SignalICRequest.model_validate(params), job_id=ctx.job_id)
