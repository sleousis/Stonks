"""LabService — run a backtest or a full lab run (tune → fit → survival
suite → verdict) for a strategy, returning plain data.

:func:`execute_lab_run` is the one lab-run code path: the API, MCP and the
Strategy Studio reach it through :class:`LabService`, the CLI's
``stonks lab run`` and ``stonks lab sweep`` call it directly. It builds the
tuner (``[lab.parallel]`` workers), the suite (survival-test registry), the
dataset (cost model), pre-registers the run in the trial ledger, and
registers the result (with its lab provenance in ``meta.json``) when asked.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from typing import Annotated, Any, Literal, Self

import numpy as np
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    WithJsonSchema,
    computed_field,
    model_validator,
)

from stonks.accounts.coins import coin_settings
from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.app.catalog import class_path_of
from stonks.app.context import AppContext
from stonks.app.deprecation import NotesDeprecatedFields
from stonks.app.ensure_parts import ensure_in_parts
from stonks.app.errors import AppError, ConflictError, NotFoundError, ValidationError
from stonks.app.evidence_views import EvidenceView, evidence_view
from stonks.app.fair_tests import ASKED_END, FairTests, Flow, Sender, TestCheck, Watch
from stonks.app.flow_result import (
    FlowResultView,
    flow_result,
    holding_curves,
    report_judged,
    unjudged,
    unjudged_benchmark,
)
from stonks.app.heatmap import HeatmapView, check_heatmap_axes
from stonks.app.jobs import Job, JobContext, JobParked, JobRunner
from stonks.app.lab_fairness import fairness_for
from stonks.app.lab_jobs import JobFinishNotices
from stonks.app.lab_lockbox import LabLockbox, LockboxOpening
from stonks.app.lab_outcome import haircut_of, outcome_of, save_outcome
from stonks.app.lab_register import (
    LAB_ACTOR,
    keep_fitted,
    register_run,
    registered_by_run,
    registration_reason,
)
from stonks.app.lab_views import BacktestCostsView, BenchmarkStatsView, EquityPoint
from stonks.app.part_cursor import park_asked
from stonks.app.run_limits import code_run_limit
from stonks.app.serialize import FiniteFloat, UtcDatetime, finite, to_jsonable
from stonks.app.strategies import StrategyRef, StrategyService, SurvivalReportView
from stonks.app.strategy_access import record_job_author
from stonks.app.strategy_twins import daily_test_returns
from stonks.app.timing_view import TimingView
from stonks.app.universe_access import UniverseAccess
from stonks.backtest import metrics as bt_metrics
from stonks.backtest.benchmark import (
    DEFAULT_BENCHMARK,
    EQUAL_WEIGHT,
    BenchmarkResult,
    benchmark_curve,
    with_benchmark,
)
from stonks.backtest.costs import TYPICAL_LEAST_FEE, CostModelSettings
from stonks.backtest.costs_paid import CostRules, costs_paid
from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.fills import FillModel
from stonks.backtest.no_trades import NoTradeCode, explain_no_trades, refusal
from stonks.backtest.report import BacktestReport
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.backtest.tax_facts import with_tax_facts
from stonks.backtest.tick_fills import (
    BarOnlyResult,
    FillSources,
    StoredTicks,
    TickFillModel,
    count_sources,
)
from stonks.backtest.trades import with_trades
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.interval import Interval
from stonks.core.progress import WorkerMessage, current, plan, step
from stonks.core.protocols import Objective, Strategy, SurvivalTest, Tuner
from stonks.core.timing import measure, timed
from stonks.core.types import Portfolio
from stonks.fx.account import gaps_message, load_account_money, rate_gaps
from stonks.ingest.ensure import DataEnsurer, EnsureReport
from stonks.ingest.wiring import build_ingest_pipeline
from stonks.insights.lockbox import lockbox_answer
from stonks.lab.backtesting import run_backtest
from stonks.lab.dataset import LabDataset, listed_tickers, scoring_window
from stonks.lab.ensure_shortfall import EnsureShortfall
from stonks.lab.evidence import strategy_evidence
from stonks.lab.governance import (
    check_request_limits,
    check_sweep_limits,
    hypothesis_problem,
    ranks_universe,
)
from stonks.lab.heatmap import HeatmapOptions
from stonks.lab.lockbox_answers import keep_answer, rules_key
from stonks.lab.manifest import backtest_fingerprint
from stonks.lab.objectives import (
    describe_objective,
    objective_factories,
    objective_label,
    objective_names,
)
from stonks.lab.parallel import ParallelSettings, fresh_copy
from stonks.lab.preflight import PreflightError, PreflightReport
from stonks.lab.runner import (
    LabRunner,
    LabRunResult,
    costs_are_zero,
    lab_run_stages,
    with_strategy_references,
)
from stonks.lab.survival import registry as survival_registry
from stonks.lab.survival.base import SurvivalSuite
from stonks.lab.survival.registry import (
    build_survival_test,
    preset_names,
    resolve_suite,
    survival_test_names,
)
from stonks.lab.survival.walk_forward import WalkForwardConfig
from stonks.lab.trial_memory import RunParking
from stonks.lab.trials import TrialLedger, starter
from stonks.lab.tuning import registry as tuner_registry
from stonks.lab.tuning.base import fix_params, fixed_params_of
from stonks.lab.universe_data import prepare_dataset
from stonks.logging import get_logger
from stonks.production.own_lists import own_universe
from stonks.raw_trades.store import RawTradeStore
from stonks.registry.store import StrategyRegistry
from stonks.stats.sharpe import ReturnMoments, return_moments
from stonks.strategies._wrapping import runs_user_code
from stonks.strategies.costs import bind_costs
from stonks.strategies.rules.meaning import rule_inside
from stonks.universes.base import UNIVERSE_ID_PATTERN

BACKTEST_JOB = "backtest"
LAB_RUN_JOB = "lab_run"
#: The chained job that fetches a lab run's missing bars (``ensure_data``).
LAB_ENSURE_JOB = "lab_ensure"
#: Many catalogued strategies through the lab on one basket.
LAB_SWEEP_JOB = "lab_sweep"

#: What a lab job keeps in its cursor when a restart parks it: the data job
#: it waits for, the ledger run whose trials it goes on with, and the sweep
#: rows done (REQ-OPS-CD-48, CD-49).
ENSURE_CURSOR = "ensure_job_id"
RUN_CURSOR = "lab_run_id"
SWEEP_CURSOR = "sweep_rows"


def _cursor(ctx: JobContext | None) -> dict[str, Any]:
    """The job's cursor so far as a dict (empty for a fresh start)."""
    cursor = getattr(ctx, "cursor", None)
    return dict(cursor) if isinstance(cursor, dict) else {}


def _check_objective(name: str) -> str:
    if name not in objective_names():
        raise ValueError(f"unknown objective {name!r}; choose from {objective_names()}")
    return name


def _check_tuner(name: str) -> str:
    if name not in tuner_registry.tuner_names():
        raise ValueError(f"unknown tuner {name!r}; choose from {tuner_registry.tuner_names()}")
    return name


#: A tuner from ``stonks.lab.tuning.registry`` (``grid``, ``random``,
#: ``optuna``, ``prescreen`` and any plugin), validated against the registry.
TunerName = Annotated[
    str,
    AfterValidator(_check_tuner),
    WithJsonSchema({"type": "string", "enum": tuner_registry.tuner_names()}),
]
#: An objective from ``stonks.lab.objectives`` (``cv_*`` score each trial on
#: purged folds of the train window), validated against the registry.
ObjectiveName = Annotated[
    str,
    AfterValidator(_check_objective),
    WithJsonSchema({"type": "string", "enum": objective_names()}),
]
CostModelName = Literal["zero", "realistic", "ibkr_tiered", "ibkr_fixed"]

#: The deprecated flat tuner fields of :class:`LabRunOptions`, read into
#: the chosen tuner's options when its ``Options`` model has them.
_FLAT_TUNER_FIELDS: tuple[str, ...] = ("grid_size", "sampler", "prune")
#: Marks those fields deprecated in the OpenAPI schema (the client warns).
_DEPRECATED: dict[str, Any] = {"deprecated": True}

#: API names kept from before the survival-test registry (BL-10).
_LEGACY_TEST_NAMES: dict[str, str] = {"permutation": "mcpt"}
#: Constructor arguments that take objects the lab builds (a tuning setup,
#: a settings model), not JSON options.
_NOT_OPTIONS = frozenset({"config", "tuning"})


def _accepted_test_names() -> list[str]:
    return sorted({*survival_test_names(), *_LEGACY_TEST_NAMES})


def _check_test_name(name: str) -> str:
    if name not in _LEGACY_TEST_NAMES and name not in survival_test_names():
        raise ValueError(f"unknown survival test {name!r}; choose from {_accepted_test_names()}")
    return name


def _check_preset(name: str) -> str:
    if name not in preset_names():
        raise ValueError(f"unknown survival preset {name!r}; choose from {preset_names()}")
    return name


#: A survival test id from ``stonks.lab.survival.registry`` (plus the legacy
#: ``permutation`` alias of ``mcpt``), validated against the registry.
SurvivalTestName = Annotated[
    str,
    AfterValidator(_check_test_name),
    WithJsonSchema({"type": "string", "enum": _accepted_test_names()}),
]
#: A named suite from ``SUITE_PRESETS`` (``quick``, ``standard``, ``promotion``).
SurvivalPresetName = Annotated[
    str,
    AfterValidator(_check_preset),
    WithJsonSchema({"type": "string", "enum": preset_names()}),
]
#: A cost preset name (``GET /api/lab/cost-models``) or explicit settings.
CostModelOption = CostModelName | CostModelSettings
#: A benchmark spec (``stonks.backtest.benchmark.normalize_spec``): ``auto``
#: (SPY.US when priced, else the equal-weight universe), ``EW``, a ticker
#: such as ``QQQ.US``, or ``none``. Omitted: ``[lab] benchmark``.
BenchmarkSpec = Annotated[
    str,
    Field(
        max_length=32,
        description="auto (SPY.US when priced, else EW), EW (equal-weight universe), "
        "a ticker such as QQQ.US, or none; default [lab] benchmark",
    ),
]
#: The one currency a test keeps its money in (:mod:`stonks.fx.account`).
AccountCurrency = Annotated[
    str,
    Field(
        pattern=r"^[A-Z]{3}$",
        description="The one currency the test keeps its money in, as a three letter code such "
        "as EUR. Shares in other currencies are converted at each day's rate, and the conversion "
        "is charged. Default: the currency most of the tickers trade in",
    ),
]
#: Options per survival test id, e.g. ``{"oos": {"mode": "sharpe"}}``.
SurvivalTestOptions = dict[SurvivalTestName, dict[str, Any]]


def lab_objectives() -> dict[str, Callable[[], Objective]]:
    """Every objective a lab request can name, by name (also what ``lab
    verify`` rescores with)."""
    return objective_factories()


class ObjectiveInfo(BaseModel):
    """An objective a lab request can name in ``objective``."""

    name: str
    #: Short label (the first line of the class's docstring).
    label: str
    description: str


class TunerInfo(BaseModel):
    """A tuner a lab request can name in ``tuner``, with the JSON Schema of
    what ``tuner_options`` may set for it."""

    name: str
    #: Short label (the first line of the class's docstring).
    label: str
    description: str
    options_schema: dict[str, Any]


def objective_catalog() -> list[ObjectiveInfo]:
    """Every registered objective with its label, in menu order."""
    return [
        ObjectiveInfo(name=n, label=objective_label(n), description=describe_objective(n))
        for n in objective_names()
    ]


def tuner_catalog() -> list[TunerInfo]:
    """Every registered tuner with its label and options schema."""
    return [
        TunerInfo(
            name=n,
            label=tuner_registry.tuner_label(n),
            description=tuner_registry.describe_tuner(n),
            options_schema=tuner_registry.options_model(n).model_json_schema(),
        )
        for n in tuner_registry.tuner_names()
    ]


_COST_MODELS: dict[str, tuple[str, Callable[[], CostModelSettings]]] = {
    "zero": ("No fees, spread or impact.", CostModelSettings),
    "realistic": (
        "Fees and spreads like a retail broker's, by asset class. An order of shares or bonds "
        f"pays at least {TYPICAL_LEAST_FEE:g} in the share's currency, never more than 1% of "
        "the order. Large orders also move the price.",
        CostModelSettings.realistic,
    ),
    "ibkr_tiered": (
        "IBKR Pro Tiered commissions for US shares, with their minimum per order and the US "
        "regulatory fees, plus typical spreads and price impact.",
        lambda: CostModelSettings.ibkr("tiered"),
    ),
    "ibkr_fixed": (
        "IBKR Pro Fixed commissions for US shares, with their minimum per order and the US "
        "regulatory fees, plus typical spreads and price impact.",
        lambda: CostModelSettings.ibkr("fixed"),
    ),
}

_log = get_logger("stonks.app.lab")

#: Registers a lab-run result; returns the new strategy id. Called with the
#: strategy, its reports and the keywords ``meta`` (lab provenance for
#: ``meta.json``) and ``reason`` (names the run), which it passes on to
#: :meth:`~stonks.registry.store.StrategyRegistry.register`.
RegisterFn = Callable[..., str]


class LabRegisterFailed(AppError):
    """A finished run whose strategy could not be registered
    (REQ-LAB-RUN-16). Nothing was registered and the ledger keeps the run
    and its verdict; the job ends with this plain sentence."""

    title = "Registration failed"
    code = "lab_register_failed"


class _WindowRequest(BaseModel):
    strategy: StrategyRef
    universe: list[str] = Field(min_length=1)
    start: date
    end: date
    interval: str = "1d"

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.start >= self.end:
            raise ValueError("start must be before end")
        return self


def _known_crypto_exchange(name: str) -> str:
    from stonks.backtest.crypto_fees import exchange_names

    if name not in exchange_names():
        raise ValueError(f"unknown crypto exchange {name!r}: choose from {exchange_names()}")
    return name


#: An exchange whose fees Stonks knows (``stonks.backtest.crypto_fees``).
CryptoExchangeName = Annotated[str, Field(max_length=32), AfterValidator(_known_crypto_exchange)]


def _is_intraday(code: str | None) -> bool:
    try:
        return code is not None and Interval.parse(code).is_intraday
    except (ValueError, TypeError):  # the route answers a bad interval itself
        return True


class BacktestOptions(BaseModel):
    """Backtest settings shared by :class:`BacktestRequest` and the Studio's
    draft backtests."""

    initial_cash: float = Field(
        default=10_000.0, gt=0, description="In the currency the tickers are priced in."
    )
    threshold: float = 0.0
    rebalance_every_bars: int = Field(default=1, ge=1)
    slippage_bps: float = Field(default=0.0, ge=0)
    fee_per_trade: float = Field(
        default=0.0, ge=0, description="Per order, in the currency the tickers are priced in."
    )
    #: A preset from ``GET /api/lab/cost-models`` or explicit cost-model
    #: settings; replaces the flat ``slippage_bps`` / ``fee_per_trade`` (set
    #: one or the other). With neither, the configured ``[backtest.costs]`` apply.
    cost_model: CostModelOption | None = None
    #: Whose fees the coins in it pay (REQ-LEAD-COIN-1): one of your
    #: portfolios (default: your first), whose exchange is looked up when
    #: this is queued. With no exchange there the configured fee applies.
    portfolio_id: str | None = Field(default=None, max_length=64)
    #: That exchange, or one you name yourself (``GET
    #: /api/lab/crypto-exchanges``). Kept with the result, so a rerun pays
    #: the same fees.
    crypto_exchange: CryptoExchangeName | None = None
    #: What the result is compared against (``BacktestResult.benchmark``).
    benchmark: BenchmarkSpec | None = None
    account_currency: AccountCurrency | None = None
    #: Where fills come from. ``bars``: the bars alone. ``trades``: the stored
    #: trades and quotes of each bar where there are some, else the bar, with
    #: the same test on bars alone beside it (REQ-LEAD-TICK-4). Intraday
    #: bars only.
    fill_from: Literal["bars", "trades"] = "bars"

    @model_validator(mode="after")
    def _ticks_need_intraday_bars(self) -> Self:
        if self.fill_from == "trades" and not _is_intraday(getattr(self, "interval", None)):
            raise ValueError(
                "Fills from stored trades need bars shorter than a day. "
                "Choose a shorter interval or fill from bars."
            )
        return self

    @model_validator(mode="after")
    def _one_cost_source(self) -> Self:
        if self.cost_model is not None and (self.slippage_bps or self.fee_per_trade):
            raise ValueError("set cost_model or slippage_bps/fee_per_trade, not both")
        if self.crypto_exchange is not None and (self.slippage_bps or self.fee_per_trade):
            raise ValueError("set crypto_exchange or slippage_bps/fee_per_trade, not both")
        return self


class BacktestRequest(_WindowRequest, BacktestOptions):
    """Give ``universe`` (tickers) or ``universe_id``: a stored universe,
    every member at some point in the window, delisted names included."""

    universe: list[str] = Field(default_factory=list)
    universe_id: str | None = Field(default=None, pattern=UNIVERSE_ID_PATTERN)

    @model_validator(mode="after")
    def _basket(self) -> Self:
        if not self.universe and not self.universe_id:
            raise ValueError("give universe (tickers) or universe_id")
        return self


class CostModelPreset(BaseModel):
    name: CostModelName
    description: str
    settings: CostModelSettings


class McptOptions(BaseModel):
    """Monte-Carlo permutation test settings (survival test ``permutation``)."""

    model_config = ConfigDict(extra="forbid")

    n_permutations: int = Field(default=200, ge=1, le=1_000)
    max_p_value: float = Field(default=0.05, gt=0, le=1)
    metric: Literal["profit_factor", "bar_profit_factor", "sharpe", "final_return", "cagr"] = (
        "profit_factor"
    )
    #: Re-tune on every permutation (Masters); costs ``(n + 1) * budget``
    #: backtests. ``"auto"`` re-tunes only a strategy with a non-trivial
    #: ``fit`` (the promotion preset's choice).
    retune: bool | Literal["auto"] = False
    seed: int | None = 17


class TradeStatsView(BaseModel):
    """Trade-level statistics of a backtest (``backtest.trades.TradeStats``).
    Win/loss figures are over closed round trips; ``None`` marks an
    unbounded ratio (no losing trades)."""

    n_trades: int
    n_open: int
    win_rate: FiniteFloat
    avg_win: FiniteFloat
    avg_loss: FiniteFloat
    payoff_ratio: FiniteFloat
    #: Mean P&L per closed trade, in cash.
    expectancy: FiniteFloat
    trade_profit_factor: FiniteFloat
    avg_bars_held: FiniteFloat
    #: Share of bars that closed with a position held.
    exposure: FiniteFloat
    turnover_annual: FiniteFloat
    costs_paid: FiniteFloat
    cost_drag_annual: FiniteFloat


class TradeView(BaseModel):
    """One round trip (a lot, or part of one, from buy to sell or to the end)."""

    ticker: str
    entry_ts: UtcDatetime
    exit_ts: UtcDatetime
    qty: float
    entry_px: float
    exit_px: float
    pnl: float = Field(description="In the `currency` of the result.")
    return_pct: FiniteFloat
    bars_held: int
    fees: float = Field(description="In the `currency` of the result.")
    is_open: bool


class LotView(BaseModel):
    """What lot rounding did in a backtest (roadmap 23.1)."""

    #: The lot profile the orders were sized with (``[backtest.lots]``).
    profile: str
    orders: int = 0
    rounded: int = 0
    skipped: int = 0
    skipped_share: FiniteFloat = None
    skipped_notional: FiniteFloat = Field(
        default=None, description="Value of the skipped orders, in the `currency` of the result."
    )
    #: Mean and largest weight of the book lost to rounding per decision.
    mean_drift: FiniteFloat = None
    max_drift: FiniteFloat = None
    #: Smallest book at which 95% of opening orders buy one whole lot.
    min_capital: FiniteFloat = None
    #: The profile the minimum capital is measured against.
    min_capital_profile: str = "whole_shares"


class NoTradesView(BaseModel):
    """Why a backtest traded nothing (``stonks.backtest.no_trades``)."""

    #: What kind of cause it is. The console words each code itself.
    code: NoTradeCode
    #: The values the sentence names (strategy, tickers, counts, dates).
    params: dict[str, str | int] = Field(default_factory=dict)
    #: The cause in one plain English sentence.
    message: str


class BarOnlyView(BaseModel):
    """The same test with every fill taken from the bars."""

    final_return: FiniteFloat
    sharpe: FiniteFloat
    max_drawdown: FiniteFloat
    trade_count: int
    costs_paid: FiniteFloat


class FillSourcesView(BaseModel):
    """Which fills came from stored trades, stored quotes and bars, beside
    the same test on bars alone (REQ-LEAD-TICK-4)."""

    trades: int
    quotes: int
    bars: int
    #: Parts of all fills, null when nothing filled.
    trades_share: float | None
    quotes_share: float | None
    bars_share: float | None
    bar_only: BarOnlyView

    @classmethod
    def of(cls, found: FillSources | None) -> FillSourcesView | None:
        if found is None:
            return None
        alone = found.bar_only
        return cls(
            trades=found.trades,
            quotes=found.quotes,
            bars=found.bars,
            trades_share=found.share("trades"),
            quotes_share=found.share("quotes"),
            bars_share=found.share("bars"),
            bar_only=BarOnlyView(
                final_return=finite(alone.final_return),
                sharpe=finite(alone.sharpe),
                max_drawdown=finite(alone.max_drawdown),
                trade_count=alone.n_trades,
                costs_paid=finite(alone.costs_paid),
            ),
        )


class BacktestResult(BaseModel):
    strategy_id: str
    #: The one currency of every amount here, in its major unit (``GBP`` for
    #: London, where prices are in pence), null when a ticker's is unknown.
    currency: str | None = None
    #: The other currencies the basket trades in, converted at each day's rate.
    converted_from: list[str] = Field(default_factory=list)
    interval: str
    start: date
    end: date
    final_return: FiniteFloat
    sharpe: FiniteFloat
    max_drawdown: FiniteFloat
    cagr: FiniteFloat
    #: Per-bar profit factor; ``None`` when unbounded (gains but no losing
    #: bars). The trade-level figure is ``trade_stats.trade_profit_factor``.
    profit_factor: FiniteFloat
    equity: list[EquityPoint]
    #: Drawdown from the running peak at each equity point (fraction <= 0).
    drawdown: list[EquityPoint] = Field(default_factory=list)
    #: Closed round trips (``trade_stats.n_trades``).
    trade_count: int = 0
    trade_stats: TradeStatsView | None = None
    trades: list[TradeView] = Field(default_factory=list)
    sortino: FiniteFloat = None
    calmar: FiniteFloat = None
    ulcer_index: FiniteFloat = None
    max_dd_duration_bars: int = 0
    var_95: FiniteFloat = None
    es_95: FiniteFloat = None
    skew: FiniteFloat = None
    kurtosis: FiniteFloat = None
    #: Tulchinsky fitness (Sharpe x sqrt(|return| / turnover)).
    fitness: FiniteFloat = None
    #: The strategy against its benchmark (``benchmark`` request option,
    #: default ``[lab] benchmark``); ``None`` when off or unpriced.
    benchmark: BenchmarkStatsView | None = None
    #: The benchmark's buy-and-hold value on the strategy's equity
    #: timestamps, starting at the same capital.
    benchmark_equity: list[EquityPoint] = Field(default_factory=list)
    #: The equal-weight universe, bought on the first day and held, when
    #: ``benchmark`` is a single ticker (REQ-STRAT-STUDIO-24).
    equal_weight: BenchmarkStatsView | None = None
    #: Its value on the strategy's equity timestamps.
    equal_weight_equity: list[EquityPoint] = Field(default_factory=list)
    #: Lot rounding and the minimum capital (roadmap 23.1).
    lots: LotView | None = None
    #: What the trades cost and the fee rules that priced them. ``None`` in
    #: results made before it.
    costs: BacktestCostsView | None = None
    #: Why nothing filled, when nothing did (REQ-LAB-RUN-20). ``None`` once
    #: any order filled.
    no_trades: NoTradesView | None = None
    #: How this result counts (REQ-FLOW-HONEST-2, -7): the practice end its
    #: window was cut at, and whether the same result was seen before.
    #: ``None`` for a strategy that is not built from rules.
    checks: TestCheck | None = None
    #: What the result says in one sentence, beside holding the same stocks,
    #: with one next step (:mod:`stonks.app.flow_result`). ``None`` for a
    #: strategy that is not built from rules and in results made before it.
    summary: FlowResultView | None = None
    #: How point in time the statements and estimates the strategy read
    #: are, per year, with the members that had a value, active and
    #: delisted apart (REQ-LEAD-HIST-2, -3). Null when it reads neither.
    evidence: EvidenceView | None = None
    #: Seconds spent reading, scoring, building orders, filling and
    #: reporting, with the slowest part named (REQ-LEAD-SPEED-6). Null in
    #: results made before it was measured.
    timing: TimingView | None = None
    #: Null unless the request asked for ``fill_from: trades``.
    fill_sources: FillSourcesView | None = None

    @computed_field(description="The day of the last bar the test read (REQ-DATA-LOSS-3).")
    @property
    def data_as_of(self) -> date | None:
        return self.equity[-1].timestamp.date() if self.equity else None


class LabRunOptions(NotesDeprecatedFields):
    """Everything about a lab run except the strategy and window; shared by
    :class:`LabRunRequest` and the Studio's draft lab runs."""

    train_ratio: float = Field(default=0.7, gt=0, lt=1)
    tuner: TunerName = "random"
    budget: int = Field(default=20, ge=1, le=1_000)
    seed: int = 0
    objective: ObjectiveName = "sharpe"
    #: Settings of the chosen tuner, validated by its ``Options`` model
    #: (``GET /api/lab/tuners``), e.g. ``{"grid_size": 7}`` for ``grid`` or
    #: ``{"sampler": "nsga2", "prune": true}`` for ``optuna``.
    tuner_options: dict[str, Any] | None = None
    #: Deprecated, use ``tuner_options``: points per numeric axis for the
    #: ``grid`` (and ``prescreen``) tuner.
    grid_size: int | None = Field(
        default=None,
        ge=1,
        le=50,
        description="Deprecated: use tuner_options.grid_size",
        json_schema_extra=_DEPRECATED,
    )
    #: Deprecated, use ``tuner_options``: the ``optuna`` tuner's sampler.
    sampler: str | None = Field(
        default=None,
        max_length=32,
        description="Deprecated: use tuner_options.sampler",
        json_schema_extra=_DEPRECATED,
    )
    #: Deprecated, use ``tuner_options``: the ``optuna`` tuner's pruning.
    prune: bool | None = Field(
        default=None,
        description="Deprecated: use tuner_options.prune",
        json_schema_extra=_DEPRECATED,
    )
    #: Sweep two parameters around the tuned set into a heatmap with the
    #: plateau verdict on it (22.5). Every cell is a counted trial.
    heatmap: HeatmapOptions | None = None
    #: Survival test ids to run, in order. When omitted, ``preset`` decides.
    survival_tests: list[SurvivalTestName] | None = Field(default=None, min_length=1)
    #: A named suite used when ``survival_tests`` is omitted. Without either,
    #: registering runs use ``promotion`` and other runs ``quick``.
    preset: SurvivalPresetName | None = None
    #: Settings for the ``walk_forward`` survival test (defaults when omitted).
    walk_forward: WalkForwardConfig | None = None
    #: Settings for the ``mcpt`` (alias ``permutation``) survival test.
    mcpt: McptOptions | None = None
    #: Options per survival test id, validated by the test's ``Options``
    #: model (or its constructor), e.g. ``{"oos": {"mode": "sharpe",
    #: "min_trades": 0}, "pbo": {"max_pbo": 0.3}}``. Each test must be in
    #: the resolved suite. Applied over ``walk_forward`` / ``mcpt``.
    test_options: SurvivalTestOptions | None = None
    #: Benchmark for the run's backtests (``benchmark_relative``, the
    #: result's ``benchmark``); default ``[lab] benchmark``.
    benchmark: BenchmarkSpec | None = None
    account_currency: AccountCurrency | None = None
    #: Trading bars skipped between the train and validation windows
    #: (BL-20); a strategy's ``label_horizon_bars`` raises it. Default
    #: ``[lab] embargo_bars``.
    embargo_bars: int | None = Field(default=None, ge=0, le=10_000)
    #: Always register the fitted strategy (status ``shadow``) with its
    #: reports, whatever the verdict.
    register_strategy: bool = False
    #: Register the fitted strategy only when every survival test passes.
    register_if_passes: bool = False
    #: A preset from ``GET /api/lab/cost-models`` or explicit cost-model
    #: settings for every backtest of the run; default ``[backtest.costs]``.
    cost_model: CostModelOption | None = None
    #: Whose fees the coins in it pay (REQ-LEAD-COIN-1): one of your
    #: portfolios (default: your first), whose exchange is looked up when
    #: this is queued. With no exchange there the configured fee applies.
    portfolio_id: str | None = Field(default=None, max_length=64)
    #: That exchange, or one you name yourself (``GET
    #: /api/lab/crypto-exchanges``). Kept with the result, so a rerun pays
    #: the same fees.
    crypto_exchange: CryptoExchangeName | None = None
    #: What edge the strategy exploits and who pays for it (P1); recorded
    #: in the trial ledger before tuning and in the artifact's ``meta.json``.
    hypothesis: str | None = Field(default=None, max_length=4_000)
    #: How the strategy is expected to fail; recorded like ``hypothesis``.
    #: A registering run and every sweep need both (REQ-LAB-RUN-12).
    premortem: str | None = Field(default=None, max_length=4_000)
    #: Admins only: read the lockbox, the last 12 months kept back from
    #: every run (REQ-LAB-DATA-12). The reason is recorded with who opened it.
    open_lockbox_reason: str | None = Field(default=None, min_length=1, max_length=1_000)
    #: Run the BL-37 data preflight first; default ``[lab] preflight``.
    preflight: bool | None = None
    #: Treat preflight warnings as errors; default ``[lab] strict_preflight``.
    strict_preflight: bool | None = None

    @property
    def registers(self) -> bool:
        return self.register_strategy or self.register_if_passes

    def resolved_tuner_options(self) -> BaseModel:
        """The chosen tuner's ``Options``: the deprecated flat fields the
        tuner knows (others are ignored, as before), then ``tuner_options``
        over them."""
        model = tuner_registry.options_model(self.tuner)
        merged: dict[str, Any] = {
            name: getattr(self, name)
            for name in _FLAT_TUNER_FIELDS
            if getattr(self, name) is not None and name in model.model_fields
        }
        merged.update(self.tuner_options or {})
        return model.model_validate(merged)

    def suite(self) -> list[str]:
        """Survival test ids to run: explicit tests (legacy names mapped),
        else ``preset``, else ``promotion`` when registering, else ``quick``."""
        tests = [_LEGACY_TEST_NAMES.get(t, t) for t in self.survival_tests or []]
        default = "promotion" if self.registers else "quick"
        return resolve_suite(tests, preset=self.preset, default=default)

    def options_preset(self) -> str | None:
        """The preset whose test options apply: ``preset`` when named, else
        the default suite's (``promotion`` when registering, else
        ``quick``) unless explicit ``survival_tests`` replaced it."""
        if self.preset:
            return self.preset
        if self.survival_tests:
            return None
        return "promotion" if self.registers else "quick"

    def survival_options(self, name: str) -> dict[str, Any] | None:
        """Registry options for survival test ``name``: the preset's
        options (``PRESET_OPTIONS``, see :meth:`options_preset`), then the
        ``walk_forward`` / ``mcpt`` fields (the values they set), then
        ``test_options`` (legacy names mapped). ``None`` when nothing sets
        any."""
        preset = self.options_preset()
        options = survival_registry.preset_options(preset).get(name, {}) if preset else {}
        if name == "walk_forward" and self.walk_forward is not None:
            options["config"] = self.walk_forward
        if name == "mcpt" and self.mcpt is not None:
            options.update(self.mcpt.model_dump(exclude_unset=True))
        for key, value in (self.test_options or {}).items():
            if _LEGACY_TEST_NAMES.get(key, key) == name:
                options.update(value)
        return options or None

    @model_validator(mode="after")
    def _hypothesis_before_registering(self) -> Self:
        """P1 (REQ-LAB-RUN-12): a run that registers a strategy commits to
        a hypothesis and a premortem first."""
        if self.registers:
            problem = hypothesis_problem(self.hypothesis, self.premortem)
            if problem:
                raise ValueError(problem)
        return self

    @model_validator(mode="after")
    def _check_tuner_options(self) -> Self:
        self.resolved_tuner_options()  # a bad option is a 422 here, not a failed job
        return self

    @model_validator(mode="after")
    def _check_options(self) -> Self:
        if self.register_strategy and self.register_if_passes:
            raise ValueError("set register_strategy (always) or register_if_passes, not both")
        if self.walk_forward is None and self.mcpt is None and not self.test_options:
            return self
        suite = self.suite()
        if self.walk_forward is not None and "walk_forward" not in suite:
            raise ValueError("walk_forward options given: add 'walk_forward' to survival_tests")
        if self.mcpt is not None and "mcpt" not in suite:
            raise ValueError("mcpt options given: add 'permutation' to survival_tests")
        for key, given in (self.test_options or {}).items():
            name = _LEGACY_TEST_NAMES.get(key, key)
            reserved = sorted(set(given) & _NOT_OPTIONS)
            if reserved:
                raise ValueError(
                    f"test_options for {key!r} can't set {reserved}: those are objects the "
                    "lab builds (use the walk_forward field for walk-forward settings)"
                )
            if name not in suite:
                raise ValueError(
                    f"test_options given for {key!r}, which is not in the suite {suite}: "
                    "add it to survival_tests or pick a preset that runs it"
                )
            # Build once to validate: unknown option names and bad values fail here.
            survival_registry.build_survival_test(name, self.survival_options(name))
        return self


class LabRunRequest(_WindowRequest, LabRunOptions):
    """Tunes the class the ``strategy`` ref points at over its parameter
    space. The ref's ``params`` stay fixed for the whole search, such as
    the ``factor`` of the ``factor`` strategy.

    Give ``universe`` (tickers), ``universe_id`` (a stored universe: every
    member on any day of the window, delisted names included), or both
    (the preflight then reports members missing from the list)."""

    universe: list[str] = Field(default_factory=list)
    #: A stored universe (``/api/universes``) to take the tickers from.
    universe_id: str | None = Field(default=None, pattern=UNIVERSE_ID_PATTERN)
    #: Fetch the missing bars first (window plus the strategy's warm-up),
    #: as a chained ``lab_ensure`` job on the lake writer lane.
    ensure_data: bool = False

    @model_validator(mode="after")
    def _has_a_universe(self) -> Self:
        if not self.universe and not self.universe_id:
            raise ValueError("give universe (tickers) or universe_id")
        return self

    @model_validator(mode="after")
    def _embargo_fits_the_window(self) -> Self:
        check_embargo(self, self.embargo_bars)
        return self


def check_embargo(window: Any, embargo_bars: int | None) -> None:
    """Raise ``ValueError`` when ``embargo_bars`` leaves ``window`` (start,
    end, train_ratio, interval) no validation window."""
    if not embargo_bars:
        return
    try:
        interval = Interval.parse(window.interval)
    except (ValueError, TypeError):
        return  # reported by the interval check
    LabDataset(
        lake=None,  # type: ignore[arg-type]
        start=window.start,
        end=window.end,
        train_ratio=window.train_ratio,
        interval=interval,
        embargo_bars=embargo_bars,
    )


class SurvivalTestInfo(BaseModel):
    """A survival test and the options a request's ``test_options[id]`` may
    set, as JSON Schema from the backend's own options model."""

    id: str
    description: str
    options_schema: dict[str, Any]
    #: The test's ``config`` model, set through its own request field
    #: (``walk_forward`` for the walk-forward test); ``None`` otherwise.
    config_schema: dict[str, Any] | None = None
    #: Presets whose suite runs this test.
    presets: list[str]


class SurvivalPresetInfo(BaseModel):
    name: str
    tests: list[str]
    #: Options the preset gives its tests (a request's own options win).
    options: dict[str, dict[str, Any]]


def survival_test_catalog() -> list[SurvivalTestInfo]:
    presets = {name: survival_registry.resolve_preset(name) for name in preset_names()}
    out = []
    for name in survival_test_names():
        config = survival_registry.config_model(name)
        out.append(
            SurvivalTestInfo(
                id=name,
                description=survival_registry.describe(name),
                options_schema=survival_registry.options_schema(name),
                config_schema=config.model_json_schema() if config is not None else None,
                presets=[p for p, tests in presets.items() if name in tests],
            )
        )
    return out


def survival_preset_catalog() -> list[SurvivalPresetInfo]:
    return [
        SurvivalPresetInfo(
            name=name,
            tests=survival_registry.resolve_preset(name),
            options=survival_registry.preset_options(name),
        )
        for name in preset_names()
    ]


class PreflightIssueView(BaseModel):
    #: e.g. ``missing_data``, ``late_start``, ``static_universe``.
    code: str
    severity: Literal["error", "warning"]
    message: str
    details: dict[str, Any] = {}


class PreflightView(BaseModel):
    """The BL-37 data preflight of a lab run. A run only starts with no
    errors, so a result carries warnings (and ``ok`` true)."""

    ok: bool
    #: True when there was no lake to look at.
    skipped: bool
    issues: list[PreflightIssueView]
    #: How point in time the statements and estimates the strategy reads
    #: are, per year, even when every year is (REQ-LEAD-HIST-2, -3). Null
    #: when it reads neither.
    evidence: EvidenceView | None = None

    @classmethod
    def of(cls, report: PreflightReport) -> PreflightView:
        return cls(
            ok=report.ok,
            skipped=report.skipped,
            evidence=evidence_view(getattr(report, "evidence", None)),
            issues=[
                PreflightIssueView(
                    code=i.code,
                    severity=i.severity,
                    message=i.message,
                    details=to_jsonable(dict(i.details)),
                )
                for i in report.issues
            ],
        )


class LabRunView(BaseModel):
    class_path: str
    best_params: dict[str, Any]
    best_score: FiniteFloat
    verdict: Literal["pass", "fail"]
    #: The verdict in the product's words (``survived`` or
    #: ``did_not_survive``), the same field the trial ledger carries. A
    #: finished job whose strategy did not survive still succeeded as a job.
    robustness: Literal["survived", "did_not_survive"] = "did_not_survive"
    survival_reports: list[SurvivalReportView]
    registered_strategy_id: str | None
    #: Set when the run passed and kept its fitted strategy (the hash of its
    #: files), so ``POST /api/lab/runs/{job_id}/register`` can put it on
    #: trial without a new run. Null once it is registered.
    fitted_sha256: str | None = None
    #: The days the run read, the ones the search tuned on, and the later
    #: ones the benchmark comparison and the validation tests read.
    start: date | None = None
    end: date | None = None
    validation_start: date | None = None
    validation_end: date | None = None
    #: The run's id in the trial ledger (``lab_runs``).
    run_id: str = ""
    #: Tuning trials this run evaluated.
    n_trials_run: int = 0
    #: Trials of this strategy class across every ledgered run (P2).
    n_trials_class: int = 0
    #: Trials across the run's research session (roadmap 22.9), 0 outside one.
    n_trials_family: int = 0
    #: The fitted strategy against its benchmark over the validation
    #: window; ``None`` when off or unpriced.
    benchmark: BenchmarkStatsView | None = None
    #: The data preflight's warnings; ``None`` when it was turned off.
    preflight: PreflightView | None = None
    #: The chained ``lab_ensure`` job that fetched missing bars first
    #: (``ensure_data``); its report is at ``/api/lab/ensure/{id}/result``.
    ensure_job_id: str | None = None
    #: The parameter heatmap around the tuned set (``heatmap`` option).
    heatmap: HeatmapView | None = None
    data_as_of: date | None = Field(
        default=None, description="The day of the last bar the run read (REQ-DATA-LOSS-3)."
    )
    #: What the tuner did with a search larger than the budget, in plain
    #: words (a grid it sampled, REQ-LAB-TUNE-10), else ``None``.
    search_note: str | None = None
    #: How this result counts, as on a backtest's result.
    checks: TestCheck | None = None
    #: A rule strategy's summary, as on a backtest's result, over the
    #: validation window.
    summary: FlowResultView | None = None
    #: Where the run's time went, over every backtest of the run and all its
    #: worker processes, with the slowest part named (REQ-LEAD-SPEED-6).
    timing: TimingView | None = None
    #: The best settings' Sharpe over the validation window, and the same
    #: after a multiple-testing haircut for ``n_trials_class`` tries
    #: (REQ-LAB-SURV-15). Null when there is no Sharpe to judge.
    validation_sharpe: FiniteFloat = None
    haircut_sharpe: FiniteFloat = None


def _last_bar_day(manifest: Mapping[str, Any]) -> date | None:
    """The newest bar day of the run's tickers, from its data fingerprint."""
    tickers = (manifest.get("data_fingerprint") or {}).get("tickers") or {}
    days = [str(bars["last"])[:10] for bars in tickers.values() if bars.get("last")]
    return date.fromisoformat(max(days)) if days else None


@dataclass(frozen=True)
class LabExecution:
    """What :func:`execute_lab_run` returns."""

    result: LabRunResult
    registered_id: str | None
    #: The fitted strategy's validation-window benchmark comparison.
    benchmark: BenchmarkResult | None = None
    #: How the result counts (:mod:`stonks.app.fair_tests`).
    check: TestCheck | None = None
    #: The hash of the fitted strategy kept for a later registration.
    fitted_sha256: str | None = None
    #: The validation window (embargo applied).
    validation: tuple[date, date] | None = None
    #: The whole window.
    window: tuple[date, date] | None = None
    #: The validation returns' per-bar Sharpe, skew, kurtosis and
    #: autocorrelation, for a sweep's deflated ranking (REQ-LAB-SWEEP-4).
    #: ``None`` when they could not be read.
    validation_moments: ReturnMoments | None = None
    #: A rule strategy's summary over the validation window.
    summary: FlowResultView | None = None
    #: The validation Sharpe and its haircut for the trial count
    #: (REQ-LAB-SURV-15); ``None`` when not judged.
    validation_sharpe: float | None = None
    haircut_sharpe: float | None = None

    def view(self) -> LabRunView:
        result = self.result
        strategy_cls = type(result.strategy)
        benchmark = BenchmarkStatsView.of(self.benchmark) if self.benchmark else None
        if self.summary is not None and not self.summary.judged:
            benchmark = unjudged_benchmark(benchmark)
        return LabRunView(
            class_path=f"{strategy_cls.__module__}:{strategy_cls.__name__}",
            best_params=to_jsonable(result.best_params),
            best_score=finite(result.best_score),
            verdict=result.verdict,  # type: ignore[arg-type]
            robustness="survived" if result.verdict == "pass" else "did_not_survive",
            survival_reports=[
                SurvivalReportView(
                    test_id=r.test_id,
                    passed=r.passed,
                    metrics={k: finite(v) for k, v in dict(r.metrics).items()},
                    notes=r.notes,
                    options=dict(r.options),
                    not_needed=r.not_needed,
                )
                for r in result.survival_reports
            ],
            registered_strategy_id=self.registered_id,
            fitted_sha256=self.fitted_sha256,
            start=self.window[0] if self.window else None,
            end=self.window[1] if self.window else None,
            validation_start=self.validation[0] if self.validation else None,
            validation_end=self.validation[1] if self.validation else None,
            run_id=result.run_id,
            n_trials_run=result.n_trials_run,
            n_trials_class=result.n_trials_class,
            n_trials_family=result.n_trials_family,
            benchmark=benchmark,
            preflight=PreflightView.of(result.preflight) if result.preflight else None,
            heatmap=HeatmapView.of(result.heatmap) if result.heatmap is not None else None,
            data_as_of=_last_bar_day(result.manifest),
            search_note=result.search_note,
            timing=TimingView.of(result.timing),
            checks=self.check,
            summary=self.summary,
            validation_sharpe=finite(self.validation_sharpe),
            haircut_sharpe=finite(self.haircut_sharpe),
        )


def build_tuner(options: LabRunOptions, parallel: ParallelSettings | None = None) -> Tuner:
    """The request's tuner from the registry, spreading trials over
    ``parallel`` workers."""
    return tuner_registry.build_tuner(
        options.tuner, options.resolved_tuner_options(), seed=options.seed, parallel=parallel
    )


def pinned_params(cls: type[Strategy], ref: StrategyRef) -> dict[str, Any] | None:
    """The params a class ref pins for the whole search (``--params`` on the
    CLI), or ``None``. A name the class does not declare is a
    ``ValidationError``. A registered strategy ref pins nothing."""
    if ref.class_path is None or not ref.params:
        return None
    known = {spec.name for spec in cls.parameter_spec()}
    unknown = sorted(set(ref.params) - known)
    if unknown:
        raise ValidationError(
            f"{class_path_of(cls)} has no parameter {', '.join(unknown)} "
            f"(it has {', '.join(sorted(known)) or 'none'})"
        )
    return dict(ref.params)


def check_search_size(
    cls: type[Strategy], request: LabRunOptions, pinned: Mapping[str, Any] | None
) -> None:
    """``ValidationError`` when the request's tuner refuses its search at
    the request's budget (a grid larger than the budget with ``oversize =
    "refuse"``, REQ-LAB-TUNE-10), so it fails before it is queued."""
    refusal = getattr(build_tuner(request), "refusal", None)
    if not callable(refusal):
        return
    try:
        space = fix_params(cls.parameter_spec(), dict(pinned or {}))
    except ValueError:  # the run reports a bad pin in its own words
        return
    reason = refusal(space, request.budget)
    if reason:
        raise ValidationError(f"tuner {request.tuner}: {reason}")


def job_started_by(state: Any, job_id: str) -> str | None:
    """Who started job ``job_id`` (REQ-LAB-LEDG-10): its owner, else the lab
    worker that runs it, else the scheduler (a job nobody owns). ``None``
    when the job is not in this state store."""
    try:
        rows = state.sql("SELECT owner_id, worker_id FROM jobs WHERE id = ?", [job_id])
    except Exception as exc:  # the record must never stop a run
        _log.warning("lab.started_by.unknown", job_id=job_id, error=str(exc))
        return None
    if not rows:
        return None
    owner, worker = rows[0]["owner_id"], rows[0]["worker_id"]
    if owner:
        return starter("user", str(owner))
    if worker:
        return starter("worker", str(worker))
    return starter("scheduler")


def lab_costs(settings: Any, request: Any) -> CostModelSettings:
    """The request's cost model, else the configured ``[backtest.costs]``,
    with the crypto fees of its exchange (REQ-LEAD-COIN-1)."""
    option = request.cost_model
    costs = _cost_settings(option) if option is not None else settings.backtest.costs
    return _exchange_costs(costs, request)


def _exchange_costs(costs: CostModelSettings, request: Any) -> CostModelSettings:
    """A run that was asked to cost nothing still costs nothing."""
    exchange = getattr(request, "crypto_exchange", None)
    if exchange is None or costs_are_zero(costs):
        return costs
    return CostModelSettings.for_crypto_exchange(exchange, base=costs)


def taxed_lab_costs(settings: Any, request: Any, lake: Any) -> CostModelSettings:
    """:func:`lab_costs` with the market taxes of the request's names over
    its window (:mod:`stonks.backtest.tax_facts`)."""
    costs = lab_costs(settings, request)
    if lake is None or not costs.market_taxes.enabled:
        return costs
    exempt = settings.backtest.costs.market_taxes.exempt
    if isinstance(request.cost_model, str) and exempt:
        # a named preset knows no ticker, so the shares an admin exempted count too
        taxes = costs.market_taxes.model_copy(update={"exempt": exempt})
        costs = costs.model_copy(update={"market_taxes": taxes})
    return with_tax_facts(
        costs,
        lake,
        _requested_universe(request, lake),
        start=request.start,
        end=request.end,
    )


def execute_lab_run(
    settings: Any,
    cls: type[Strategy],
    request: LabRunRequest,
    *,
    lake: Any,
    state: Any = None,
    progress: JobContext | None = None,
    register: RegisterFn | None = None,
    fixed_params: Mapping[str, Any] | None = None,
    parallel: ParallelSettings | None = None,
    data_ensurer: Any = None,
    shortfall: EnsureShortfall | None = None,
    family: str | None = None,
    job_id: str | None = None,
    keep: bool = False,
    sender: Sender | None = None,
    started_by: str | None = None,
) -> LabExecution:
    """Count the run, then :func:`_execute_lab_run` (all arguments are there).

    Every route that runs a rule strategy through the lab comes here, so this
    is where its window stops at the practice end and its look is counted
    (:mod:`stonks.app.fair_tests`). ``sender`` defaults to the owner of
    ``progress``'s job, else to the shell. ``started_by`` names who or what
    started it on the ledger row (REQ-LAB-LEDG-10): by default the owner of
    ``progress``'s job (:func:`job_started_by`). Without a ``state`` there is
    nobody to count for."""

    def run(request: LabRunRequest, watch: Watch) -> LabExecution:
        return _execute_lab_run(
            settings,
            cls,
            request,
            lake=lake,
            state=state,
            progress=progress,
            register=register,
            fixed_params=fixed_params,
            parallel=parallel,
            data_ensurer=data_ensurer,
            shortfall=shortfall,
            family=family,
            job_id=job_id,
            keep=keep,
            watch=watch,
            flow=flow,
            started_by=started_by,
        )

    flow: Flow | None = None
    if state is None:
        return run(request, Watch())
    fair = FairTests(settings, state)
    if sender is None:
        sender = fair.sender_of_job(getattr(progress, "job_id", None))
    flow = fair.flow(cls, fixed_params, sender=sender, strategy_id=request.strategy.strategy_id)
    request, sender = fair.cut(flow, request, sender)
    with fair.looking(
        flow,
        request,
        kind="lab_run",
        costs=lab_costs(settings, request),
        sender=sender,
        keep_open=(JobParked,),
    ) as watch:
        execution = run(request, watch)
    return replace(execution, check=watch.check)


def _execute_lab_run(
    settings: Any,
    cls: type[Strategy],
    request: LabRunRequest,
    *,
    lake: Any,
    state: Any,
    progress: JobContext | None,
    register: RegisterFn | None,
    fixed_params: Mapping[str, Any] | None,
    parallel: ParallelSettings | None,
    data_ensurer: Any,
    shortfall: EnsureShortfall | None,
    family: str | None,
    job_id: str | None,
    keep: bool,
    watch: Watch,
    flow: Flow | None,
    started_by: str | None,
) -> LabExecution:
    """Tune ``cls`` on ``lake`` and run the survival suite; the one lab-run
    code path (see the module doc).

    ``family`` names the research session the run belongs to (roadmap 22.9,
    the assistant's research loop): trial-counting tests see the family's
    trials too. Only in-process callers set it, never a request.

    ``state`` (an open ``SqliteState``) enables the trial ledger and is
    required to register. ``register`` replaces the plain registry
    registration (the Studio links its draft too); with
    ``register_if_passes`` neither runs on a failed verdict. ``progress``
    adds job progress and cancellation checks between trials and tests.
    ``parallel`` defaults to ``[lab.parallel]``. ``fixed_params`` pin
    parameters for the whole search (``--params`` on the CLI).
    ``data_ensurer`` (a :class:`~stonks.ingest.ensure.DataEnsurer`) fetches
    missing bars before the preflight (``stonks lab run --ensure-data``).
    ``shortfall`` is what a fetch that already ran could not get
    (REQ-DATA-ENS-10).
    ``keep`` keeps the fitted strategy of a passing run that was not asked
    to register, so it can go on trial later (REQ-LAB-XAREA-7).
    ``job_id`` (default: ``progress``'s job) links the ledger run to its
    job, so the trials so far can be read while it runs. The run reports
    its stages to the ambient progress tracker (``lab_run_stages``).
    ``watch`` carries the earlier looks at the strategy to the luck bar and
    gets the result to count. ``flow`` is the rule and its lineage, for the
    summary of the result."""
    interval = _parse_interval(request.interval)
    check_heatmap_axes(cls, request.heatmap, set(fixed_params or {}))
    check_search_size(cls, request, fixed_params)
    workers = parallel or settings.lab.parallel
    tuner = build_tuner(request, workers)
    objective: Objective = lab_objectives()[request.objective]()
    tests: list[SurvivalTest] = [
        build_survival_test(name, _test_options(name, request, settings.lab.walk_forward))
        for name in request.suite()
    ]
    if state is not None:
        _bind_registry(
            tests, StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        )
    if progress is not None:
        objective = _CancellableObjective(objective, progress)
        tests = [_CancellableTest(t, progress) for t in tests]
    ledger = TrialLedger(state, settings.registry.artifacts_dir) if state is not None else None
    run_job = job_id if job_id is not None else getattr(progress, "job_id", None)
    if started_by is None and state is not None and isinstance(run_job, str):
        started_by = job_started_by(state, run_job)
    runner = LabRunner(
        tuner=tuner,
        objective=objective,
        suite=SurvivalSuite(tests),
        budget=request.budget,
        ledger=ledger,
        settings=settings,
        preflight=settings.lab.preflight if request.preflight is None else request.preflight,
        strict_preflight=(
            settings.lab.strict_preflight
            if request.strict_preflight is None
            else request.strict_preflight
        ),
        data_ensurer=data_ensurer,
        shortfall=shortfall,
        heatmap=request.heatmap,
        parallel=workers,
        job_id=run_job,
        parking=_run_parking(progress),
        started_by=started_by,
        lineage=watch.evidence,
    )
    stages = current()
    plan(
        lab_run_stages(
            heatmap=request.heatmap is not None, benchmark=True, register=request.registers
        )
    )
    dataset = lab_dataset(settings, request, lake, interval)
    try:
        result = runner.run(
            cls,
            dataset,
            fixed_params=fixed_params,
            hypothesis=request.hypothesis,
            premortem=request.premortem,
            family=family,
        )
    except PreflightError as exc:  # the data can't support the run
        raise ValidationError(str(exc)) from None
    with step("benchmark", "Comparing with the benchmark", weight=1):
        # the runner resolves a stored universe on its own copy of the dataset
        dataset = with_strategy_references(prepare_dataset(dataset)[0], cls, fixed_params)
        validation = _validation_report(result, dataset)
        benchmark = getattr(validation, "benchmark", None)
        moments = _validation_moments(validation)
    judged = flow is None or report_judged(validation)
    if state is not None:
        _keep_outcome(state, result, validation, dataset, judged=judged)
        _keep_lockbox_answer(settings, state, result, validation, request, judged=judged)
    check = watch.show(
        report=validation,
        # the backtest's fingerprint: the two are one look at one set
        fingerprint=(
            backtest_fingerprint(lake, result.strategy, request, _requested_universe(request, lake))
            if watch.evidence is not None
            else None
        ),
        n_trials=result.n_trials_run,
    )

    registered: str | None = None
    if request.register_if_passes and result.verdict != "pass":
        stages.child_status("register", "skipped")
        _log.info(
            "lab.not_registered", run_id=result.run_id, reason="verdict", verdict=result.verdict
        )
    elif request.registers:
        if state is None:
            raise ValueError("registering a lab run needs the state store")
        with step("register", "Putting it on trial", weight=1):
            registered = _register_result(settings, state, result, register, validation)
        _log.info(
            "lab.registered", run_id=result.run_id, strategy_id=registered, verdict=result.verdict
        )
    fitted: str | None = None
    if keep and state is not None and registered is None:
        artifacts = settings.registry.artifacts_dir
        fitted = keep_fitted(
            StrategyRegistry(state=state, artifacts_dir=artifacts),
            result,
            meta=_registration_meta(result, validation),
        )
    summary: FlowResultView | None = None
    if flow is not None and check is not None:
        names = _requested_universe(request, lake)
        summary = flow_result(
            validation,
            flow=flow,
            check=check,
            holding=holding_curves(
                dataset.lake,
                validation,
                universe=names,
                interval=interval,
                market=DEFAULT_BENCHMARK,
            ),
            costs_off=costs_are_zero(lab_costs(settings, request)),
            survived=result.verdict == "pass",
            on_trial=registered is not None,
            currency=validation.currency,
        )
    return LabExecution(
        result=result,
        registered_id=registered,
        benchmark=benchmark,
        summary=summary,
        fitted_sha256=fitted,
        validation=_window_or_none(scoring_window(dataset, result.strategy)),
        window=dataset.full_window,
        validation_moments=moments,
        validation_sharpe=finite(validation.sharpe) if judged else None,
        haircut_sharpe=haircut_of(validation, result.n_trials_class) if judged else None,
    )


def _validation_moments(report: BacktestReport) -> ReturnMoments | None:
    """The moments of ``report``'s per-bar returns, or ``None``."""
    try:
        return return_moments(np.asarray(report.returns, dtype=float))
    except Exception as exc:  # a ranking input, never a reason to fail the run
        _log.warning("lab.validation_moments.failed", error=str(exc))
        return None


def _window_or_none(window: tuple[date, date]) -> tuple[date, date] | None:
    """``window``, or ``None`` for an empty one (no session after the
    embargo)."""
    return window if window[0] <= window[1] else None


def _bind_registry(tests: list[SurvivalTest], registry: StrategyRegistry) -> None:
    """Hand ``registry`` to every test that compares with registered
    strategies (``bind_registry``, e.g. ``pool_correlation``), so it reads
    the run's own state, never the one the default settings point at."""
    for test in tests:
        bind = getattr(test, "bind_registry", None)
        if callable(bind):
            bind(registry)


def _run_parking(job: Any) -> RunParking | None:
    """How a lab job's run parks for a restart: the trial under way
    finishes, the trials are kept, and the job's cursor names the ledger run
    to go on with (REQ-OPS-CD-49). ``None`` outside a job, and for a
    research session, which cannot start again from the middle."""
    if not isinstance(job, JobContext):
        return None

    def parked(run_id: str) -> None:
        job.cursor = {**_cursor(job), RUN_CURSOR: run_id}

    before = _cursor(job).get(RUN_CURSOR)
    return RunParking(
        asked=lambda: job.park_requested,
        parked=parked,
        resume_run_id=before if isinstance(before, str) else None,
        whole_trials=job.whole_units,
    )


def _between_units(job: Any) -> None:
    """The safe point between two trials, tests or sweep rows: stops a
    cancelled job, and one a restart asked to park (the job runner then
    stores its cursor)."""
    job.check_cancelled()
    if isinstance(job, JobContext):
        job.check_park(lambda: None)  # None: the cursor as it is once the job ends


def mirror_job_progress(handle: Any, job: Any, label: str) -> None:
    """Copy ``job``'s progress tree (another job this one waits for) under
    the step ``handle``, as its child ``task-0`` labelled ``label``. Best
    effort: a job with no tree, or a tree that will not parse, is skipped."""
    tree = getattr(job, "progress_tree", None)
    if tree is None:
        return
    try:
        root = tree.model_dump(mode="json") if hasattr(tree, "model_dump") else dict(tree["root"])
        root = root.get("root", root)
        handle.apply(_tree_messages(root, label))
    except Exception as exc:  # progress never fails the run
        _log.warning("lab.progress.mirror_failed", error=str(exc))


def show_ensure_report(handle: Any, job: Any) -> None:
    """End the "Fetching missing data" step ``handle`` with the data job's
    report in plain words (fetched, up to date, clipped, failed), so the
    trader reads it before the run uses the data (REQ-DATA-ENS-8). Best
    effort: a result that is not a report leaves the step as it was."""
    from stonks.ingest.ensure import EnsureReport, ensure_sentence

    try:
        report = EnsureReport.model_validate(getattr(job, "result", None))
    except Exception:
        return
    handle.detail(ensure_sentence(report))


def _tree_messages(root: dict[str, Any], label: str) -> list[WorkerMessage]:
    """``WorkerMessage``s rebuilding ``root`` (a snapshot's root node) as
    task 0: the root itself, then every started node below it."""
    out = [_message(root, (), label)]

    def walk(node: dict[str, Any], path: tuple[str, ...]) -> None:
        for child in node.get("children") or []:
            if child.get("status") == "pending":
                continue
            child_path = (*path, str(child["key"]))
            out.append(_message(child, child_path, None))
            walk(child, child_path)

    walk(root, ())
    return out


def _message(node: dict[str, Any], path: tuple[str, ...], label: str | None) -> WorkerMessage:
    status = node.get("status") or "running"
    return WorkerMessage(
        task_index=0,
        path=path,
        op="running" if status == "pending" else status,
        done=int(node.get("done") or 0),
        total=node.get("total"),
        label=label or node.get("label"),
        unit=node.get("unit"),
        detail=node.get("detail"),
        weight=float(node.get("weight") or 1.0),
    )


def lab_dataset(
    settings: Any, request: LabRunRequest, lake: Any, interval: Interval | None = None
) -> LabDataset:
    """The request's :class:`LabDataset` on ``lake`` (``ValidationError``
    when the window can't hold it)."""
    embargo = request.embargo_bars
    try:
        return LabDataset(
            lake=lake,
            universe=list(request.universe),
            start=request.start,
            end=request.end,
            train_ratio=request.train_ratio,
            interval=interval or _parse_interval(request.interval),
            costs=taxed_lab_costs(settings, request, lake),
            benchmark=lab_benchmark(settings, request.benchmark),
            embargo_bars=settings.lab.embargo_bars if embargo is None else embargo,
            execution=settings.backtest.execution,
            construction=settings.backtest.construction,
            universe_id=request.universe_id,
            lots=getattr(settings.backtest, "lots", None),
            delisting=getattr(settings.backtest, "delisting", None),
            account_currency=request.account_currency,
        )
    except ValueError as exc:  # e.g. [lab] embargo_bars leaves no validation window
        raise ValidationError(str(exc)) from None


def build_data_ensurer(
    settings: Any,
    lake: Any,
    source: Any,
    *,
    on_demand: bool = False,
    stop: Callable[[], bool] | None = None,
) -> DataEnsurer:
    """A :class:`~stonks.ingest.ensure.DataEnsurer` over ``source`` with the
    ``[ensure]`` settings and the configured ingest pipeline. ``on_demand``:
    a fetch a person started, which draws from the global vendor budget and
    never from the tick's and backfill's reserve (REQ-QUAL-OPEN-20); wrap
    the call in :func:`vendor_budget_errors`. ``stop`` ends the fetch early
    between two tickers (``DataEnsurer.left`` names the rest)."""
    budget = None
    if on_demand:
        from stonks.ingest.vendor_budget import VendorBudget

        budget = VendorBudget(source.fetch_usage, settings.ensure.vendor_budget)
    return DataEnsurer(
        lake,
        source,
        settings.ensure,
        pipeline_factory=lambda src, lk: build_ingest_pipeline(settings, src, lk, stop=stop),
        budget=budget,
        quality=getattr(getattr(settings, "ingest", None), "quality", None),
    )


@contextmanager
def vendor_budget_errors() -> Iterator[None]:
    """A fetch past the global vendor budget as a plain 409 (and a plain
    job error)."""
    from stonks.ingest.vendor_budget import VendorBudgetExhausted

    try:
        yield
    except VendorBudgetExhausted as exc:
        raise ConflictError(str(exc)) from None


def lab_benchmark(settings: Any, option: str | None) -> str:
    """The request's benchmark spec, else ``[lab] benchmark``."""
    return option if option is not None else settings.lab.benchmark


def _validation_report(result: LabRunResult, dataset: LabDataset) -> BacktestReport:
    """The fitted strategy over the validation window, embargoed for it
    (one more backtest), with its ``benchmark`` unless off or unpriced."""
    return run_backtest(result.strategy, dataset, scoring_window(dataset, result.strategy))


def _keep_outcome(
    state: Any,
    result: LabRunResult,
    validation: BacktestReport,
    dataset: LabDataset,
    *,
    judged: bool,
) -> None:
    """Store what the run found beside its ledger row, for the run compare
    (REQ-LAB-UI-7). The verdict is recorded already, so a failed write
    costs the stored curves, never the run. A rule strategy with too few
    trades to judge keeps no yearly or ratio figure (REQ-FLOW-HONEST-10)."""
    try:
        outcome = outcome_of(
            result.survival_reports,
            validation,
            validation.currency,
            n_trials=result.n_trials_class,
        )
        if not judged:
            outcome = outcome.model_copy(
                update={
                    "validation_sharpe": None,
                    "haircut_sharpe": None,
                    "haircut_trials": None,
                    "benchmark": unjudged_benchmark(outcome.benchmark),
                }
            )
        save_outcome(state, result.run_id, outcome)
    except Exception as exc:
        _log.warning("lab.outcome.not_saved", run_id=result.run_id, error=str(exc))


def _keep_lockbox_answer(
    settings: Any,
    state: Any,
    result: LabRunResult,
    validation: BacktestReport,
    request: LabRunRequest,
    *,
    judged: bool,
) -> None:
    """What the kept back months said, when an admin let the run read them
    (REQ-LEAD-LIB-2). A failed write costs the answer, never the run."""
    try:
        fair = FairTests(settings, state)
        start = fair.lockbox_start()
        if start is None or not fair.opens_lockbox(request):
            return
        policy = settings.golive
        answer = lockbox_answer(
            validation.equity_dates,
            validation.equity_curve,
            start,
            min_sessions=policy.min_days,
            drop_multiple=policy.quit_drawdown_multiple,
        )
        if not judged:
            answer = replace(answer, answer="too_little", reason="too few trades to judge")
        keep_answer(
            state,
            rules_key(result.strategy),
            answer,
            run_id=result.run_id,
            lockbox_start=start,
            window_end=_as_day(request.end),
        )
    except Exception as exc:
        _log.warning("lab.lockbox_answer.not_saved", run_id=result.run_id, error=str(exc))


def _registration_meta(result: LabRunResult, validation: BacktestReport | None) -> dict[str, Any]:
    """The run's provenance for ``meta.json``, with the ``validation``
    backtest's daily returns, so a list can fold strategies that are almost
    the same (REQ-LEAD-LIB-8). A run put on trial later keeps the same."""
    meta = dict(result.artifact_meta)
    if validation is not None:
        try:
            meta["test_returns"] = daily_test_returns(
                validation.equity_dates, validation.equity_curve
            )
        except Exception as exc:  # the returns only fold lists: never block registering
            _log.warning("lab.test_returns_not_kept", run_id=result.run_id, error=str(exc))
    return meta


def _register_result(
    settings: Any,
    state: Any,
    result: LabRunResult,
    register: RegisterFn | None,
    validation: BacktestReport | None = None,
) -> str:
    """Register ``result``'s strategy as ``shadow`` with the run's
    provenance in ``meta.json`` and a ``status_changes`` row naming the run
    (REQ-LAB-XAREA-1), all in one registry write. When it fails nothing is
    registered, the ledger keeps the run and its verdict, and the run ends
    with :class:`LabRegisterFailed` (REQ-LAB-RUN-16)."""
    reports = list(result.survival_reports)
    reason = registration_reason(result.run_id)
    meta = _registration_meta(result, validation)
    try:
        if register is not None:
            return register(result.strategy, reports, meta=meta, reason=reason)
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        return registry.register(
            result.strategy, reports, meta=meta, actor=LAB_ACTOR, reason=reason
        )
    except AppError:
        raise
    except Exception as exc:
        _log.error(
            "lab.register_failed",
            run_id=result.run_id,
            verdict=result.verdict,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        outcome = "passed" if result.verdict == "pass" else "failed"
        raise LabRegisterFailed(
            f"The run {outcome} and its record is kept, but saving the strategy to the "
            "registry failed, so nothing was registered. Try the run again."
        ) from exc


def _requested_universe(request: Any, lake: Any) -> list[str]:
    """The request's tickers, or its stored universe's members over the window."""
    tickers = list(request.universe)
    universe_id = getattr(request, "universe_id", None)
    if tickers or not universe_id:
        return tickers
    return list(lake.members_between(universe_id, request.start, request.end))


_Ran = tuple[BacktestReport, SimulatedBroker, Backtester]


def _with_tick_fills(
    settings: Any,
    strategy: Strategy,
    bar_fills: Callable[[], FillModel],
    run: Callable[[Strategy, FillModel], _Ran],
) -> _Ran:
    """``run`` with fills from the stored trades and quotes of days that are
    over, then the same on bars alone to put beside it (REQ-LEAD-TICK-4), with
    a copy of the strategy that remembers nothing of the first test."""
    ticks = StoredTicks(RawTradeStore(settings.raw_trades.dir), before=SYSTEM_CLOCK.now().date())
    model = TickFillModel(bar_fills(), ticks)
    report, broker, backtester = run(strategy, model)
    from_bars = all(model.source_of(f.order_client_id) == "bars" for f in broker.fills)
    # with no tick used the two are the same test, so it runs once
    alone = report if from_bars else run(fresh_copy(strategy), bar_fills())[0]
    sources = count_sources(
        model,
        broker.fills,
        BarOnlyResult(
            final_return=alone.final_return,
            sharpe=alone.sharpe,
            max_drawdown=alone.max_drawdown,
            n_trades=alone.trade_stats.n_trades,
            costs_paid=alone.trade_stats.costs_paid,
        ),
    )
    return replace(report, fill_sources=sources), broker, backtester


def backtest_report(
    settings: Any, strategy: Strategy, request: Any, lake: Any
) -> tuple[BacktestReport, Interval]:
    """Backtest ``strategy`` for a request carrying a window and
    :class:`BacktestOptions`; the report has its trade ledger attached."""
    interval = _parse_interval(request.interval)
    # 22.10: a cost-aware strategy decides with the costs this backtest charges
    costs = taxed_lab_costs(settings, request, lake)
    bind_costs(strategy, costs)
    rules = _cost_rules(settings, request)
    if rules.settings is not None:
        rules = replace(rules, settings=costs)
    if _backtest_costs_zero(settings, request):
        _log.warning(
            "backtest.zero_costs",
            strategy=getattr(strategy, "id", type(strategy).__name__),
            hint="results ignore fees, spread and impact; pass a cost model",
        )
    execution = settings.backtest.execution

    def new_broker(fill_model: FillModel) -> SimulatedBroker:
        return SimulatedBroker(
            portfolio=Portfolio(cash=request.initial_cash, positions={}),
            slippage_bps=request.slippage_bps,
            fee_per_trade=request.fee_per_trade,
            cost_model=rules.settings.build() if rules.settings is not None else None,
            fill_model=fill_model,
            settlement_days=execution.settlement_days,
        )

    universe = _requested_universe(request, lake)
    universe_id = getattr(request, "universe_id", None)
    if not universe and universe_id:
        raise ValidationError(f"universe {universe_id!r} has no members in the window")
    benchmark = lab_benchmark(settings, getattr(request, "benchmark", None))
    config = BacktestConfig(
        start=request.start,
        end=request.end,
        universe=universe,
        interval=interval,
        threshold=request.threshold,
        rebalance_every_bars=request.rebalance_every_bars,
        construction=settings.backtest.construction,
        # Load every name of the window, trade each only while a member
        # (point in time, P14, BE-07).
        universe_id=universe_id,
        lots=getattr(settings.backtest, "lots", None),
        delisting=getattr(settings.backtest, "delisting", None),
        # The strategy lists only this run's names (universe, references,
        # benchmark), as the lab does: a cross-sectional strategy with an
        # empty universe param never ranks the whole lake (P49). The
        # 2026-12-08 incident: one API backtest loaded every series.
        listed_tickers=listed_tickers(universe, benchmark, strategy) if universe else None,
        account_currency=getattr(request, "account_currency", None),
    )
    refuse_missing_rates(universe, request, lake, interval)

    def run(tested: Strategy, fill_model: FillModel) -> _Ran:
        broker = new_broker(fill_model)
        backtester = Backtester(strategies=[tested], broker=broker, lake=lake, config=config)
        done = backtester.run()
        return (
            with_trades(done, broker.fills, reference_price=broker.reference_price),
            broker,
            backtester,
        )

    if getattr(request, "fill_from", "bars") == "trades":
        report, broker, backtester = _with_tick_fills(settings, strategy, execution.fill_model, run)
    else:
        report, broker, backtester = run(strategy, execution.fill_model())
    report = replace(report, costs=costs_paid(broker, rules, start=request.initial_cash))
    if not broker.fills:
        # REQ-LAB-RUN-20: a run that traded nothing says why
        reason = explain_no_trades(
            strategy,
            lake=lake,
            universe=universe,
            interval=interval,
            start=_as_day(request.start),
            end=_as_day(request.end),
            activity=backtester.activity,
        )
        _log.info("backtest.no_trades", strategy=report.strategy_id, code=reason.code)
        report = replace(report, no_trades=reason)
    curve = benchmark_curve(
        lake,
        benchmark,
        report.equity_dates,
        universe=config.universe,
        interval=interval,
        initial_value=report.equity_curve[0] if report.equity_curve else 1.0,
        currency=report.currency,
    )
    # REQ-STRAT-STUDIO-24: next to a single-ticker benchmark, the
    # equal-weight universe too, bought on the first day and held (P15).
    equal_weight = None
    if curve is not None and curve.name != EQUAL_WEIGHT:
        equal_weight = benchmark_curve(
            lake,
            EQUAL_WEIGHT,
            report.equity_dates,
            universe=config.universe,
            interval=interval,
            initial_value=report.equity_curve[0] if report.equity_curve else 1.0,
            currency=report.currency,
        )
    return with_benchmark(report, curve, equal_weight), interval


@dataclass(frozen=True)
class CountedBacktest:
    """A backtest's report, the request it really ran (its window cut at the
    practice end) and how it counts."""

    report: BacktestReport
    interval: Interval
    request: Any
    check: TestCheck | None
    #: What a rule strategy's result says (:mod:`stonks.app.flow_result`).
    summary: FlowResultView | None = None


def counted_backtest(
    settings: Any,
    strategy: Strategy,
    request: Any,
    lake: Any,
    state: Any,
    *,
    sender: Sender,
    strategy_id: str | None = None,
) -> CountedBacktest:
    """:func:`backtest_report` for a person: every route that backtests a
    strategy comes here, so a rule strategy's window stops at its practice
    end and its look is counted (:mod:`stonks.app.fair_tests`)."""
    fair = FairTests(settings, state)
    flow = fair.flow(strategy, sender=sender, strategy_id=strategy_id)
    request, sender = fair.cut(flow, request, sender)
    with fair.looking(
        flow,
        request,
        kind="backtest",
        costs=lab_costs(settings, request),
        sender=sender,
        keep_open=(JobParked,),
    ) as watch:
        with measure() as clock, timed("reporting"):  # the engine times its own parts
            report, interval = backtest_report(settings, strategy, request, lake)
        report = replace(report, timing=clock.split())
        summary: FlowResultView | None = None
        if flow is not None:
            names = _requested_universe(request, lake)
            holding = holding_curves(
                lake, report, universe=names, interval=interval, market=DEFAULT_BENCHMARK
            )
            check = watch.show(
                report=report, fingerprint=backtest_fingerprint(lake, strategy, request, names)
            )
            assert check is not None  # a flow always counts
            summary = flow_result(
                report,
                flow=flow,
                check=check,
                holding=holding,
                costs_off=_backtest_costs_zero(settings, request),
                currency=report.currency,
            )
    return CountedBacktest(report, interval, request, watch.check, summary)


def _as_day(value: date | datetime) -> date:
    return value.date() if isinstance(value, datetime) else value


def refuse_missing_rates(universe: list[str], request: Any, lake: Any, interval: Interval) -> None:
    """REQ-LAB-DATA-15: refuse a test on shares in several currencies when
    the exchange rates over its window are not stored (``ValidationError``)."""
    money = load_account_money(
        lake,
        universe,
        currency=getattr(request, "account_currency", None),
        end=_as_day(request.end),
        interval=interval,
    )
    gaps = rate_gaps(money, _as_day(request.start), _as_day(request.end))
    if gaps:
        raise ValidationError(gaps_message(money, gaps, _as_day(request.start)))


def refuse_untradeable(strategy: Strategy, request: Any, lake: Any) -> None:
    """REQ-LAB-RUN-21: refuse, before a job starts, a backtest that can
    never trade: a model never fitted, or a strategy whose fixed names are
    all outside the universe over the window (``ValidationError``)."""
    universe = _requested_universe(request, lake)
    reason = refusal(strategy, universe)
    if reason is not None:
        raise ValidationError(reason.message)
    refuse_missing_rates(universe, request, lake, _parse_interval(request.interval))


def backtest_result(report: BacktestReport, interval: Interval, request: Any) -> BacktestResult:
    """The API view of a backtest report (equity, drawdown, trades, stats)."""
    currency = report.currency
    stamps = [_as_datetime(ts) for ts in report.equity_dates]
    stats = report.trade_stats
    bench: BenchmarkResult | None = getattr(report, "benchmark", None)
    ew: BenchmarkResult | None = getattr(report, "equal_weight", None)
    return BacktestResult(
        strategy_id=report.strategy_id,
        currency=currency,
        converted_from=list(report.converted_from),
        interval=interval.code,
        start=request.start,
        end=request.end,
        final_return=finite(report.final_return),
        sharpe=finite(report.sharpe),
        max_drawdown=finite(report.max_drawdown),
        cagr=finite(report.cagr),
        profit_factor=finite(report.bar_profit_factor),
        equity=[
            EquityPoint(timestamp=ts, value=float(v))
            for ts, v in zip(stamps, report.equity_curve, strict=True)
        ],
        drawdown=[
            EquityPoint(timestamp=ts, value=float(dd))
            for ts, dd in zip(stamps, bt_metrics.drawdowns(report.equity_curve), strict=True)
        ],
        trade_count=stats.n_trades,
        trade_stats=TradeStatsView(
            n_trades=stats.n_trades,
            n_open=stats.n_open,
            win_rate=stats.win_rate,
            avg_win=stats.avg_win,
            avg_loss=stats.avg_loss,
            payoff_ratio=finite(stats.payoff_ratio),
            expectancy=stats.expectancy,
            trade_profit_factor=finite(stats.trade_profit_factor),
            avg_bars_held=stats.avg_bars_held,
            exposure=stats.exposure,
            turnover_annual=stats.turnover_annual,
            costs_paid=stats.costs_paid,
            cost_drag_annual=stats.cost_drag_annual,
        ),
        trades=[
            TradeView(
                ticker=t.ticker,
                entry_ts=t.entry_ts,
                exit_ts=t.exit_ts,
                qty=t.qty,
                entry_px=t.entry_px,
                exit_px=t.exit_px,
                pnl=t.pnl,
                return_pct=t.return_pct,
                bars_held=t.bars_held,
                fees=t.fees,
                is_open=t.is_open,
            )
            for t in report.trades
        ],
        sortino=finite(report.sortino),
        calmar=finite(report.calmar),
        ulcer_index=finite(report.ulcer_index),
        max_dd_duration_bars=report.max_dd_duration_bars,
        var_95=finite(report.var_95),
        es_95=finite(report.es_95),
        skew=finite(report.skew),
        kurtosis=finite(report.kurtosis),
        lots=LotView.model_validate(report.lots.to_dict()) if report.lots is not None else None,
        costs=BacktestCostsView.of(report.costs, currency) if report.costs is not None else None,
        no_trades=(
            NoTradesView.model_validate(report.no_trades.view())
            if report.no_trades is not None
            else None
        ),
        fitness=finite(report.fitness),
        benchmark=BenchmarkStatsView.of(bench) if bench is not None else None,
        benchmark_equity=(
            [
                EquityPoint(timestamp=ts, value=float(v))
                for ts, v in zip(stamps, bench.curve.values, strict=True)
            ]
            if bench is not None
            else []
        ),
        timing=TimingView.of(report.timing),
        fill_sources=FillSourcesView.of(report.fill_sources),
        equal_weight=BenchmarkStatsView.of(ew) if ew is not None else None,
        equal_weight_equity=(
            [
                EquityPoint(timestamp=ts, value=float(v))
                for ts, v in zip(stamps, ew.curve.values, strict=True)
            ]
            if ew is not None
            else []
        ),
    )


class LabService:
    def __init__(self, context: AppContext, strategies: StrategyService, runner: JobRunner) -> None:
        self._ctx = context
        self._strategies = strategies
        self._runner = runner
        # Cooperative: the bar loop checks for a cancel on every bar, and a
        # cancel interrupts the lake query the backtest is in.
        runner.register(BACKTEST_JOB, self._handle_backtest, cancellable=True, restart="wait")
        # Cooperative: stops between tuning trials and survival tests.
        runner.register(LAB_RUN_JOB, self._handle_lab_run, cancellable=True, restart="wait")
        # Fetching a lab run's missing bars writes the lake: one writer lane.
        runner.register(
            LAB_ENSURE_JOB,
            self._handle_lab_ensure,
            lock="lake_write",
            operation=False,
            restart="checkpoint",
        )
        # Cooperative: stops between tasks and inside a task's backtests.
        runner.register(LAB_SWEEP_JOB, self._handle_sweep, cancellable=True, restart="wait")
        # The fairness cap (REQ-LAB-PAR-5): a person's third lab job waits.
        self._fairness = fairness_for(context)
        runner.set_start_gate(self._fairness.may_start)
        # REQ-LAB-PROG-11 and 14: a long job tells its owner when it ends.
        runner.add_finish_listener(
            JobFinishNotices(
                runner.store,
                threshold_seconds=lambda: 60.0 * context.settings.lab.finish_notice_minutes,
                publish=self._publish,
            )
        )
        self.lockbox = LabLockbox(context)
        self._universe_access = UniverseAccess(context)

    def _publish(self, event: Any) -> None:
        """Queue ``event`` on the person's feed and their channels."""
        from stonks.notify.router import configured_router

        with self._ctx.state() as state:
            configured_router(state).publish(event)

    # ---- backtests ---------------------------------------------------------

    def check_lab_quota(self, owner_id: str | None) -> None:
        """Open sign-up quotas: lab jobs a day and at once (429
        ``quota_exceeded``), then the fairness cap of lab jobs waiting and
        running per person (429 ``lab_queue_full``, REQ-LAB-PAR-5). Admins
        are exempt from both."""
        from stonks.quotas.service import quotas_for

        quotas = quotas_for(self._ctx)
        quotas.check(owner_id, "lab_jobs_per_day")
        quotas.check(owner_id, "lab_jobs_running")
        self._fairness.check_submit(owner_id)

    def check_request_limits(
        self, request: Any, *, owner_id: str | None = None, ranking: bool = False
    ) -> None:
        """REQ-LAB-PERF-1: refuse, in words and before any job starts, a
        request over ``[lab.limits]`` (tickers, and window per interval).
        ``ranking``: the strategy ranks its universe, so daily bars take more
        tickers (owner LEAD8).
        A stored universe counts its members over the window, and must be one
        ``owner_id`` may read (REQ-UNIV-SET-23)."""
        interval = _parse_interval(request.interval)
        n = len(getattr(request, "universe", None) or [])
        self._universe_access.check_strategy(
            owner_id,
            getattr(request, "strategy", None),
            registers=bool(getattr(request, "registers", False)),
        )
        universe_id = getattr(request, "universe_id", None)
        if universe_id is not None:
            self._universe_access.check_usable(owner_id, universe_id)
            with self._ctx.lake() as lake:
                n = max(n, len(lake.members_between(universe_id, request.start, request.end)))
        try:
            check_request_limits(
                self._ctx.settings.lab.limits,
                intraday=interval.is_intraday,
                start=request.start,
                end=request.end,
                n_tickers=n,
                ranking=ranking,
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from None

    def check_window(self, request: Any) -> None:
        """REQ-LAB-RUN-14: refuse, in words and before any job starts, a
        window that ends in the future, or one the lake holds no priced bar
        of for the run's tickers. A run that fetches missing data first
        (``ensure_data``) skips the lake check."""
        today = self.lockbox.today()
        if request.end > today:
            raise ValidationError(
                f"the window ends on {request.end}, which is in the future (today is "
                f"{today}): pick an end on or before today"
            )
        if getattr(request, "ensure_data", False):
            return
        interval = _parse_interval(request.interval)
        tickers = list(getattr(request, "universe", None) or [])
        with self._ctx.lake() as lake:
            universe_id = getattr(request, "universe_id", None)
            if universe_id is not None:
                tickers += lake.members_between(universe_id, request.start, request.end)
            coverage = lake.bar_coverage(sorted(set(tickers)), interval, request.start, request.end)
        priced = 0 if coverage.empty else int(coverage["n_window"].to_numpy().sum())
        if priced == 0:
            raise ValidationError(
                f"the lake has no priced {interval} bars for these tickers between "
                f"{request.start} and {request.end}: ingest prices for the window first, "
                "or turn on ensure_data to fetch them"
            )

    def check_lockbox(self, request: Any, *, owner_id: str | None) -> LockboxOpening | None:
        """REQ-LAB-DATA-12: a window into the lockbox needs an admin's reason."""
        return self.lockbox.check(
            end=request.end,
            reason=getattr(request, "open_lockbox_reason", None),
            owner_id=owner_id,
        )

    def cut_to_practice(
        self,
        strategy: Any,
        fixed_params: Mapping[str, Any] | None,
        request: Any,
        *,
        owner_id: str | None,
        draft_id: str | None = None,
    ) -> tuple[Any, dict[str, str]]:
        """REQ-FLOW-HONEST-7: ``request`` as it will run, its window cut at
        the practice end of the rules it tests, and the job parameters that
        remember the end that was asked for. The run checks it again."""
        with self._ctx.state() as state:
            fair = FairTests(self._ctx.settings, state)
            sender = Sender(owner_id=owner_id, draft_id=draft_id)
            ref = getattr(request, "strategy", None)
            flow = fair.flow(
                strategy,
                fixed_params,
                sender=sender,
                strategy_id=None if ref is None else ref.strategy_id,
            )
            request, sender = fair.cut(flow, request, sender)
        asked = sender.asked_end
        return request, {} if asked is None else {ASKED_END: asked.isoformat()}

    def _lab_params(self, cls: type[Strategy], ref: StrategyRef) -> dict[str, Any] | None:
        """What the run holds fixed. A registered rule strategy keeps its
        rules: without them the lab would test the class's example rules."""
        if ref.strategy_id is None:
            return pinned_params(cls, ref)
        strategy = self._strategies.resolve(ref)
        return fixed_params_of(strategy) if rule_inside(strategy) is not None else None

    def portfolio_fees[R: BaseModel](self, request: R, owner_id: str | None) -> R:
        """``request`` with the exchange of its portfolio written in, so the
        job, its rerun and its check all pay the fees it was queued with
        (REQ-LEAD-COIN-1). With no portfolio named it is the owner's first.
        Unchanged for a test with no coin, with flat costs, or with cost
        settings of its own and no portfolio named."""
        fields: Any = request
        flat = getattr(request, "slippage_bps", 0) or getattr(request, "fee_per_trade", 0)
        tickers = [str(t).upper() for t in getattr(request, "universe", None) or []]
        if fields.crypto_exchange is not None or flat:
            return request
        named = fields.portfolio_id
        if named is None and (
            isinstance(getattr(request, "cost_model", None), CostModelSettings)
            or (tickers and not any(t.endswith(".CC") for t in tickers))
        ):
            return request
        with self._ctx.state() as state:
            if named is not None:
                rows = state.sql("SELECT id, owner_id FROM portfolios WHERE id = ?", [named])
                if not rows or (owner_id is not None and rows[0]["owner_id"] != owner_id):
                    raise NotFoundError(f"portfolio {named!r} not found")
            else:
                rows = state.sql(
                    "SELECT id FROM portfolios WHERE owner_id = ? AND status = 'active'"
                    " ORDER BY id != ?, created_at, id LIMIT 1",
                    [owner_id, DEFAULT_PORTFOLIO_ID],
                )
            route = coin_settings(state, str(rows[0]["id"])).fee_route if rows else None
        return request if route is None else request.model_copy(update={"crypto_exchange": route})

    def submit_backtest(
        self,
        request: BacktestRequest,
        *,
        owner_id: str | None = None,
        draft_id: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> Job:
        """Queue a backtest. ``draft_id`` is kept with the job, so a Studio
        draft finds its last backtest again, and so is ``extra`` (what made
        it a quick test)."""
        self.check_lab_quota(owner_id)
        request = self.portfolio_fees(request, owner_id)
        _parse_interval(request.interval)
        request = self._strategies.pinned(request, owner_id)
        strategy = self._strategies.resolve(request.strategy)  # validate before queueing
        request, asked = self.cut_to_practice(
            strategy, None, request, owner_id=owner_id, draft_id=draft_id
        )
        self.check_request_limits(request, owner_id=owner_id, ranking=ranks_universe(strategy))
        with self._ctx.lake() as lake:
            refuse_untradeable(strategy, request, lake)
        params = request.model_dump(mode="json") | asked
        if draft_id is not None:
            params["draft_id"] = draft_id
        params |= dict(extra or {})
        return self._runner.submit(BACKTEST_JOB, params, owner_id=owner_id)

    def run_backtest(
        self, request: BacktestRequest, *, job: JobContext | None = None
    ) -> BacktestResult:
        return self.run_backtest_strategy(
            self._strategies.resolve(request.strategy),
            request,
            job=job,
            strategy_id=request.strategy.strategy_id,
        )

    def run_backtest_strategy(
        self,
        strategy: Strategy,
        request: Any,
        *,
        job: JobContext | None = None,
        strategy_id: str | None = None,
    ) -> BacktestResult:
        """Backtest an already-built strategy (the Studio's code drafts) with
        a request's window and :class:`BacktestOptions`. Under a ``job``, a
        cancel also interrupts the lake query the backtest is in. A code
        strategy has ``[sandbox] backtest_timeout_seconds`` for the whole
        run (REQ-STRAT-CODE-6)."""
        limit = (
            code_run_limit("backtest", self._ctx.settings.sandbox.backtest_timeout_seconds, job)
            if runs_user_code(strategy)
            else nullcontext()
        )
        with limit, self._ctx.lake() as lake, self._ctx.state() as state:
            interrupt = job.interrupting(lake.interrupt) if job is not None else nullcontext()
            with interrupt:
                ran = counted_backtest(
                    self._ctx.settings,
                    strategy,
                    request,
                    lake,
                    state,
                    sender=FairTests(self._ctx.settings, state).sender_of_job(
                        job.job_id if job is not None else None
                    ),
                    strategy_id=strategy_id,
                )
                names = _requested_universe(ran.request, lake)
                evidence = strategy_evidence(
                    lake, strategy, None, names, ran.request.start, ran.request.end
                )
        result = backtest_result(ran.report, ran.interval, ran.request)
        if ran.summary is not None and not ran.summary.judged:
            result = unjudged(result)
        return result.model_copy(
            update={
                "checks": ran.check,
                "summary": ran.summary,
                "evidence": evidence_view(evidence),
            }
        )

    def cost_models(self) -> list[CostModelPreset]:
        return [
            CostModelPreset(name=name, description=desc, settings=factory())  # type: ignore[arg-type]
            for name, (desc, factory) in _COST_MODELS.items()
        ]

    # ---- lab runs ----------------------------------------------------------

    def submit_lab_run(self, request: LabRunRequest, *, owner_id: str | None = None) -> Job:
        self.check_lab_quota(owner_id)
        request = self.portfolio_fees(request, owner_id)
        _parse_interval(request.interval)
        request = self._strategies.pinned(request, owner_id)
        cls = self._strategies.strategy_class(request.strategy)
        pinned = self._lab_params(cls, request.strategy)
        check_heatmap_axes(cls, request.heatmap, set(pinned or {}))
        check_search_size(cls, request, pinned)
        request, asked = self.cut_to_practice(cls, pinned, request, owner_id=owner_id)
        self.check_request_limits(request, owner_id=owner_id, ranking=ranks_universe(cls))
        self.check_window(request)
        opening = self.check_lockbox(request, owner_id=owner_id)
        if request.ensure_data:
            self._ctx.build_source(None)  # fail fast when it isn't configured
            from stonks.quotas.service import estimate_credits, quotas_for

            tickers = len(getattr(request, "universe", None) or [])
            if request.universe_id is not None:
                # A stored universe's members cost credits too (review M6),
                # counted as ``submit_ensure`` counts them.
                with self._ctx.lake() as lake:
                    tickers = len(
                        lake.members_between(request.universe_id, request.start, request.end)
                    )
            quotas_for(self._ctx).charge(
                owner_id, "vendor_credits_per_day", estimate_credits(request.interval, tickers)
            )
        params = request.model_dump(mode="json") | asked
        job = self._runner.submit(LAB_RUN_JOB, params, owner_id=owner_id)
        if opening is not None:
            self.lockbox.record(
                opening,
                strategy_classes=[class_path_of(cls)],
                start=request.start,
                end=request.end,
                job_id=job.id,
            )
        return job

    def run_lab(
        self,
        request: LabRunRequest,
        progress: JobContext | None = None,
        *,
        shortfall: EnsureShortfall | None = None,
    ) -> LabRunView:
        cls = self._strategies.strategy_class(request.strategy)
        return self.run_lab_class(
            cls,
            request,
            progress=progress,
            fixed_params=self._lab_params(cls, request.strategy),
            shortfall=shortfall,
            keep=progress is not None,
        )

    def lab_run_result(self, view: LabRunView) -> LabRunView:
        """A finished run's stored result with the strategy it put on trial
        since, if somebody registered it later (REQ-LAB-XAREA-7)."""
        if view.registered_strategy_id is not None or view.verdict != "pass":
            return view
        with self._ctx.state() as state:
            registered = registered_by_run(state, view.run_id)
        if registered is None:
            return view
        return view.model_copy(update={"registered_strategy_id": registered, "fitted_sha256": None})

    def register_run(self, job_id: str, view: LabRunView) -> LabRunView:
        """Put the strategy a finished, passing run fitted on trial. The
        job's owner becomes its author. Asking twice changes nothing."""
        if view.registered_strategy_id is not None:
            return view
        job = self._runner.store.get(job_id)
        sent = {} if job is None else (job.params.get("strategy") or {}).get("params") or {}
        named = own_universe(view.class_path, {**sent, **view.best_params})
        self._universe_access.refuse_unconfirmed(named)
        self._universe_access.refuse_huge(named)
        strategy_id = register_run(
            self._ctx,
            job_id=job_id,
            run_id=view.run_id,
            class_path=view.class_path,
            verdict=view.verdict,
            sha256=view.fitted_sha256,
        )
        return view.model_copy(
            update={"registered_strategy_id": strategy_id, "fitted_sha256": None}
        )

    def ensure_lab_data(
        self, request: LabRunRequest, *, job: JobContext | None = None
    ) -> EnsureReport:
        """Fetch the bars a lab run will read that the lake lacks: the
        members (or tickers) over the window plus the strategy's warm-up,
        and a benchmark ticker. Runs as the ``lab_ensure`` job, which parks
        between two tickers for a restart."""
        cls = self._strategies.strategy_class(request.strategy)
        source = self._ctx.build_source(None)
        with self._ctx.lake() as lake:
            dataset = lab_dataset(self._ctx.settings, request, lake)
            ensurer = build_data_ensurer(
                self._ctx.settings, lake, source, on_demand=True, stop=park_asked(job)
            )

            def fetch() -> EnsureReport:
                _, report = prepare_dataset(dataset, ensurer=ensurer, strategy=cls)
                return report or EnsureReport(  # no tickers to fetch
                    interval=request.interval,
                    start=request.start,
                    end=request.end,
                    source=source.source_id,
                )

            with vendor_budget_errors():
                return ensure_in_parts(job, ensurer, fetch)

    def _ensure_first(
        self, request: LabRunRequest, ctx: JobContext
    ) -> tuple[str, EnsureShortfall | None]:
        """Run the chained ``lab_ensure`` job and wait for it (checking for
        cancellation); its id, and what it could not fetch. A failed or
        partial fetch lets the run go on with a warning that names the
        tickers, and a strict run stops on it (REQ-DATA-ENS-10). A cancelled
        one still ends the run. While it waits, the "Fetching missing data"
        step mirrors that job's own progress tree each second, so the run
        shows what is being fetched. When a restart parks the data job (or
        holds it), the lab run has done nothing yet: it parks too and waits
        for the same job again."""
        job = self._ensure_job_before(ctx) or self._runner.submit(
            LAB_ENSURE_JOB,
            request.model_dump(mode="json"),
            owner_id=self._runner.store.get(ctx.job_id).owner_id,
        )
        ctx.cursor = {**_cursor(ctx), ENSURE_CURSOR: job.id}
        with step("ensure", "Fetching missing data", weight=4) as ensure:
            ensure.detail(f"Data job {job.id}")
            while True:
                final = self._runner.wait(job.id, timeout=1.0)
                mirror_job_progress(ensure, final, f"Data job {job.id}")
                if final.is_terminal:
                    break
                # one job writes at a time: the run waits its turn (REQ-LAB-XAREA-5)
                ensure.detail(
                    "Waiting for the data writer"
                    if final.status == "queued"
                    else f"Data job {job.id}"
                )
                ctx.check_cancelled()
                if not self._runner.is_tracked(job.id):
                    # read again: it may have ended since the wait gave up
                    final = self._runner.store.get(job.id)
                    if final.is_terminal:
                        break
                    if final.status != "queued":
                        raise ConflictError(f"data job {job.id} stopped without finishing")
                    if self._runner.holding:
                        raise JobParked(ctx.cursor)
                    # else: the runner is about to start it again
            if final.status == "cancelled":
                raise ConflictError(f"data job {job.id} was cancelled")
            if final.status != "succeeded":
                _log.warning("lab.ensure.failed", job_id=job.id, error=final.error)
                return job.id, EnsureShortfall.of_error(final.error)
            show_ensure_report(ensure, final)
        return job.id, EnsureShortfall.of_report(EnsureReport.model_validate(final.result))

    def _ensure_job_before(self, ctx: JobContext) -> Job | None:
        """The data job this lab run already waited for before a restart."""
        job_id = _cursor(ctx).get(ENSURE_CURSOR)
        if not isinstance(job_id, str):
            return None
        try:
            return self._runner.store.get(job_id)
        except NotFoundError:
            return None

    def run_lab_class(
        self,
        cls: type[Strategy],
        request: LabRunRequest,
        *,
        progress: JobContext | None = None,
        register: RegisterFn | None = None,
        family: str | None = None,
        fixed_params: Mapping[str, Any] | None = None,
        shortfall: EnsureShortfall | None = None,
        keep: bool = False,
        started_by: str | None = None,
    ) -> LabRunView:
        """Run :func:`execute_lab_run` for ``cls`` (``request.strategy`` is
        not resolved here) on this context's lake and state. ``family`` and
        ``fixed_params``, ``shortfall`` and ``keep``: see :func:`execute_lab_run`. A
        code strategy has ``[sandbox] lab_run_timeout_seconds`` for the whole
        run (REQ-STRAT-CODE-6)."""
        limit = (
            code_run_limit("lab run", self._ctx.settings.sandbox.lab_run_timeout_seconds, progress)
            if runs_user_code(cls, request.strategy.params, fixed_params)
            else nullcontext()
        )
        with limit, self._ctx.lake() as lake, self._ctx.state() as state:
            # a cancel stops the lake query the run is in, not only the
            # next trial or test (P49)
            interrupt = progress.interrupting(lake.interrupt) if progress else nullcontext()
            with interrupt:
                execution = execute_lab_run(
                    self._ctx.settings,
                    cls,
                    request,
                    lake=lake,
                    state=state,
                    progress=progress,
                    register=register,
                    fixed_params=fixed_params,
                    family=family,
                    shortfall=shortfall,
                    keep=keep,
                    started_by=started_by,
                )
        return execution.view()

    # ---- job handlers ------------------------------------------------------

    def _handle_backtest(self, params: dict[str, Any], ctx: JobContext) -> BacktestResult:
        result = self.run_backtest(BacktestRequest.model_validate(params), job=ctx)
        if result.no_trades is not None:
            # the job's own line says why, as the result does (REQ-LAB-RUN-20)
            ctx.progress(1.0, result.no_trades.message)
        return result

    def _handle_lab_run(self, params: dict[str, Any], ctx: JobContext) -> LabRunView:
        request = LabRunRequest.model_validate(params)
        plan(
            lab_run_stages(
                ensure=request.ensure_data,
                heatmap=request.heatmap is not None,
                benchmark=True,
                register=request.registers,
            )
        )
        ensure_job_id, shortfall = (
            self._ensure_first(request, ctx) if request.ensure_data else (None, None)
        )
        view = self.run_lab(request, progress=ctx, shortfall=shortfall)
        if view.registered_strategy_id is not None:
            with self._ctx.state() as state:
                record_job_author(
                    state, self._ctx.registry_on(state), ctx.job_id, [view.registered_strategy_id]
                )
        return view.model_copy(update={"ensure_job_id": ensure_job_id})

    def _handle_lab_ensure(self, params: dict[str, Any], ctx: JobContext) -> EnsureReport:
        return self.ensure_lab_data(LabRunRequest.model_validate(params), job=ctx)

    # ---- sweeps --------------------------------------------------------------

    def submit_sweep(self, request: Any, *, owner_id: str | None = None) -> Job:
        """Queue a sweep (``app.sweep.SweepRequest``); the typed result is
        ``SweepResultView``."""
        from stonks.app.sweep import plan_sweep

        self.check_lab_quota(owner_id)
        request = self.portfolio_fees(request, owner_id)
        _parse_interval(request.interval)
        self.check_request_limits(request, owner_id=owner_id)
        tickers = list(request.universe)
        if request.universe_id is not None:
            with self._ctx.lake() as lake:
                tickers = lake.members_between(request.universe_id, request.start, request.end)
        classes = sorted(
            {t.class_path for t in plan_sweep(["X"], request.strategies, request.exclude)}
        )
        try:
            check_sweep_limits(
                self._ctx.settings.lab.limits, n_strategies=len(classes), n_tickers=len(tickers)
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        opening = self.check_lockbox(request, owner_id=owner_id)
        job = self._runner.submit(LAB_SWEEP_JOB, request.model_dump(mode="json"), owner_id=owner_id)
        if opening is not None:
            self.lockbox.record(
                opening,
                strategy_classes=classes,
                start=request.start,
                end=request.end,
                job_id=job.id,
            )
        return job

    def run_sweep(self, request: Any, *, job: JobContext | None = None) -> Any:
        """Run a sweep. As a job it parks between two combinations when the
        owner chose ``long_jobs = "checkpoint"``: its cursor keeps the rows
        done, and the next start runs the combinations left."""
        from stonks.app.sweep import SweepRow, execute_sweep

        owner = self._runner.store.get(job.job_id).owner_id if job is not None else None
        rows: list[Any] = list(_cursor(job).get(SWEEP_CURSOR) or [])
        parts: dict[str, Any] = {}
        if job is not None:

            def keep(row: SweepRow) -> None:
                rows.append(to_jsonable(asdict(row)))
                job.cursor = {**_cursor(job), SWEEP_CURSOR: rows}

            def planned(stopped: Callable[[list[SweepRow]], Any]) -> None:
                # a cancel, or a stop by the app, keeps the finished rows
                job.partial = lambda: stopped([SweepRow(**row) for row in rows])

            parts = {
                "done": [SweepRow(**row) for row in rows],
                "on_row": keep,
                "checkpoint": lambda: _between_units(job),
                "whole_rows": job.whole_units,
                "on_plan": planned,
            }
            with self._ctx.state() as state:
                parts["started_by"] = job_started_by(state, job.job_id)
        with self._ctx.lake() as lake:
            interrupt = job.interrupting(lake.interrupt) if job is not None else nullcontext()
            try:
                with interrupt:
                    return execute_sweep(
                        self._ctx.settings, request, lake=lake, owner_id=owner, **parts
                    )
            except ValueError as exc:  # empty basket, nothing to sweep
                raise ValidationError(str(exc)) from None

    def _handle_sweep(self, params: dict[str, Any], ctx: JobContext) -> Any:
        from stonks.app.sweep import SweepRequest

        return self.run_sweep(SweepRequest.model_validate(params), job=ctx)


class _CancellableObjective:
    """Objective wrapper that honours job cancellation before every trial
    (including the re-tuning trials of walk-forward / MCPT).

    On the parallel tuning path the pool ships ``worker_objective`` (the
    picklable inner objective) to the workers and runs ``checkpoint`` in
    this process after each trial, so API lab runs tune in parallel and
    stay cancellable."""

    name: str
    direction: Literal["maximize", "minimize"]

    def __init__(self, inner: Objective, ctx: JobContext) -> None:
        self._inner = inner
        self._ctx = ctx
        self.name = inner.name
        self.direction = inner.direction
        # a Pareto search reads the parts of a multi-metric objective
        for attr in ("metric_names", "directions", "weights"):
            if hasattr(inner, attr):
                setattr(self, attr, getattr(inner, attr))
        if callable(getattr(inner, "evaluate", None)):
            self.evaluate = self._evaluate

    @property
    def worker_objective(self) -> Objective:
        return self._inner

    def __reduce__(self) -> tuple[Any, tuple[Objective]]:
        # The job context holds locks and cannot cross a process boundary.
        # Any pool payload that carries this wrapper (a re-tuning survival
        # test's setup: CPCV, MCPT, walk-forward MCPT) gets the inner
        # objective; cancellation stays with this process.
        return copy.copy, (self._inner,)

    def checkpoint(self) -> None:
        _between_units(self._ctx)

    def score(self, strategy: Any, dataset: Any) -> float:
        _between_units(self._ctx)
        return self._inner.score(strategy, dataset)

    def _evaluate(self, strategy: Any, dataset: Any) -> Any:
        _between_units(self._ctx)
        return self._inner.evaluate(strategy, dataset)  # type: ignore[attr-defined]


class _CancellableTest:
    """Survival-test wrapper that honours job cancellation before the test
    starts; forwards everything else (``id``, ``bind_tuning``)."""

    def __init__(self, inner: SurvivalTest, ctx: JobContext) -> None:
        self._inner = inner
        self._ctx = ctx
        self.id = inner.id

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def run(self, strategy: Any, context: Any) -> Any:
        _between_units(self._ctx)
        return self._inner.run(strategy, context)


def _test_options(
    name: str, request: LabRunOptions, walk_forward_default: WalkForwardConfig
) -> dict[str, Any] | None:
    """Registry options for test ``name``: request options win; walk-forward
    otherwise uses ``[lab.walk_forward]``; other tests use their defaults."""
    options = request.survival_options(name)
    if name == "walk_forward":
        return {"config": walk_forward_default, **(options or {})}
    return options


def _cost_rules(settings: Any, request: Any) -> CostRules:
    """A named preset or the request's own settings, else flat slippage / fee
    when given (the broker charges those), else the configured
    ``[backtest.costs]``."""
    option = request.cost_model
    if isinstance(option, CostModelSettings):
        return CostRules("custom", _exchange_costs(option, request))
    if option is not None:
        return CostRules("preset", _exchange_costs(_cost_settings(option), request), preset=option)
    if request.slippage_bps or request.fee_per_trade:
        return CostRules("flat", None)
    return CostRules("configured", _exchange_costs(settings.backtest.costs, request))


def _backtest_costs_zero(settings: Any, request: Any) -> bool:
    rules = _cost_rules(settings, request)
    return rules.settings is not None and costs_are_zero(rules.settings)


def _cost_settings(option: CostModelName | CostModelSettings) -> CostModelSettings:
    if isinstance(option, CostModelSettings):
        return option
    return _COST_MODELS[option][1]()


def _parse_interval(code: str) -> Interval:
    try:
        return Interval.parse(code)
    except (ValueError, TypeError) as exc:
        raise ValidationError(f"invalid interval {code!r}: {exc}") from None


def _as_datetime(value: date | datetime) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime(value.year, value.month, value.day)
