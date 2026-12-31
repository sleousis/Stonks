"""Rank tests: a factor's names split into buckets, each bucket a book with
costs (REQ-LEAD-RANK-7).

On each decision bar the names with a score are ranked and split into
``n_buckets`` equal-count buckets (bucket 1 holds the lowest values). Names
with the same value share the buckets their ranks cover, the tear sheet's
rule (:mod:`stonks.stats.buckets`), and ``note`` says when too few distinct
values filled every bucket. Each bucket is a book that holds its names at
equal weight (a shared name at its share) until the next decision, simulated by
:func:`stonks.lab.vectorized.simulate_portfolio` with the backtest's own
cost model, so its return is after spread, impact, fees and commissions.
The equal-weight universe (every scored name) is simulated the same way,
with the same costs, so a bucket's excess over it is like for like.

For the whole window and each half the result gives, per bucket: the
yearly return, its excess over the equal-weight universe and over the
benchmark, the mean number of names, the yearly one-way turnover and the
yearly cost. The halves split the bars at the middle one, so a result that
only holds in one half shows it.

The result also states the money at which the top bucket's yearly cost
doubles, from the same cost model (:mod:`stonks.lab.capacity`,
REQ-LEAD-RANK-15).

A decision bar with fewer than ``max(n_buckets, min_names)`` scored names
makes no decision: every book keeps what it holds. Scores outside a stored
universe's membership are NaN (the factor engine's panel), so a name that
leaves the universe is sold at the next decision (P14). No look-ahead: a
bucket decided at a close fills at the next open (P12).
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Literal, cast

import numpy as np
import pandas as pd

from stonks.backtest.costs import CostModel
from stonks.backtest.metrics import cagr, years_spanned
from stonks.lab.capacity import Capacity, cost_doubling_cash
from stonks.lab.vectorized import MarketPanel, PortfolioRun, simulate_portfolio
from stonks.stats.buckets import bucket_shares, tied_dates, tied_note

__all__ = [
    "BUCKET_CHOICES",
    "BucketResult",
    "PeriodStats",
    "RankTestOptions",
    "RankTestResult",
    "SideBySideRow",
    "bucket_targets",
    "rank_test",
    "side_by_side",
]

#: The bucket counts a rank test offers (REQ-LEAD-RANK-7).
BUCKET_CHOICES = (5, 10, 20)

Period = Literal["whole", "first_half", "second_half"]
_PERIODS: tuple[Period, ...] = ("whole", "first_half", "second_half")


@dataclass(frozen=True)
class RankTestOptions:
    n_buckets: int = 10
    #: Fewest scored names a decision needs (and never fewer than buckets).
    min_names: int = 5
    #: Share of each book's equity invested at a decision.
    gross: float = 1.0
    #: Starting cash of each book. Flat fees and impact depend on it.
    cash: float = 1_000_000.0
    #: Search the money at which the top bucket's costs double.
    capacity: bool = True

    def __post_init__(self) -> None:
        if self.n_buckets not in BUCKET_CHOICES:
            raise ValueError(f"n_buckets must be one of {BUCKET_CHOICES}, got {self.n_buckets}")
        if self.min_names < 2:
            raise ValueError("min_names must be at least 2")
        if not 0.0 < self.gross <= 1.0:
            raise ValueError("gross must be above 0 and at most 1")
        if not (self.cash > 0 and math.isfinite(self.cash)):
            raise ValueError("cash must be a positive number")


@dataclass(frozen=True)
class PeriodStats:
    period: Period
    start: str
    end: str
    #: Compound yearly return after costs.
    yearly_return: float
    #: ``yearly_return`` less the equal-weight universe's.
    excess_universe: float
    #: ``yearly_return`` less the benchmark's (NaN without a benchmark).
    excess_benchmark: float
    #: Mean number of names held per decision.
    names: float
    #: Money traded one way per year, as a share of the mean equity.
    turnover: float
    #: Costs paid per year, as a share of the mean equity.
    costs: float


@dataclass(frozen=True)
class BucketResult:
    #: 1 holds the lowest values, ``n_buckets`` the highest.
    bucket: int
    periods: list[PeriodStats]


@dataclass(frozen=True)
class RankTestResult:
    status: Literal["ok", "n/a"]
    n_buckets: int
    n_decisions: int
    note: str = ""
    window: tuple[str, str] = ("", "")
    #: The bucket the factor's direction calls best.
    top_bucket: int = 0
    benchmark: str | None = None
    buckets: list[BucketResult] = field(default_factory=list)
    #: The equal-weight universe, simulated with the same costs.
    universe: list[PeriodStats] = field(default_factory=list)
    #: The benchmark's yearly return per period (NaN without one).
    benchmark_return: dict[str, float] = field(default_factory=dict)
    #: Top bucket less bottom bucket yearly return, turned by the direction.
    spread: dict[str, float] = field(default_factory=dict)
    #: The money at which the top bucket's yearly cost doubles.
    capacity: Capacity | None = None
    #: Rank tests of this factor in the trial ledger, this one included when
    #: it was recorded (REQ-LEAD-RANK-8). ``None`` when the ledger was not read.
    trials: int | None = None
    #: The lockbox's first day when the window was cut to end before it.
    lockbox_start: str | None = None
    #: The stored universe the test ran on, when it ran on one.
    universe_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _clean(asdict(self))


def _clean(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(v) for v in value]
    return value


def bucket_targets(
    scores: pd.DataFrame, n_buckets: int, min_names: int, gross: float = 1.0
) -> tuple[list[pd.DataFrame], pd.DataFrame]:
    """``(bucket weights, universe weights)`` on the rows of ``scores`` that
    have enough scored names. Bucket ``j`` (0 = lowest) holds its names at
    ``gross / count`` each, and a tied name at its share of that; the
    universe holds every scored name."""
    values = scores.to_numpy(dtype=float)
    need = max(n_buckets, min_names)
    rows = [t for t in range(len(values)) if np.isfinite(values[t]).sum() >= need]
    index = scores.index[rows]
    books = [np.zeros((len(rows), values.shape[1])) for _ in range(n_buckets)]
    universe = np.zeros((len(rows), values.shape[1]))
    for k, t in enumerate(rows):
        ok = np.nonzero(np.isfinite(values[t]))[0]
        shares = bucket_shares(values[t, ok], n_buckets)
        weights = gross * shares / shares.sum(axis=0)
        for j in range(n_buckets):
            books[j][k, ok] = weights[:, j]
        universe[k, ok] = gross / len(ok)
    frames = [pd.DataFrame(b, index=index, columns=scores.columns) for b in books]
    return frames, pd.DataFrame(universe, index=index, columns=scores.columns)


def _bounds(n_bars: int) -> dict[Period, tuple[int, int]]:
    mid = (n_bars - 1) // 2
    return {"whole": (0, n_bars - 1), "first_half": (0, mid), "second_half": (mid, n_bars - 1)}


def _stamp(dates: pd.DatetimeIndex, k: int) -> datetime:
    return cast(pd.Timestamp, dates[k]).to_pydatetime()


def _bench_return(values: np.ndarray, dates: pd.DatetimeIndex, lo: int, hi: int) -> float:
    if hi <= lo or not (np.isfinite(values[lo]) and np.isfinite(values[hi])):
        return float("nan")
    years = years_spanned([_stamp(dates, lo), _stamp(dates, hi)])
    return cagr(float(values[lo]), float(values[hi]), years)


def _stats(
    run: PortfolioRun,
    period: Period,
    lo: int,
    hi: int,
    universe: float,
    bench: float,
) -> PeriodStats:
    seg = run.segment(lo, hi)
    yearly = seg["yearly_return"]
    return PeriodStats(
        period=period,
        start=_stamp(run.dates, lo).date().isoformat(),
        end=_stamp(run.dates, hi).date().isoformat(),
        yearly_return=yearly,
        excess_universe=yearly - universe,
        excess_benchmark=yearly - bench,
        names=seg["names"],
        turnover=seg["turnover"],
        costs=seg["cost"],
    )


def rank_test(
    scores: pd.DataFrame,
    panel: MarketPanel,
    *,
    options: RankTestOptions | None = None,
    cost_model: CostModel | None = None,
    direction: int = 1,
    benchmark: pd.Series | None = None,
    benchmark_name: str | None = None,
) -> RankTestResult:
    """The rank test of ``scores`` (rows: decision bars of ``panel``,
    columns: its tickers) over ``panel`` (module doc). ``benchmark`` holds
    the benchmark's value on the panel's bars (a buy and hold curve)."""
    opts = options or RankTestOptions()
    if direction not in (1, -1):
        raise ValueError("direction must be 1 or -1")
    n_bars = len(panel.closes.index)
    window = (
        (panel.closes.index[0].date().isoformat(), panel.closes.index[-1].date().isoformat())
        if n_bars
        else ("", "")
    )
    base: dict[str, Any] = {"n_buckets": opts.n_buckets, "window": window}
    aligned = scores.reindex(columns=panel.closes.columns)
    buckets, universe = bucket_targets(aligned, opts.n_buckets, opts.min_names, opts.gross)
    if n_bars < 3 or universe.empty:
        need = max(opts.n_buckets, opts.min_names)
        return RankTestResult(
            status="n/a",
            n_decisions=0,
            note=f"needs at least {need} scored names on a decision bar and 3 bars",
            **base,
        )
    runs = [simulate_portfolio(panel, w, cost_model=cost_model, cash=opts.cash) for w in buckets]
    whole = simulate_portfolio(panel, universe, cost_model=cost_model, cash=opts.cash)
    dates = whole.dates
    bench_values = (
        benchmark.reindex(dates).to_numpy(dtype=float)
        if benchmark is not None
        else np.full(n_bars, np.nan)
    )
    bounds = _bounds(n_bars)
    uni_return = {p: whole.segment(*bounds[p])["yearly_return"] for p in _PERIODS}
    bench_return = {p: _bench_return(bench_values, dates, *bounds[p]) for p in _PERIODS}
    results = [
        BucketResult(
            bucket=j + 1,
            periods=[_stats(run, p, *bounds[p], uni_return[p], bench_return[p]) for p in _PERIODS],
        )
        for j, run in enumerate(runs)
    ]
    top, bottom = (results[-1], results[0]) if direction == 1 else (results[0], results[-1])
    spread = {
        p: top.periods[i].yearly_return - bottom.periods[i].yearly_return
        for i, p in enumerate(_PERIODS)
    }
    capacity = (
        cost_doubling_cash(panel, buckets[top.bucket - 1], cost_model=cost_model, cash=opts.cash)
        if opts.capacity
        else None
    )
    tied = tied_dates(aligned.to_numpy(dtype=float), opts.n_buckets, opts.min_names)
    return RankTestResult(
        status="ok",
        n_decisions=len(universe.index),
        note=tied_note(tied, len(universe.index)) if tied else "",
        top_bucket=top.bucket,
        benchmark=benchmark_name if benchmark is not None else None,
        buckets=results,
        universe=[_stats(whole, p, *bounds[p], uni_return[p], bench_return[p]) for p in _PERIODS],
        benchmark_return=bench_return,
        spread=spread,
        capacity=capacity,
        **base,
    )


@dataclass(frozen=True)
class SideBySideRow:
    """One bucket (or ``universe``) of two rank tests of the same factor,
    window and settings on two universes, for one period (REQ-LEAD-RANK-9)."""

    period: Period
    bucket: str
    yearly_a: float
    yearly_b: float
    excess_universe_a: float
    excess_universe_b: float
    names_a: float
    names_b: float


def side_by_side(a: RankTestResult, b: RankTestResult) -> list[SideBySideRow]:
    """The rows of ``a`` and ``b`` next to each other, bucket by bucket and
    period by period, then the equal-weight universe. A bucket one result
    lacks reads NaN on that side."""
    if a.n_buckets != b.n_buckets:
        raise ValueError("both rank tests need the same number of buckets")
    nan = float("nan")

    def by_period(stats: list[PeriodStats]) -> dict[str, PeriodStats]:
        return {p.period: p for p in stats}

    sides: list[tuple[str, dict[str, PeriodStats], dict[str, PeriodStats]]] = []
    a_buckets = {x.bucket: by_period(x.periods) for x in a.buckets}
    b_buckets = {x.bucket: by_period(x.periods) for x in b.buckets}
    for j in range(1, a.n_buckets + 1):
        sides.append((str(j), a_buckets.get(j, {}), b_buckets.get(j, {})))
    sides.append(("universe", by_period(a.universe), by_period(b.universe)))
    rows: list[SideBySideRow] = []
    for period in _PERIODS:
        for label, left, right in sides:
            pa, pb = left.get(period), right.get(period)
            rows.append(
                SideBySideRow(
                    period=period,
                    bucket=label,
                    yearly_a=pa.yearly_return if pa else nan,
                    yearly_b=pb.yearly_return if pb else nan,
                    excess_universe_a=pa.excess_universe if pa else nan,
                    excess_universe_b=pb.excess_universe if pb else nan,
                    names_a=pa.names if pa else nan,
                    names_b=pb.names if pb else nan,
                )
            )
    return rows
