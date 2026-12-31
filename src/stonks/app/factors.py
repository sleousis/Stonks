"""FactorService: the factor library, formula checks, values at a date and
factor tear sheet jobs (roadmap 22.2, 22.3, 22.8).

Research only: reads the lake and writes nothing but the job row and the
panel cache (``[factors]``).
"""

from __future__ import annotations

import functools
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from typing import Any, Literal, Self

import pandas as pd
from pydantic import BaseModel, Field, field_validator, model_validator

from stonks.app.context import AppContext
from stonks.app.errors import NeedsJobError, NotFoundError, ValidationError
from stonks.app.evidence_views import (
    EvidenceView,
    YearCoverageView,
)
from stonks.app.factor_bench_views import FactorBenchView
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.rank_test_views import RankTestView
from stonks.app.ranking import RankedSystem, RankingService, build_factor
from stonks.app.ranking_models import leaf_resolver
from stonks.app.universe_access import UniverseAccess
from stonks.backtest.tax_facts import with_tax_facts
from stonks.core.interval import Interval
from stonks.core.progress import step
from stonks.core.timebox import TimeLimitExceeded, time_limit
from stonks.factors.base import Factor
from stonks.factors.bench import BenchResult, factor_bench, record_bench
from stonks.factors.dataset import Normalization, factor_dataset
from stonks.factors.engine import PanelRequest
from stonks.factors.expression import ExpressionError
from stonks.factors.panels import FactorEngine
from stonks.factors.ranking_ref import (
    FROZEN_PREFIX,
    RANKING_PREFIX,
    FactorList,
    FactorText,
    FrozenRanking,
)
from stonks.factors.registry import (
    factor_catalog,
    factor_sets,
    get_factor,
    resolve_factor,
    resolve_factors,
)
from stonks.factors.settings import make_market_cache, make_panel_cache
from stonks.factors.sources import statement_tables, value_sources
from stonks.factors.tearsheet import FactorTearSheet, TearSheetOptions, factor_tearsheet
from stonks.fx.units import instrument_currencies
from stonks.lab.governance import check_request_limits
from stonks.lab.rank_gap import RankGapComparison
from stonks.lab.rank_test import RankTestOptions, RankTestResult, rank_test
from stonks.lab.rank_test_verify import MANIFEST_KEY as RANK_TEST_MANIFEST
from stonks.lab.rank_test_verify import RankTestCheck, compare_figures, rank_test_figures
from stonks.lab.research_trials import (
    RANK_TEST_CLASS,
    count_rank_tests,
    count_system_tests,
    record_factor_tearsheet,
    record_rank_test,
)
from stonks.lab.trials import TrialLedger
from stonks.logging import get_logger
from stonks.universes.store import UniverseStore

FACTOR_TEARSHEET_JOB = "factor_tearsheet"
#: Values on a date for many names, or for a slow formula (REQ-UNIV-FAC-15).
FACTOR_VALUES_JOB = "factor_values"
#: A rank test (REQ-LEAD-RANK-7), queued because it may read 5,000 names.
RANK_TEST_JOB = "factor_rank_test"
#: The factor bench (REQ-UNIV-FAC-21).
FACTOR_BENCH_JOB = "factor_bench"

_log = get_logger("stonks.app.factors")

MAX_HORIZON_BARS = 504
MAX_UNIVERSE = 5000
#: The most factors of one bench. The whole library is about 200.
MAX_BENCH_FACTORS = 400

_VALUES_AS_JOB = "Run it as a background job (POST /api/factors/values/jobs)."

# ---- views ---------------------------------------------------------------------------


class ProvenanceView(BaseModel):
    """The paper a published factor comes from (roadmap 23.13)."""

    paper: str
    published: int
    sample_start: int
    sample_end: int
    reported: str
    t_stat: float | None = None


class FactorView(BaseModel):
    id: str
    kind: str
    family: str
    #: The library module it comes from (``alpha158``, ``classic``,
    #: ``fundamentals``); ``None`` for a formula typed by a person.
    set: str | None = None
    description: str
    #: ``1``: higher should earn more; ``-1``: lower should.
    direction: int
    hypothesis: str
    #: Canonical formula of an expression factor.
    expression: str | None = None
    lookback_bars: int
    asset_classes: list[str]
    #: The source paper of a published factor, else ``None``.
    provenance: ProvenanceView | None = None
    #: The statement tables it reads (``income_statement``, ``balance_sheet``,
    #: ``cash_flow_statement``), empty for a factor on prices.
    statements: list[str] = Field(default_factory=list)


class FactorSetView(BaseModel):
    name: str
    count: int


class FactorCatalogView(BaseModel):
    factors: list[FactorView]
    sets: list[FactorSetView]
    families: list[str]


class ExpressionCheckRequest(BaseModel):
    expression: str = Field(min_length=1, max_length=2000)


class ExpressionCheckView(BaseModel):
    ok: bool
    #: The formula in canonical form (its id as an ad hoc factor).
    canonical: str | None = None
    lookback_bars: int | None = None
    error: str | None = None


class _UniverseMixin(BaseModel):
    #: Tickers; or name a stored universe with ``universe_id``.
    universe: list[str] | None = Field(default=None, min_length=1, max_length=MAX_UNIVERSE)
    universe_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def _one_universe(self) -> Self:
        if (self.universe is None) == (self.universe_id is None):
            raise ValueError("give exactly one of universe or universe_id")
        return self


class FactorValuesRequest(_UniverseMixin):
    #: A library factor id, a formula or one of your ranking systems
    #: (``rks_...``, or one version of it, ``rks_...@3``).
    factor: FactorText
    as_of: date


class FactorValue(BaseModel):
    ticker: str
    value: float
    #: 1 is best in the factor's direction.
    rank: int


class FactorValuesView(BaseModel):
    factor_id: str
    as_of: str
    direction: int
    #: Best first in the factor's direction.
    values: list[FactorValue]
    #: Universe names with no value on the date.
    missing: list[str]


class FactorSourcesRequest(BaseModel):
    #: A library factor id, a formula or one of your ranking systems
    #: (``rks_...``, or one version of it, ``rks_...@3``).
    factor: FactorText
    ticker: str = Field(min_length=1, max_length=64)
    as_of: date
    #: The newest periods of each frequency to list.
    periods: int = Field(default=2, ge=1, le=12)


class ValueSourceView(BaseModel):
    """One statement value a decision reads and where it came from."""

    statement: str
    period_end: date
    #: ``A`` annual or ``Q`` quarterly.
    frequency: str
    line_item: str
    #: ``sec``: the figure as filed with the SEC. ``vendor``: the data
    #: vendor's value, used where the SEC data has none.
    source: Literal["sec", "vendor"]
    #: The SEC filing's accession number, ``None`` for a vendor value.
    accession_number: str | None = None
    filing_date: date | None = None
    #: ``as_filed``, ``seen_live``, ``loaded_later`` or ``date_assumed``.
    grade: str | None = None


class FactorSourcesView(BaseModel):
    """Where the statement values behind one factor value came from
    (REQ-LEAD-HIST-12)."""

    factor_id: str
    ticker: str
    as_of: str
    #: The statement tables the factor reads, empty for a factor on prices.
    statements: list[str]
    sources: list[ValueSourceView]


def _checked_horizons(value: list[int]) -> list[int]:
    if any(h < 1 or h > MAX_HORIZON_BARS for h in value):
        raise ValueError(f"horizons must be 1-{MAX_HORIZON_BARS} bars")
    return sorted(set(value))


class FactorTearSheetRequest(_UniverseMixin):
    factor: FactorText
    start: date
    end: date
    interval: str = "1d"
    #: Forward-return horizons in bars.
    horizons: list[int] = Field(default=[1, 5, 21], min_length=1, max_length=20)
    #: Sample every this many bars of the window.
    every_bars: int = Field(default=5, ge=1, le=MAX_HORIZON_BARS)
    n_quantiles: int = Field(default=5, ge=2, le=20)
    #: Fewest names with a value and a return for a date's IC.
    min_names: int = Field(default=5, ge=2, le=1000)

    @field_validator("horizons")
    @classmethod
    def _horizons(cls, value: list[int]) -> list[int]:
        return _checked_horizons(value)

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.start >= self.end:
            raise ValueError("start must be before end")
        return self


class FactorDatasetRequest(_UniverseMixin):
    #: Comma-separated set names, library ids, formulas and ranking systems.
    factors: FactorList
    start: date
    end: date
    interval: str = "1d"
    #: Bars of the next-open label; ``None`` leaves it out.
    label_horizon: int | None = Field(default=1, ge=1, le=MAX_HORIZON_BARS)
    #: Rescale each factor across the names of each date: ``rank`` (percentile)
    #: or ``zscore``, fitted on that date alone (REQ-UNIV-FAC-13).
    normalize: Normalization = "none"

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.start >= self.end:
            raise ValueError("start must be before end")
        return self


#: The sets the factor bench scores when none are named.
DEFAULT_BENCH_FACTORS = "classic,fundamentals,published,setups"


class FactorBenchRequest(_UniverseMixin):
    """Score many factors at once (roadmap 23.13). ``factors`` takes set
    names, ids and formulas, or ``all`` for the whole library."""

    factors: FactorList = DEFAULT_BENCH_FACTORS
    start: date
    end: date
    interval: str = "1d"
    #: The horizon tested and labelled, in bars.
    horizon: int = Field(default=21, ge=1, le=MAX_HORIZON_BARS)
    #: More horizons to show beside it. They are not tested.
    horizons: list[int] = Field(default=[1, 5, 21, 63], max_length=10)
    every_bars: int = Field(default=5, ge=1, le=MAX_HORIZON_BARS)
    #: The false discovery rate for Benjamini-Hochberg.
    q: float = Field(default=0.1, gt=0.0, lt=1.0)
    min_names: int = Field(default=5, ge=2, le=1000)
    #: Count every factor as a trial in the ledger (P2). Off only for a dry look.
    record: bool = True

    @field_validator("horizons")
    @classmethod
    def _horizons(cls, value: list[int]) -> list[int]:
        return _checked_horizons(value)

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.start >= self.end:
            raise ValueError("start must be before end")
        return self


class RankGapRequest(_UniverseMixin):
    """Trade one factor with and without a separate sell rank
    (REQ-LEAD-RANK-12)."""

    #: A library factor id, a formula or one of your ranking systems
    #: (``rks_...``, or one version of it, ``rks_...@3``).
    factor: FactorText
    start: date
    end: date
    #: Buy names in this top fraction of the ranked universe.
    top_pct: float = Field(default=0.2, gt=0.0, le=0.5)
    #: Sell a held name once it falls out of this top fraction.
    sell_pct: float = Field(default=0.4, gt=0.0, le=0.8)
    #: Cost per unit of turnover, in basis points.
    cost_bps: float = Field(default=10.0, ge=0.0, le=500.0)
    #: Count both runs in the trial ledger.
    record: bool = True

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.start >= self.end:
            raise ValueError("start must be before end")
        if self.sell_pct <= self.top_pct:
            raise ValueError("sell_pct must be above top_pct: the sell rank is lower")
        return self


class RankTestRequest(_UniverseMixin):
    """A rank test (REQ-LEAD-RANK-7): the factor's names in buckets on each
    decision bar, each bucket a book with the backtest's costs."""

    #: A library factor id, a formula, or the id of one of your saved
    #: ranking systems (``rks_...``).
    factor: FactorText
    start: date
    end: date
    interval: str = "1d"
    n_buckets: Literal[5, 10, 20] = 10
    #: Decide every this many bars (21 is about a month of trading days).
    every_bars: int = Field(default=21, ge=1, le=MAX_HORIZON_BARS)
    min_names: int = Field(default=5, ge=2, le=1000)
    #: A ticker, ``EW`` (equal-weight buy and hold), ``auto`` or ``none``.
    benchmark: str = Field(default="auto", min_length=1, max_length=64)
    #: Starting money of each book: flat fees and impact depend on it.
    cash: float = Field(default=1_000_000.0, ge=1_000.0, le=1e10)
    #: What ``cash`` is counted in, such as ``USD``. A test never converts, so
    #: names that trade in anything else are refused. Left out: whatever the
    #: names trade in.
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    #: Count the test as a trial in the ledger (P2). Off only for a dry look.
    record: bool = True

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.start >= self.end:
            raise ValueError("start must be before end")
        return self


class HorizonSummaryView(BaseModel):
    horizon: int
    n_dates: int
    mean_ic: float | None
    ic_std: float | None
    icir: float | None
    hit_rate: float | None
    t_stat_hac: float | None
    hac_lags: int
    #: Mean forward return per bucket, lowest values first.
    quantile_means: list[float | None]
    spread_mean: float | None
    spread_t_hac: float | None


class GroupICView(BaseModel):
    group: str
    n_dates: int
    mean_names: float | None
    mean_ic: float | None
    t_stat_hac: float | None


class QuantileCurvesView(BaseModel):
    dates: list[str] = Field(default_factory=list)
    series: list[list[float | None]] = Field(default_factory=list)
    spread: list[float | None] = Field(default_factory=list)


class AlphaBetaView(BaseModel):
    n_periods: int = 0
    alpha_annual: float | None = None
    alpha_t: float | None = None
    beta: float | None = None
    r_squared: float | None = None
    benchmark: str = "equal_weight"


class SpreadAfterCostsView(BaseModel):
    """The long-short book per holding period before and after the cost
    model's estimate for its turnover (REQ-UNIV-FAC-9)."""

    period_bars: int
    asset_class: str
    one_way_bps: float | None = None
    long_turnover: float | None = None
    short_turnover: float | None = None
    n_periods: int = 0
    gross_mean: float | None = None
    costs_mean: float | None = None
    net_mean: float | None = None
    net_t: float | None = None
    periods_per_year: float | None = None
    net_annual: float | None = None


class MonthlyICView(BaseModel):
    year: int
    months: list[float | None]


class PeriodICView(BaseModel):
    period: str
    start: str
    end: str
    n_dates: int
    mean_ic: float | None = None
    t_stat_hac: float | None = None
    spread_mean: float | None = None


class FactorTearSheetView(BaseModel):
    """:class:`stonks.factors.tearsheet.FactorTearSheet`; NaN is null."""

    factor: FactorView
    window: tuple[str, str]
    interval: str
    universe_id: str | None = None
    n_tickers: int
    n_dates: int
    every_bars: int
    n_quantiles: int
    #: ``ok`` or ``n/a`` (see ``note``).
    status: str
    note: str = ""
    coverage: float | None = None
    horizons: list[HorizonSummaryView] = Field(default_factory=list)
    ic_horizon: int | None = None
    ic_series: list[tuple[str, float | None]] = Field(default_factory=list)
    #: Keys ``sector``, ``asset_class`` and ``size``.
    ic_by_group: dict[str, list[GroupICView]] = Field(default_factory=dict)
    #: ``market_cap``, ``dollar_volume`` or ``none``.
    size_basis: str = "none"
    quantile_curves: QuantileCurvesView = Field(default_factory=QuantileCurvesView)
    alpha_beta: AlphaBetaView = Field(default_factory=AlphaBetaView)
    monthly_ic: list[MonthlyICView] = Field(default_factory=list)
    score_turnover: float | None = None
    top_quantile_turnover: float | None = None
    #: Sampled dates on which too few distinct values filled every bucket.
    #: Names with the same value then share the buckets between them.
    tied_dates: int = 0
    #: The IC per period against the factor's paper (in sample, after the
    #: sample, after publication); empty for a factor without one.
    periods: list[PeriodICView] = Field(default_factory=list)
    #: The long-short book after the configured ``[backtest.costs]`` for its
    #: turnover; ``null`` when it could not be measured.
    spread_after_costs: SpreadAfterCostsView | None = None
    #: The evidence grades of the statements, estimates and sector labels
    #: read, per year (REQ-LEAD-HIST-2 and -4).
    evidence: EvidenceView = Field(default_factory=EvidenceView)
    #: Per year, members with a factor value, active and delisted apart
    #: (REQ-LEAD-HIST-3).
    coverage_by_year: list[YearCoverageView] = Field(default_factory=list)


# ---- helpers -------------------------------------------------------------------------


def _interval(code: str) -> Interval:
    try:
        return Interval.parse(code)
    except (ValueError, TypeError) as exc:
        raise ValidationError(f"invalid interval {code!r}: {exc}") from None


def _bench_list(text: str) -> str:
    """The factors of a bench, with ``all`` written out as every set."""
    spec = text.strip()
    return ",".join(factor_sets()) if spec == "all" else spec


def _set_of() -> dict[str, str]:
    return {fid: name for name, ids in factor_sets().items() for fid in ids}


def factor_view(factor: Factor, set_name: str | None = None) -> FactorView:
    return FactorView.model_validate(
        factor.to_dict() | {"set": set_name, "statements": statement_tables(factor)}
    )


def _rank_test_fingerprint(
    lake: Any, request: RankTestRequest, universe: Any, benchmark: str | None
) -> dict[str, Any] | None:
    """The data a rank test read, for a later rerun (REQ-LEAD-RANK-10).
    Best effort: a fingerprint that cannot be read never blocks the test."""
    from stonks.lab.manifest import panel_fingerprint

    references = [benchmark] if benchmark and benchmark.upper() != "EW" else []
    try:
        return panel_fingerprint(
            lake, list(universe), references, request.interval, request.start, request.end
        )
    except Exception as exc:
        _log.warning("factor.rank_test_fingerprint_failed", error=str(exc))
        return None


def _rank_test_manifest(
    request: RankTestRequest,
    universe: Any,
    fingerprint: dict[str, Any] | None,
    result: RankTestResult,
    system: RankedSystem | None = None,
) -> dict[str, Any]:
    """What a rerun of a rank test needs (REQ-LEAD-RANK-10): the request,
    the names it read, the data fingerprint, the code and the figures."""
    from stonks.lab.manifest import code_identity

    return {
        RANK_TEST_MANIFEST: {
            "request": request.model_dump(mode="json", exclude={"record"}),
            "tickers": sorted(universe),
            "fingerprint": fingerprint,
            "code": code_identity(),
            "figures": rank_test_figures(result.to_dict()),
        }
        # the tree as it was tested: a later edit does not change the rerun
        | ({} if system is None else {"system": system.to_dict()})
    }


@contextmanager
def _interruptible(job: JobContext | None, lake: Any) -> Iterator[None]:
    """A cancel of ``job`` stops the query that is running on ``lake``."""
    if job is None:
        yield
        return
    with job.interrupting(lake.interrupt):
        yield


@functools.lru_cache(maxsize=512)
def _checked(expression: str) -> ExpressionCheckView:
    try:
        factor = resolve_factor(expression)
    except (ExpressionError, ValueError) as exc:
        return ExpressionCheckView(ok=False, error=str(exc))
    canonical = getattr(factor, "expression", None) or factor.id
    return ExpressionCheckView(ok=True, canonical=canonical, lookback_bars=factor.lookback_bars)


def _check_currency(request: RankTestRequest, lake: Any, names: Sequence[str]) -> str | None:
    """The one currency ``names`` trade in, in its major unit as the books
    count it (pounds for London), refused when the request counts its money
    in another. ``None`` when they differ or one is not known."""
    known = instrument_currencies(lake, names)
    one = set(known.values()) if len(known) == len(set(names)) else set()
    found = one.pop() if len(one) == 1 else None
    if request.currency is not None and found != request.currency:
        raise ValidationError(
            f"these names do not all trade in {request.currency}"
            + (f", they trade in {found}" if found else "")
            + ": a rank test does not convert money"
        )
    return found


class FactorService:
    def __init__(self, context: AppContext, runner: JobRunner | None = None) -> None:
        self._ctx = context
        settings = context.settings
        self.cache = make_panel_cache(settings.factors, settings.lake.path)
        if runner is not None:
            runner.register(
                FACTOR_TEARSHEET_JOB,
                self._handle_tearsheet,
                cancellable=True,
                restart="wait",
                fair_share=True,
            )
            # a read-only research job, stoppable by its owner
            runner.register(
                FACTOR_VALUES_JOB,
                self._handle_values,
                cancellable=True,
                operation=False,
                restart="rerun",
            )
            runner.register(
                RANK_TEST_JOB,
                self._handle_rank_test,
                cancellable=True,
                operation=False,  # research: it waits while memory is short (LEAD8)
                restart="rerun",
                fair_share=True,
            )
            runner.register(
                FACTOR_BENCH_JOB,
                self._handle_bench,
                cancellable=True,
                operation=False,  # research: it waits while memory is short (LEAD8)
                restart="rerun",
                fair_share=True,
            )
        self._runner = runner

    # ---- catalog -------------------------------------------------------------------

    def catalog(
        self, *, family: str | None = None, set: str | None = None, kind: str | None = None
    ) -> FactorCatalogView:
        """The library, optionally narrowed to one family, set or kind."""
        sets = factor_sets()
        if set is not None and set not in sets:
            raise NotFoundError(f"unknown factor set {set!r}; choose from {sorted(sets)}")
        owner = _set_of()
        chosen = [
            f
            for f in factor_catalog().values()
            if (family is None or f.family == family)
            and (kind is None or f.kind == kind)
            and (set is None or owner.get(f.id) == set)
        ]
        return FactorCatalogView(
            factors=[factor_view(f, owner.get(f.id)) for f in chosen],
            sets=[FactorSetView(name=name, count=len(ids)) for name, ids in sets.items()],
            families=sorted({f.family for f in factor_catalog().values()}),
        )

    def get(self, factor_id: str) -> FactorView:
        try:
            factor = get_factor(factor_id)
        except ValueError:
            raise NotFoundError(f"unknown factor {factor_id!r}") from None
        return factor_view(factor, _set_of().get(factor.id))

    def check_expression(self, request: ExpressionCheckRequest) -> ExpressionCheckView:
        """Whether a formula parses and is point in time, and its warm-up.
        The answer depends on the text alone, so a repeated formula is not
        parsed again (REQ-UNIV-FAC-18)."""
        return _checked(request.expression).model_copy()

    # ---- one factor of a request -----------------------------------------------------

    def _factor(self, text: str, owner_id: str | None) -> Factor:
        """The factor ``text`` names: a library id, a formula or a ranking
        system of ``owner_id`` (REQ-LEAD-RANK-2)."""
        text = RankingService(self._ctx).freeze(owner_id, text)
        try:
            if (frozen := FrozenRanking.read(text)) is not None:
                return frozen.factor(leaf_resolver(self._ctx, owner_id))
            return resolve_factor(text)
        except (ExpressionError, ValueError) as exc:
            raise ValidationError(f"not a library factor or a valid formula: {exc}") from None

    def _factors(self, text: str, owner_id: str | None) -> list[Factor]:
        text = RankingService(self._ctx).freeze_list(owner_id, text)
        leaf = leaf_resolver(self._ctx, owner_id)

        def one(part: str) -> Factor:
            frozen = FrozenRanking.read(part)
            return resolve_factor(part) if frozen is None else frozen.factor(leaf)

        try:
            return resolve_factors(text, one)
        except (ExpressionError, ValueError) as exc:
            raise ValidationError(str(exc)) from None

    def _pinned[R: (FactorValuesRequest, FactorTearSheetRequest)](
        self, request: R, owner_id: str | None
    ) -> R:
        """``request`` as a job runs it: checked, with the ranking system it
        names written out whole, so an edit while it waits changes nothing."""
        self._factor(request.factor, owner_id)
        text = RankingService(self._ctx).freeze(owner_id, request.factor)
        return request.model_copy(update={"factor": text})

    # ---- values --------------------------------------------------------------------

    def values(
        self,
        request: FactorValuesRequest,
        *,
        owner_id: str | None = None,
        bounded: bool = False,
        job: JobContext | None = None,
    ) -> FactorValuesView:
        """Each universe name's value known at the close of ``as_of``, for at
        most :data:`MAX_UNIVERSE` names. ``owner_id``: who asks, who must be
        able to read the universe. ``bounded`` (a request) raises
        :class:`NeedsJobError` over ``[factors] values_job_tickers`` names or
        after ``request_seconds``. A cancel of ``job`` stops the query that
        is running."""
        factor = self._factor(request.factor, owner_id)
        limits = self._ctx.settings.factors
        if job is None:  # a job was checked when it was queued
            self._check_universe(owner_id, request)
        with self._ctx.lake() as lake:
            stop = job.interrupting(lake.interrupt) if job is not None else nullcontext()
            limit = time_limit(limits.request_seconds, lake.interrupt) if bounded else nullcontext()
            try:
                with stop, limit:
                    with step("names", "Finding the names", weight=1):
                        tickers = self._tickers_at(lake, request, request.as_of)
                    if len(tickers) > MAX_UNIVERSE:
                        raise ValidationError(
                            f"{len(tickers):,} names on this date, more than the cap of "
                            f"{MAX_UNIVERSE:,}. Pick a smaller universe"
                        )
                    if bounded and len(tickers) > limits.values_job_tickers:
                        raise NeedsJobError(
                            f"{len(tickers):,} names are too many for one request. "
                            + _VALUES_AS_JOB
                        )
                    if job is not None:
                        job.check_cancelled()
                    with step("values", "Computing the values", weight=9, detail=factor.id):
                        got = factor.values_at(
                            lake, tickers, datetime.combine(request.as_of, time())
                        )
            except TimeLimitExceeded:
                raise NeedsJobError(
                    "These values take longer than a request may. " + _VALUES_AS_JOB
                ) from None
        if job is not None:
            job.check_cancelled()
        ordered = sorted(got, key=lambda t: (-factor.direction * got[t], t))
        return FactorValuesView(
            factor_id=factor.id,
            as_of=request.as_of.isoformat(),
            direction=factor.direction,
            values=[FactorValue(ticker=t, value=got[t], rank=i + 1) for i, t in enumerate(ordered)],
            missing=[t for t in tickers if t not in got],
        )

    def value_sources(
        self, request: FactorSourcesRequest, *, owner_id: str | None = None
    ) -> FactorSourcesView:
        """Where the statement values behind ``request.ticker``'s factor
        value on ``as_of`` came from: per value its source, SEC filing and
        evidence grade (REQ-LEAD-HIST-12)."""
        factor = self._factor(request.factor, owner_id)
        ticker = request.ticker.strip()
        with self._ctx.lake() as lake:
            found = value_sources(lake, factor, ticker, request.as_of, periods=request.periods)
        rows = [
            ValueSourceView.model_validate(
                {k: (None if not isinstance(v, str) and pd.isna(v) else v) for k, v in r.items()}
            )
            for r in found.to_dict("records")
        ]
        return FactorSourcesView(
            factor_id=factor.id,
            ticker=ticker,
            as_of=request.as_of.isoformat(),
            statements=statement_tables(factor),
            sources=rows,
        )

    def submit_values(self, request: FactorValuesRequest, *, owner_id: str | None = None) -> Job:
        """Queue :meth:`values` as a background job."""
        if self._runner is None:  # pragma: no cover - wiring error
            raise RuntimeError("FactorService has no job runner")
        request = self._pinned(request, owner_id)
        self._check_universe(owner_id, request)
        return self._runner.submit(
            FACTOR_VALUES_JOB, request.model_dump(mode="json"), owner_id=owner_id
        )

    def _handle_values(self, params: dict[str, Any], ctx: JobContext) -> FactorValuesView:
        return self.values(FactorValuesRequest.model_validate(params), job=ctx)

    # ---- tear sheets ---------------------------------------------------------------

    def submit_tearsheet(
        self, request: FactorTearSheetRequest, *, owner_id: str | None = None
    ) -> Job:
        if self._runner is None:  # pragma: no cover - wiring error
            raise RuntimeError("FactorService has no job runner")
        _interval(request.interval)
        request = self._pinned(request, owner_id)
        self._check_universe(owner_id, request)
        return self._runner.submit(
            FACTOR_TEARSHEET_JOB, request.model_dump(mode="json"), owner_id=owner_id
        )

    def compute_tearsheet(
        self,
        request: FactorTearSheetRequest,
        *,
        owner_id: str | None = None,
        job: JobContext | None = None,
    ) -> FactorTearSheet:
        """The tear sheet. A cancel or the time limit of ``job`` stops the
        query that is running, and never leaves a half-read sheet."""
        factor = self._factor(request.factor, owner_id)
        interval = _interval(request.interval)
        options = TearSheetOptions(
            horizons=tuple(request.horizons),
            every_bars=request.every_bars,
            n_quantiles=request.n_quantiles,
            min_names=request.min_names,
        )
        with self._ctx.lake() as lake:
            with step("panel", "Finding the names", weight=1):
                panel_request = self._panel_request(lake, request, interval)
            stop = job.interrupting(lake.interrupt) if job is not None else nullcontext()
            with (
                stop,
                step("tearsheet", "Building the tearsheet", weight=9, detail=factor.id),
            ):
                sheet = factor_tearsheet(
                    factor,
                    lake,
                    panel_request,
                    options,
                    engine=FactorEngine(lake, self.cache),
                    costs=self._ctx.settings.backtest.costs,
                )
        if job is not None:
            job.check_cancelled()  # an interrupted read may look like missing data
        return sheet

    def run_tearsheet(
        self, request: FactorTearSheetRequest, *, job: JobContext | None = None
    ) -> FactorTearSheetView:
        """Build the tear sheet and count it as a trial (REQ-UNIV-FAC-12),
        under the job's owner when it runs as a job."""
        sheet = self.compute_tearsheet(request, job=job)
        payload = sheet.to_dict()
        self._record_tearsheet(payload, job.job_id if job is not None else None)
        payload["factor"] = factor_view(
            self._factor(request.factor, None), _set_of().get(sheet.factor["id"])
        )
        return FactorTearSheetView.model_validate(payload)

    def _record_tearsheet(self, payload: dict[str, Any], job_id: str | None) -> None:
        """A failed ledger write is logged; the tear sheet still returns."""
        try:
            with self._ctx.state() as state:
                state.migrate()  # idempotent: a fresh install may not have the ledger yet
                ledger = TrialLedger(state, self._ctx.settings.registry.artifacts_dir)
                record_factor_tearsheet(ledger, payload, job_id=job_id)
        except Exception as exc:
            _log.warning("factor.tearsheet_trial_failed", error=str(exc), job_id=job_id)

    def _handle_tearsheet(self, params: dict[str, Any], ctx: JobContext) -> FactorTearSheetView:
        return self.run_tearsheet(FactorTearSheetRequest.model_validate(params), job=ctx)

    # ---- rank tests ----------------------------------------------------------------

    def submit_rank_test(self, request: RankTestRequest, *, owner_id: str | None = None) -> Job:
        """Queue a rank test. Everything a person got wrong is refused here:
        the factor, the window, the universe and its size (LEAD8). A saved
        ranking system runs as it is now, whatever is edited while it waits."""
        if self._runner is None:  # pragma: no cover - wiring error
            raise RuntimeError("FactorService has no job runner")
        _interval(request.interval)
        system = self._system(request.factor, owner_id)
        self._target(request.factor, system, owner_id)
        self._check_universe(owner_id, request)
        self.rank_test_size(request)
        params = request.model_dump(mode="json")
        if system is not None:
            params["system"] = system.to_dict()
        return self._runner.submit(RANK_TEST_JOB, params, owner_id=owner_id)

    def _handle_rank_test(self, params: dict[str, Any], ctx: JobContext) -> RankTestView:
        raw = params.get("system")
        result = self.rank_test(
            RankTestRequest.model_validate(params),
            job_id=ctx.job_id,
            job=ctx,
            system=None if raw is None else RankedSystem.from_dict(raw),
        )
        return RankTestView.of(result)

    def rank_test_size(self, request: RankTestRequest) -> int:
        """How many names the test reads, refused when that is too many."""
        cut, _ = self._before_lockbox(request)
        with self._ctx.lake() as lake:
            names = self._panel_request(lake, cut, _interval(cut.interval)).universe
            self._check_size(cut, len(names))
            _check_currency(cut, lake, names)
        return len(names)

    def _check_size(self, request: RankTestRequest | FactorBenchRequest, n_tickers: int) -> None:
        """REQ-LAB-PERF-1: up to 5,000 names on daily bars, the lab's own
        limit on any other interval, and the lab's longest window."""
        try:
            check_request_limits(
                self._ctx.settings.lab.limits,
                intraday=_interval(request.interval).is_intraday,
                start=request.start,
                end=request.end,
                n_tickers=n_tickers,
                ranking=True,
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from None

    def _system(self, text: str, owner_id: str | None) -> RankedSystem | None:
        """``owner_id``'s saved ranking system when ``text`` names one."""
        name = text.strip()
        if not name.startswith((RANKING_PREFIX, FROZEN_PREFIX)):
            return None
        if owner_id is None:
            raise ValidationError("a saved ranking system needs the person it belongs to")
        return RankingService(self._ctx).system(owner_id, name)

    def _target(self, text: str, system: RankedSystem | None, owner_id: str | None) -> Factor:
        if system is None:
            return self._factor(text, owner_id)
        return build_factor(self._ctx, owner_id, system.spec, id=system.id, name=system.name)

    def rank_test(
        self,
        request: RankTestRequest,
        *,
        owner_id: str | None = None,
        job_id: str | None = None,
        job: JobContext | None = None,
        system: RankedSystem | None = None,
    ) -> RankTestResult:
        """The rank test of ``request.factor`` with ``[backtest.costs]``
        (:mod:`stonks.lab.rank_test`), counted as a trial unless
        ``record`` is off. ``owner_id``: whose ranking system the factor may
        name. ``system``: that system as it was when the test was queued."""
        from stonks.backtest.benchmark import benchmark_curve
        from stonks.lab.market_cache import cached_market_panel
        from stonks.lab.vectorized import decision_rows

        system = system or self._system(request.factor, owner_id)
        factor = self._target(request.factor, system, owner_id)
        interval = _interval(request.interval)
        request, lockbox = self._before_lockbox(request)
        options = RankTestOptions(
            n_buckets=request.n_buckets, min_names=request.min_names, cash=request.cash
        )
        with self._ctx.lake() as lake, _interruptible(job, lake):
            with step("panel", "Finding the names", weight=1):
                panel_request = self._panel_request(lake, request, interval)
                self._check_size(request, len(panel_request.universe))
                currency = _check_currency(request, lake, panel_request.universe)
            cost_model = with_tax_facts(
                self._ctx.settings.backtest.costs,
                lake,
                panel_request.universe,
                start=request.start,
                end=request.end,
            ).build()
            with step("bars", "Reading prices", weight=3):
                panel = cached_market_panel(
                    lake,
                    panel_request.universe,
                    request.start,
                    request.end,
                    interval=interval,
                    cost_model=cost_model,
                    cache=make_market_cache(
                        self._ctx.settings.factors, self._ctx.settings.lake.path
                    ),
                )
            rows = decision_rows(panel.closes.index, request.every_bars)
            with step("scores", "Scoring the names", weight=3, detail=factor.id):
                scores = FactorEngine(lake, self.cache).panel(factor, panel_request, dates=rows)
            bench = None
            curve = None
            if len(panel.closes.index):
                curve = benchmark_curve(
                    lake,
                    request.benchmark,
                    [d.date() for d in panel.closes.index],
                    universe=panel_request.universe,
                    interval=interval,
                )
            if curve is not None:
                bench = pd.Series(curve.values, index=panel.closes.index)
            fingerprint = (
                _rank_test_fingerprint(
                    lake, request, panel_request.universe, curve.name if curve else None
                )
                if request.record
                else None
            )
        with step("simulate", "Simulating the buckets", weight=3):
            result = rank_test(
                scores.reindex(index=rows, columns=list(panel_request.universe)),
                panel,
                options=options,
                cost_model=cost_model,
                direction=factor.direction,
                benchmark=bench,
                benchmark_name=curve.name if curve is not None else None,
            )
        if result.capacity is not None:
            result = replace(result, capacity=replace(result.capacity, currency=currency))
        if request.record:
            manifest = _rank_test_manifest(
                request, panel_request.universe, fingerprint, result, system
            )
            self._record_rank_test(
                factor, request, result, len(panel_request.universe), job_id, manifest, system
            )
        note = result.note
        if lockbox is not None:
            cut = f"stopped on {request.end}, the day before the lockbox starts on {lockbox}"
            note = f"{note}; {cut}" if note else cut
        return replace(
            result,
            trials=self._rank_test_count(factor.id, system),
            lockbox_start=lockbox.isoformat() if lockbox is not None else None,
            universe_id=request.universe_id,
            note=note,
        )

    def rank_test_pair(
        self,
        request: RankTestRequest,
        other_universe_id: str,
        *,
        owner_id: str | None = None,
        job_id: str | None = None,
    ) -> tuple[RankTestResult, RankTestResult]:
        """The same rank test, unchanged, on ``request``'s universe and on
        the stored universe ``other_universe_id`` (REQ-LEAD-RANK-9). Each
        one is a trial of its own."""
        if other_universe_id == request.universe_id:
            raise ValidationError("choose a second universe that differs from the first")
        other = request.model_copy(update={"universe": None, "universe_id": other_universe_id})
        RankTestRequest.model_validate(other.model_dump())
        first = self.rank_test(request, owner_id=owner_id, job_id=job_id)
        second = self.rank_test(other, owner_id=owner_id, job_id=job_id)
        return first, second

    def _before_lockbox[R: (RankTestRequest, FactorBenchRequest)](
        self, request: R, *, what: str = "rank tests"
    ) -> tuple[R, date | None]:
        """``request`` ending the day before the lab's lockbox, and the
        lockbox start when the window was cut (REQ-LEAD-RANK-8). A window
        that starts inside the lockbox is refused."""
        from stonks.app.lab_lockbox import LabLockbox

        start = LabLockbox(self._ctx).start()
        if start is None or request.end < start:
            return request, None
        last = start - timedelta(days=1)
        if request.start >= last:
            raise ValidationError(
                f"{what} stop before the lockbox, which starts on {start}: "
                f"start the window before {last}"
            )
        return request.model_copy(update={"end": last}), start

    def _rank_test_count(self, factor_id: str, system: RankedSystem | None = None) -> int | None:
        """Rank tests of the factor in the ledger, or of the ranking system
        and its copies, ``None`` when it cannot be read."""
        try:
            with self._ctx.state() as state:
                if system is not None:
                    return count_system_tests(state, system.origin_id)
                return count_rank_tests(state, factor_id)
        except Exception as exc:
            _log.warning("factor.rank_test_count_failed", error=str(exc))
            return None

    def verify_rank_test(self, run_id: str, *, tolerance: float = 1e-9) -> RankTestCheck:
        """Run a stored rank test again on today's lake with the same
        request (REQ-LEAD-RANK-10): the tickers whose data changed and every
        figure that moved by more than ``tolerance``. The rerun is not a new
        trial."""
        from stonks.lab.manifest import code_identity_changed, fingerprint_changes, refingerprint

        with self._ctx.state() as state:
            state.migrate()
            run = TrialLedger(state, self._ctx.settings.registry.artifacts_dir).run(run_id)
        if run is None:
            raise NotFoundError(f"no lab run {run_id!r} in the trial ledger")
        stored = (run.get("manifest") or {}).get(RANK_TEST_MANIFEST)
        if run.get("strategy_class") != RANK_TEST_CLASS or not stored:
            raise ValidationError(
                f"lab run {run_id!r} is not a rank test stored with what a rerun needs"
            )
        request = RankTestRequest.model_validate({**stored["request"], "record": False})
        raw = stored.get("system")
        current = self.rank_test(
            request, system=None if raw is None else RankedSystem.from_dict(raw)
        )
        if current.lockbox_start is not None:
            raise ValidationError(
                f"lab run {run_id!r} reads past {current.lockbox_start}, where the lockbox now "
                "starts, so it cannot run again on the same window"
            )
        fingerprint = stored.get("fingerprint")
        changed: list[str] = []
        if fingerprint:
            with self._ctx.lake() as lake:
                changed = fingerprint_changes(fingerprint, refingerprint(lake, fingerprint))
        return RankTestCheck(
            run_id=run_id,
            factor=request.factor,
            window=(request.start.isoformat(), request.end.isoformat()),
            tolerance=tolerance,
            code_changed=code_identity_changed(stored.get("code") or {}),
            data_changed=bool(changed),
            changed_tickers=changed,
            drifts=compare_figures(
                stored.get("figures") or {},
                rank_test_figures(current.to_dict()),
                tolerance=tolerance,
            ),
        )

    def _record_rank_test(
        self,
        factor: Factor,
        request: RankTestRequest,
        result: RankTestResult,
        n_tickers: int,
        job_id: str | None,
        manifest: dict[str, Any] | None = None,
        system: RankedSystem | None = None,
    ) -> None:
        """A failed ledger write is logged; the result still returns."""
        try:
            with self._ctx.state() as state:
                state.migrate()  # idempotent: a fresh install may not have the ledger yet
                ledger = TrialLedger(state, self._ctx.settings.registry.artifacts_dir)
                record_rank_test(
                    ledger,
                    factor.to_dict(),
                    result.to_dict(),
                    universe_id=request.universe_id,
                    n_tickers=n_tickers,
                    every_bars=request.every_bars,
                    job_id=job_id,
                    manifest=manifest,
                    system=system.origin_id if system is not None else None,
                )
        except Exception as exc:
            _log.warning("factor.rank_test_trial_failed", error=str(exc), job_id=job_id)

    # ---- the factor bench ----------------------------------------------------------

    def submit_bench(self, request: FactorBenchRequest, *, owner_id: str | None = None) -> Job:
        """Queue a bench. Everything a person got wrong is refused here: the
        factors, the window, the universe and its size. A saved ranking
        system runs as it is now, whatever is edited while it waits."""
        if self._runner is None:  # pragma: no cover - wiring error
            raise RuntimeError("FactorService has no job runner")
        spec = _bench_list(request.factors)
        request = request.model_copy(
            update={"factors": RankingService(self._ctx).freeze_list(owner_id, spec)}
        )
        self._bench_factors(request, owner_id)
        _interval(request.interval)
        self._check_universe(owner_id, request)
        self.bench_size(request)
        return self._runner.submit(
            FACTOR_BENCH_JOB, request.model_dump(mode="json"), owner_id=owner_id
        )

    def bench_size(self, request: FactorBenchRequest) -> int:
        """How many names the bench reads, refused when that is too many."""
        cut, _ = self._before_lockbox(request, what="factor benches")
        with self._ctx.lake() as lake:
            names = self._panel_request(lake, cut, _interval(cut.interval)).universe
        self._check_size(cut, len(names))
        return len(names)

    def _handle_bench(self, params: dict[str, Any], ctx: JobContext) -> FactorBenchView:
        return FactorBenchView.of(self.bench(FactorBenchRequest.model_validate(params), job=ctx))

    def _bench_factors(self, request: FactorBenchRequest, owner_id: str | None) -> list[Factor]:
        factors = self._factors(_bench_list(request.factors), owner_id)
        if len(factors) > MAX_BENCH_FACTORS:
            raise ValidationError(
                f"{len(factors)} factors are more than one bench takes ({MAX_BENCH_FACTORS})"
            )
        return factors

    def bench(
        self,
        request: FactorBenchRequest,
        *,
        owner_id: str | None = None,
        job: JobContext | None = None,
    ) -> BenchResult:
        """Score every named factor, label it with FDR and, unless
        ``record`` is off, count each one in the trial ledger. The window
        stops the day before the lab's lockbox. A cancel of ``job`` stops
        the query that is running, and counts nothing."""
        factors = self._bench_factors(request, owner_id)
        interval = _interval(request.interval)
        request, lockbox = self._before_lockbox(request, what="factor benches")
        with self._ctx.lake() as lake, _interruptible(job, lake):
            with step("names", "Finding the names", weight=1):
                panel_request = self._panel_request(lake, request, interval)
                self._check_size(request, len(panel_request.universe))
            result = factor_bench(
                factors,
                lake,
                panel_request,
                horizon=request.horizon,
                horizons=request.horizons,
                every_bars=request.every_bars,
                q=request.q,
                min_names=request.min_names,
                engine=FactorEngine(lake, self.cache),
                costs=self._ctx.settings.backtest.costs,
            )
        if job is not None:
            job.check_cancelled()  # an interrupted read may look like missing data
        if request.record and result.status == "ok":
            result = self._record_bench(result, job.job_id if job is not None else None)
        return replace(result, lockbox_start=lockbox.isoformat() if lockbox is not None else None)

    def _record_bench(self, result: BenchResult, job_id: str | None) -> BenchResult:
        """A failed ledger write is logged; the result still returns, with no
        ``run_id``, so the reader sees that the tries were not counted."""
        try:
            with self._ctx.state() as state:
                state.migrate()  # idempotent: a fresh install may not have the ledger yet
                ledger = TrialLedger(state, self._ctx.settings.registry.artifacts_dir)
                return record_bench(ledger, result, job_id=job_id)
        except Exception as exc:
            _log.warning("factor.bench_trials_failed", error=str(exc), job_id=job_id)
            return result

    # ---- separate sell rank --------------------------------------------------------

    def rank_gap(
        self, request: RankGapRequest, *, owner_id: str | None = None
    ) -> tuple[RankGapComparison, str | None]:
        """The factor traded monthly with the sell rank and without it, with
        turnover, cost and return for each, and the ledger run that counts
        both (``None`` with ``record`` off)."""
        from stonks.lab.rank_gap import compare_rank_gap, record_rank_gap
        from stonks.lab.vectorized import load_closes
        from stonks.strategies.examples.factor_strategy import FactorStrategy

        factor = self._factor(request.factor, owner_id)
        with self._ctx.lake() as lake:
            panel_request = self._panel_request(lake, request, Interval.DAY_1)
            values = FactorEngine(lake, self.cache).panel(factor, panel_request)
            closes = load_closes(lake, list(panel_request.universe), request.end)
        if closes.empty or values.empty:
            raise ValidationError("no prices or factor values in the window")
        closes = closes.loc[pd.Timestamp(request.start) : pd.Timestamp(request.end)]
        result = compare_rank_gap(
            closes,
            values * float(factor.direction),
            buy_pct=request.top_pct,
            sell_pct=request.sell_pct,
            cost_bps=request.cost_bps,
        )
        if not request.record:
            return result, None
        with self._ctx.state() as state:
            state.migrate()  # idempotent: a fresh install may not have the ledger yet
            ledger = TrialLedger(state, self._ctx.settings.registry.artifacts_dir)
            run_id = record_rank_gap(
                ledger,
                result,
                strategy_class=f"{FactorStrategy.__module__}:{FactorStrategy.__name__}",
                params={"factor": factor.id},
                universe_id=request.universe_id,
            )
        return result, run_id

    # ---- datasets ------------------------------------------------------------------

    def dataset(
        self, request: FactorDatasetRequest, *, owner_id: str | None = None
    ) -> pd.DataFrame:
        """Factor values and the next-open label per ``(timestamp, ticker)``
        (:func:`stonks.factors.dataset.factor_dataset`)."""
        factors = self._factors(request.factors, owner_id)
        interval = _interval(request.interval)
        with self._ctx.lake() as lake:
            panel_request = self._panel_request(lake, request, interval)
            return factor_dataset(
                factors,
                lake,
                panel_request,
                label_horizon=request.label_horizon,
                engine=FactorEngine(lake, self.cache),
                normalize=request.normalize,
            )

    # ---- universes -----------------------------------------------------------------

    def _check_universe(self, owner_id: str | None, request: _UniverseMixin) -> None:
        if request.universe_id is not None:
            UniverseAccess(self._ctx).check_usable(owner_id, request.universe_id)

    def _known_universe(self, lake: Any, universe_id: str) -> None:
        if universe_id in lake.universe_ids():
            return
        if UniverseStore(lake).exists(universe_id):
            raise ValidationError(
                f"The universe {universe_id!r} has no members yet. "
                "Update it on the Universes page, then try again."
            )
        raise NotFoundError(f"no universe {universe_id!r}")

    def _tickers_at(self, lake: Any, request: _UniverseMixin, day: date) -> list[str]:
        if request.universe is not None:
            return list(dict.fromkeys(request.universe))
        assert request.universe_id is not None
        self._known_universe(lake, request.universe_id)
        return lake.members_as_of(request.universe_id, day)

    def _panel_request(
        self,
        lake: Any,
        request: FactorTearSheetRequest
        | FactorDatasetRequest
        | FactorBenchRequest
        | RankGapRequest
        | RankTestRequest,
        interval: Interval,
    ) -> PanelRequest:
        if request.universe is not None:
            return PanelRequest(tuple(request.universe), request.start, request.end, interval)
        assert request.universe_id is not None
        self._known_universe(lake, request.universe_id)
        tickers = lake.members_between(request.universe_id, request.start, request.end)
        if not tickers:
            raise ValidationError(f"universe {request.universe_id!r} has no members in the window")
        spans = lake.get_universe_membership(request.universe_id)
        membership = pd.DataFrame(spans[["ticker", "start_date", "end_date"]])
        return PanelRequest(
            tuple(tickers),
            request.start,
            request.end,
            interval,
            universe_id=request.universe_id,
            membership=membership,
        )
