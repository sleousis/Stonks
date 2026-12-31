"""A vectorised pre-screen for the tuner (BL-49, Hilpisch).

Scoring a parameter set with the event engine costs a full backtest. For a
strategy that can say its target positions for a whole price table at once
(:class:`VectorizedStrategy`), :func:`vectorized_backtest` scores one set in
a few array operations: weights decided at bar ``t``'s close earn the
close-to-close return of bar ``t + 1``, less a flat cost per unit turnover.
That is an approximation (no fills at the open, no participation cap, no
cash rounding), good enough to rank many sets cheaply.

:class:`PrescreenTuner` uses it before the full tuner: it scores a large
grid with the approximation, keeps the best few, and runs the full event
backtest (the objective) only on those. The pre-screen is opt-in and its
scores never stand in for a backtest: the winner is chosen on full scores
only. Screened-out sets still count as trials (principle P2): they appear
in the result's history with a NaN score and ``status="failed"`` (error
``screened_out``), so the trial ledger and the deflated Sharpe see every
configuration that was tried.

A strategy without ``target_positions`` is tuned by the plain grid tuner.

Portfolio simulation with the engine's costs (REQ-LEAD-RANK-7, -11)
--------------------------------------------------------------------
:func:`simulate_portfolio` runs a table of target weights through the event
engine's execution convention, one bar at a time but every name at once:

- weights decided at bar ``t``'s close are sized against the equity and the
  (carried forward) closes of that bar, exactly as a strategy's ``decide``
  sees them, and fill at the **next open** of each ticker;
- each fill is priced by the same :class:`~stonks.backtest.costs.CostModel`
  the :class:`~stonks.backtest.engine.Backtester` uses, in raw shares at the
  raw open with the raw bar volume (and the lagged statistics a model asks
  for), so a spread, an impact, a flat fee and a commission cost the same;
- sells fill before buys, a fresh decision replaces the orders still queued
  for its names, and equity is marked at the carried forward closes.

Prices are total return (``prepare_bars``): a split or a dividend changes
the adjusted series, not the held quantity. The engine credits dividends as
cash, so the two differ by the reinvested dividends. Two simplifications
are documented and checked by tests: buys that cash cannot pay are scaled
down together (the engine scales them one by one in order), and fills are
in full at the open (the engine's default ``ImmediateFillModel``; a
participation cap is not modelled). A name that stops trading keeps its
last mark, like the engine without delisting evidence.

:func:`grid_backtest` scores a parameter grid of a
:class:`VectorizedStrategy` this way. ``stonks.lab.rank_test`` uses the same
simulation for every rank bucket. A test runs both engines on the same cases
(``tests/unit/test_lab_vector_rank.py``). No vectorbt code or dependency is
used (docs/design/open-source-adopt-or-build.md).
"""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Protocol, cast, runtime_checkable

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from stonks.backtest.calendar import calendar_for
from stonks.backtest.costs import AssetClassCostModel, CostModel, FixedCostModel, Trade
from stonks.backtest.metrics import cagr, years_spanned
from stonks.core.interval import Interval
from stonks.core.params import Params, ParamSpace
from stonks.core.protocols import Objective, Strategy, TrialOutcome, TunerResult
from stonks.core.timeutil import as_datetime, day_end
from stonks.core.types import AssetClass
from stonks.lab.parallel import ParallelSettings
from stonks.lab.tuning.base import (
    best_of,
    evaluate_candidates,
    expand_grid,
    grid_axes,
    grid_size_of,
    merge_with_defaults,
    sample_grid,
)
from stonks.lab.tuning.grid import GridTuner
from stonks.lab.tuning.registry import register_tuner
from stonks.logging import get_logger

_log = get_logger("stonks.lab.vectorized")

__all__ = [
    "ORDER_DUST",
    "GridRun",
    "MarketPanel",
    "PortfolioRun",
    "PrescreenTuner",
    "ScreenedCandidate",
    "VectorizedResult",
    "VectorizedStrategy",
    "grid_backtest",
    "load_closes",
    "market_panel",
    "prescreen",
    "price_trades",
    "simulate_portfolio",
    "vectorized_backtest",
]

SCREENED_OUT = "screened_out"


@runtime_checkable
class VectorizedStrategy(Protocol):
    """A strategy class that can give its target weights for a whole table.

    ``closes`` holds daily (adjusted) closes, one column per ticker, oldest
    row first. The result has the same shape: the weight of each ticker
    decided at each bar's close (fractions of equity, 0 = flat, NaN = 0).
    Row ``t`` may only use rows ``<= t``."""

    @classmethod
    def target_positions(cls, closes: pd.DataFrame, params: Mapping[str, Any]) -> pd.DataFrame: ...


def supports_vectorized(strategy_cls: type[Any]) -> bool:
    return callable(getattr(strategy_cls, "target_positions", None))


@dataclass(frozen=True)
class VectorizedResult:
    """Per-bar returns of the approximate backtest and their summary."""

    returns: pd.Series
    turnover: float

    @property
    def total_return(self) -> float:
        return float(np.prod(1.0 + self.returns.to_numpy()) - 1.0)

    def sharpe(self, periods_per_year: float = 252.0) -> float:
        values = self.returns.to_numpy()
        if len(values) < 2:
            return float("nan")
        sd = float(np.std(values, ddof=1))
        if sd == 0.0 or not math.isfinite(sd):
            return float("nan")
        return float(np.mean(values)) / sd * math.sqrt(periods_per_year)


def vectorized_backtest(
    closes: pd.DataFrame,
    weights: pd.DataFrame,
    *,
    cost_bps: float = 0.0,
    start: Any = None,
) -> VectorizedResult:
    """Returns of holding ``weights`` (decided at each close) over the next
    bar, less ``cost_bps`` per unit of turnover. Only returns of bars
    stamped on or after ``start`` count (earlier rows are history)."""
    if cost_bps < 0:
        raise ValueError(f"cost_bps must be >= 0, got {cost_bps}")
    w = weights.reindex(index=closes.index, columns=closes.columns).fillna(0.0)
    asset = closes.pct_change(fill_method=None).fillna(0.0)
    held = w.shift(1).fillna(0.0)  # decided at t, earns bar t + 1
    trades = w.diff().abs()
    if len(trades):
        trades.iloc[0] = w.iloc[0].abs()
    gross = (held * asset).sum(axis=1)
    cost = trades.shift(1).fillna(0.0).sum(axis=1) * cost_bps / 10_000.0
    returns = gross - cost
    if start is not None:
        mask = returns.index >= pd.Timestamp(as_datetime(start))
        returns, trades = returns[mask], trades[mask]
    turnover = float(trades.to_numpy().sum()) if len(trades) else 0.0
    # row sums of frames are Series; pandas types the arithmetic more widely
    return VectorizedResult(returns=cast(pd.Series, returns.astype(float)), turnover=turnover)


def load_closes(
    lake: Any,
    tickers: Sequence[str],
    end: Any,
    *,
    interval: Interval = Interval.DAY_1,
) -> pd.DataFrame:
    """Closes (``adj_close`` when present) per ticker, bars stamped on or
    before ``end``, one column per ticker on the union of their stamps."""
    columns: dict[str, pd.Series] = {}
    stop = day_end(end) if not isinstance(end, datetime) else end
    for ticker in tickers:
        bars = lake.get_bars(ticker, interval, datetime(1900, 1, 1), stop)
        if bars is None or bars.empty:
            continue
        col = "adj_close" if "adj_close" in bars.columns else "close"
        values = np.asarray(pd.to_numeric(bars[col], errors="coerce"), dtype=float)
        if col == "adj_close":
            raw = np.asarray(pd.to_numeric(bars["close"], errors="coerce"), dtype=float)
            values = np.where(np.isnan(values), raw, values)
        columns[ticker] = pd.Series(values, index=pd.to_datetime(bars["timestamp"]))
    if not columns:
        return pd.DataFrame()
    return pd.DataFrame(columns).sort_index()


@dataclass(frozen=True)
class ScreenedCandidate:
    params: Params
    score: float


def prescreen(
    strategy_cls: type[Any],
    candidates: Sequence[Params],
    closes: pd.DataFrame,
    *,
    start: Any = None,
    cost_bps: float = 0.0,
    metric: str = "sharpe",
) -> list[ScreenedCandidate]:
    """The approximate score of each candidate, in candidate order. A
    candidate whose weights raise scores NaN."""
    if not supports_vectorized(strategy_cls):
        raise TypeError(f"{strategy_cls.__name__} has no target_positions")
    if metric not in ("sharpe", "total_return"):
        raise ValueError(f"metric must be 'sharpe' or 'total_return', got {metric!r}")
    out: list[ScreenedCandidate] = []
    for params in candidates:
        try:
            weights = strategy_cls.target_positions(closes, params)
            result = vectorized_backtest(closes, weights, cost_bps=cost_bps, start=start)
            score = result.sharpe() if metric == "sharpe" else result.total_return
        except Exception as exc:
            _log.warning("prescreen.candidate_failed", params=dict(params), error=str(exc))
            score = float("nan")
        out.append(ScreenedCandidate(params=dict(params), score=score))
    return out


@register_tuner("prescreen")
class PrescreenTuner:
    """Pre-screened grid.

    Screen a large grid with the vectorised backtest, then run the full
    backtest (the objective) on the best ``budget`` of them (module doc).
    A strategy without ``target_positions`` gets the plain grid search.

    ``grid_size`` points per axis, at most ``max_candidates`` points in all
    (a seeded sample beyond that). ``cost_bps`` charges the screen a flat
    cost per unit turnover, so it does not favour churn."""

    class Options(BaseModel):
        model_config = ConfigDict(extra="forbid")

        #: Points per numeric axis of the screened grid.
        grid_size: int = Field(default=10, ge=1, le=50)
        #: At most this many points screened (a seeded sample beyond it).
        max_candidates: int = Field(default=2_000, ge=1, le=100_000)
        #: Flat cost per unit turnover charged to the screen, in bps.
        cost_bps: float = Field(default=5.0, ge=0, le=1_000)

    def __init__(
        self,
        grid_size: int = 10,
        max_candidates: int = 2_000,
        *,
        seed: int = 0,
        cost_bps: float = 5.0,
        parallel: ParallelSettings | None = None,
    ) -> None:
        if grid_size < 1 or max_candidates < 1:
            raise ValueError("grid_size and max_candidates must be >= 1")
        self._grid_size = grid_size
        self._max_candidates = max_candidates
        self._seed = seed
        self._cost_bps = cost_bps
        self._parallel = parallel or ParallelSettings()
        #: The last run's screen, in candidate order (for reports).
        self.last_screen: list[ScreenedCandidate] = []

    def tune(
        self,
        strategy_cls: type[Strategy],
        param_space: ParamSpace,
        objective: Objective,
        dataset: Any,
        budget: int,
    ) -> TunerResult:
        if not supports_vectorized(strategy_cls):
            _log.info("prescreen.unsupported", strategy=strategy_cls.__name__)
            return GridTuner(self._grid_size, self._seed, self._parallel).tune(
                strategy_cls, param_space, objective, dataset, budget
            )
        axes = grid_axes(param_space, self._grid_size)
        if grid_size_of(axes) > self._max_candidates:
            points = sample_grid(axes, self._max_candidates, random.Random(self._seed))
        else:
            points = list(expand_grid(param_space, self._grid_size))
        candidates = [merge_with_defaults(p, param_space) for p in points]
        train_start, train_end = dataset.train_window
        closes = load_closes(dataset.lake, list(dataset.universe), train_end)
        self.last_screen = prescreen(
            strategy_cls, candidates, closes, start=train_start, cost_bps=self._cost_bps
        )
        # The screen score is a Sharpe, higher is better, whatever the
        # objective's direction (BE-58): the objective only picks among the
        # full backtests below.
        order = sorted(
            range(len(candidates)),
            key=lambda i: (
                math.isnan(self.last_screen[i].score),
                -self.last_screen[i].score if not math.isnan(self.last_screen[i].score) else 0.0,
                i,
            ),
        )
        kept = sorted(order[: max(1, budget)])
        _log.info(
            "prescreen.done",
            strategy=strategy_cls.__name__,
            screened=len(candidates),
            kept=len(kept),
        )
        full = evaluate_candidates(
            strategy_cls,
            [candidates[i] for i in kept],
            objective,
            dataset,
            parallel=self._parallel,
            root_seed=self._seed,
            log_prefix="prescreen",
        )
        by_index = dict(zip(kept, full, strict=True))
        trials: list[TrialOutcome] = [
            by_index.get(i)
            or TrialOutcome.failed(
                candidates[i], f"{SCREENED_OUT} (pre-screen score {self.last_screen[i].score:.4g})"
            )
            for i in range(len(candidates))
        ]
        best_params, best_score = best_of(full, objective.direction, param_space)
        return TunerResult(
            best_params=best_params,
            best_score=best_score,
            history=[(t.params, t.score) for t in trials],
            trials=trials,
        )


# ---- portfolio simulation with the engine's costs (REQ-LEAD-RANK-7, -11) ---------

#: An order smaller than this share of the larger of the held and the target
#: quantity is float noise and is not placed.
ORDER_DUST = 1e-9
#: The statistics tables a :class:`MarketPanel` may carry (lagged, raw units).
_STATS = ("adv", "sigma_daily", "half_spread_bps")


@dataclass(frozen=True)
class MarketPanel:
    """A universe's bars as aligned tables: one row per bar stamp of any
    ticker (oldest first), one column per ticker, NaN where a ticker has no
    bar.

    ``opens`` and ``closes`` are in adjusted (total return) units, so
    ``raw = adjusted / price_factor``. ``volumes`` are raw shares (``None``:
    unknown, so no volume impact). ``stats`` holds the lagged ``adv``,
    ``sigma_daily`` and ``half_spread_bps`` tables for a cost model that
    reads them (``CostModelSettings.market_stats_spec``)."""

    opens: pd.DataFrame
    closes: pd.DataFrame
    volumes: pd.DataFrame | None = None
    price_factor: pd.DataFrame | None = None
    asset_classes: Mapping[str, AssetClass] = field(default_factory=dict)
    stats: Mapping[str, pd.DataFrame] | None = None
    interval: Interval = Interval.DAY_1

    def __post_init__(self) -> None:
        index, columns = self.closes.index, self.closes.columns
        if not index.is_monotonic_increasing or not index.is_unique:
            raise ValueError("a market panel's stamps must be unique and ascending")
        frames = [self.opens, self.volumes, self.price_factor, *(self.stats or {}).values()]
        for frame in frames:
            if frame is not None and not (
                frame.index.equals(index) and frame.columns.equals(columns)
            ):
                raise ValueError("every table of a market panel needs the same rows and columns")
        unknown = set(self.stats or {}) - set(_STATS)
        if unknown:
            raise ValueError(f"unknown statistics {sorted(unknown)}; expected {list(_STATS)}")

    @property
    def tickers(self) -> list[str]:
        return [str(c) for c in self.closes.columns]

    def asset_class(self, ticker: str) -> AssetClass:
        return self.asset_classes.get(ticker, "equity")


def market_panel(
    lake: Any,
    tickers: Sequence[str],
    start: Any,
    end: Any,
    *,
    interval: Interval = Interval.DAY_1,
    cost_model: CostModel | None = None,
) -> MarketPanel:
    """The :class:`MarketPanel` of ``tickers`` with bars in ``[start, end]``
    (split and dividend adjusted the factor engine's way). When
    ``cost_model`` reads lagged statistics they are computed from earlier
    bars only, with the engine's warm-up before ``start``. Prices are in the
    major unit of each ticker's own currency: nothing is converted, so a
    basket in several currencies is ranked on local returns. Every ticker of
    ``tickers`` is a column, also one without bars. Membership gates the
    decisions (the scores), never the marks, so every bar is loaded."""
    names = list(dict.fromkeys(tickers))
    warm, lo, hi = panel_window(start, end, cost_model)
    spec = getattr(cost_model, "market_stats_spec", None)
    pieces = [
        _panel_tables(lake, names[at : at + _CHUNK_NAMES], interval, warm, hi, spec)
        for at in range(0, len(names), _CHUNK_NAMES)
    ]
    stamps: pd.DatetimeIndex = pd.DatetimeIndex([])
    for piece in pieces:
        stamps = pd.DatetimeIndex(stamps.union(pd.DatetimeIndex(piece["open"].index)))
    if not len(stamps):
        empty = pd.DataFrame(index=pd.DatetimeIndex([]), columns=names, dtype=float)
        return MarketPanel(opens=empty, closes=empty.copy(), interval=interval)
    index = pd.DatetimeIndex(stamps[np.asarray(stamps >= pd.Timestamp(lo))])

    def whole(name: str) -> pd.DataFrame:
        # popped piece by piece, so the tables are never held twice
        parts = [piece.pop(name).reindex(index).to_numpy() for piece in pieces]
        return pd.DataFrame(np.hstack(parts), index=index, columns=names)

    return MarketPanel(
        opens=whole("open"),
        closes=whole("close"),
        volumes=whole("volume"),
        price_factor=whole("pf"),
        asset_classes=asset_classes_of(lake, names),
        stats={k: whole(k) for k in _STATS} if spec is not None else None,
        interval=interval,
    )


#: Names read at a time, so the bars of a large universe are never all in
#: memory as rows (REQ-LEAD-RANK-11).
_CHUNK_NAMES = 250


def panel_window(start: Any, end: Any, cost_model: Any) -> tuple[datetime, datetime, datetime]:
    """``(first bar read, first bar kept, last bar)`` of a market panel: a
    cost model that reads lagged statistics needs bars before ``start``."""
    from stonks.core.timeutil import day_start

    lo: datetime = day_start(start) if not isinstance(start, datetime) else start
    hi: datetime = day_end(end) if not isinstance(end, datetime) else end
    spec = getattr(cost_model, "market_stats_spec", None)
    warm = lo if spec is None else lo - timedelta(days=int(spec.lookback_bars * 2 + 10))
    return warm, lo, hi


def _panel_tables(
    lake: Any, names: list[str], interval: Interval, warm: datetime, hi: datetime, spec: Any
) -> dict[str, pd.DataFrame]:
    """The tables of :func:`market_panel` for some of its names."""
    from stonks.backtest.fills import lagged_market_stats
    from stonks.factors.engine import prepare_bars, read_bars
    from stonks.fx.units import price_scales
    from stonks.store.corporate_actions import LakeCorporateActions

    raw = read_bars(lake, names, interval, warm, hi)
    close = np.asarray(pd.to_numeric(raw["close"], errors="coerce"), dtype=float)
    raw = pd.DataFrame(raw.loc[np.isfinite(close) & (close > 0)]).reset_index(drop=True)
    prepared = prepare_bars(raw, LakeCorporateActions(lake).load(names))
    columns = ("open", "close", "volume", "pf", *(_STATS if spec is not None else ()))
    if prepared.empty:
        empty = pd.DataFrame(index=pd.DatetimeIndex([]), columns=names, dtype=float)
        return dict.fromkeys(columns, empty)

    def wide(frame: pd.DataFrame, column: str) -> pd.DataFrame:
        long = frame.drop_duplicates(["timestamp", "ticker"], keep="last")
        table = long.pivot(index="timestamp", columns="ticker", values=column)
        table.index = pd.DatetimeIndex(pd.to_datetime(table.index))
        return table.reindex(columns=names).astype(float)

    out = {c: wide(prepared, c) for c in ("open", "close", "pf")}
    # pounds, not pence: the least fee and the cash are in the major unit
    scale = price_scales(lake, names)
    unit = np.array([scale.get(t, 1.0) for t in names])
    out |= {c: out[c] * unit for c in ("open", "close")}
    out["volume"] = wide(prepared.assign(volume=prepared["volume"] / prepared["vf"]), "volume")
    if spec is not None:
        lagged = lagged_market_stats(raw, spec)
        lagged["ticker"] = np.asarray(raw["ticker"])
        lagged["timestamp"] = np.asarray(pd.to_datetime(raw["timestamp"]))
        out |= {name: wide(lagged, name) for name in _STATS}
    return out


def asset_classes_of(lake: Any, tickers: Sequence[str]) -> dict[str, AssetClass]:
    sql = getattr(lake, "sql", None)
    if not callable(sql) or not tickers:
        return {}
    try:
        rows = cast(
            pd.DataFrame,
            sql("SELECT id, asset_class FROM instruments WHERE id = ANY(?)", [list(tickers)]),
        )
    except Exception as exc:  # a lake without instruments
        _log.warning("vectorized.asset_classes_failed", error=str(exc))
        return {}
    return {
        str(i): cast(AssetClass, str(a))
        for i, a in zip(list(rows["id"]), list(rows["asset_class"]), strict=True)
        if a is not None
    }


# ---- pricing trades ----------------------------------------------------------------


def price_trades(
    cost_model: CostModel,
    *,
    tickers: Sequence[str],
    side: str,
    quantities: np.ndarray,
    prices: np.ndarray,
    volumes: np.ndarray | None = None,
    asset_classes: Sequence[AssetClass] | None = None,
    stats: Mapping[str, np.ndarray] | None = None,
    periods_per_year: Sequence[float | None] | None = None,
    day: date | None = None,
    exact: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """``(fill prices, fees)`` of one side's trades, in raw units, from
    ``cost_model``. The default :class:`AssetClassCostModel` settings
    (square root impact, class spreads, no commission schedule and no market
    tax on a known ticker) are priced
    as arrays. Anything else, or ``exact=True``, calls
    ``cost_model.cost`` trade by trade, the broker's own path."""
    if side not in ("buy", "sell"):
        raise ValueError(f"side must be 'buy' or 'sell', got {side!r}")
    n = len(tickers)
    q = np.asarray(quantities, dtype=float)
    p = np.asarray(prices, dtype=float)
    classes: list[AssetClass] = list(asset_classes) if asset_classes is not None else ["equity"] * n
    vols = None if volumes is None else np.asarray(volumes, dtype=float)
    fast = None if exact else _array_rates(cost_model, classes)
    if fast is not None:
        return _price_arrays(fast, side, q, p, vols)
    fills, fees = np.empty(n), np.empty(n)
    for k in range(n):

        def stat(name: str, k: int = k) -> float | None:
            if stats is None or name not in stats:
                return None
            value = float(stats[name][k])
            return value if math.isfinite(value) else None

        volume = None if vols is None or not math.isfinite(vols[k]) else float(vols[k])
        cost = cost_model.cost(
            Trade(
                ticker=str(tickers[k]),
                side="buy" if side == "buy" else "sell",
                quantity=float(q[k]),
                price=float(p[k]),
                asset_class=classes[k],
                bar_volume=volume,
                adv=stat("adv"),
                sigma_daily=stat("sigma_daily"),
                half_spread_bps=stat("half_spread_bps"),
                periods_per_year=None if periods_per_year is None else periods_per_year[k],
                day=day,
            )
        )
        fills[k], fees[k] = cost.fill_price, cost.fee
    return fills, fees


@dataclass(frozen=True)
class _Rates:
    """Per-trade rates of a model the arrays can price."""

    half_spread_bps: np.ndarray
    fee_flat: np.ndarray
    fee_bps: np.ndarray
    fee_min: np.ndarray
    fee_min_share: np.ndarray
    impact_bps: float
    max_impact_bps: float
    spread_factor: float
    impact_factor: float
    timing_bps: float

    def take(self, cols: np.ndarray) -> _Rates:
        return _Rates(
            half_spread_bps=self.half_spread_bps[cols],
            fee_flat=self.fee_flat[cols],
            fee_bps=self.fee_bps[cols],
            fee_min=self.fee_min[cols],
            fee_min_share=self.fee_min_share[cols],
            impact_bps=self.impact_bps,
            max_impact_bps=self.max_impact_bps,
            spread_factor=self.spread_factor,
            impact_factor=self.impact_factor,
            timing_bps=self.timing_bps,
        )


def _array_rates(model: CostModel, classes: Sequence[AssetClass]) -> _Rates | None:
    if isinstance(model, FixedCostModel):
        return None  # a flat fee per trade: cheap enough trade by trade
    if not isinstance(model, AssetClassCostModel) or model.market_stats_spec is not None:
        return None
    s = model.settings
    per_class = [s.for_asset_class(c) for c in classes]
    charged = s.commissions.commission_multiplier != 0
    if charged and s.market_taxes.charges:
        return None
    if charged and any(c.commission != "none" or c.us_sell_fees for c in per_class):
        return None
    algo = model.algo
    return _Rates(
        half_spread_bps=np.array([c.half_spread_bps for c in per_class], dtype=float),
        fee_flat=np.array([c.fee_flat for c in per_class], dtype=float),
        fee_bps=np.array([c.fee_bps for c in per_class], dtype=float),
        fee_min=np.array([c.fee_min for c in per_class], dtype=float),
        fee_min_share=np.array([c.fee_min_share for c in per_class], dtype=float),
        impact_bps=s.impact_bps,
        max_impact_bps=s.max_impact_bps,
        spread_factor=1.0 if algo is None else algo.spread_factor,
        impact_factor=1.0 if algo is None else algo.impact_factor,
        timing_bps=0.0 if algo is None else algo.timing_bps,
    )


def _price_arrays(
    r: _Rates, side: str, q: np.ndarray, p: np.ndarray, volumes: np.ndarray | None
) -> tuple[np.ndarray, np.ndarray]:
    """``AssetClassCostModel.cost`` with the ``sqrt`` and ``class`` models,
    as arrays and in the same order of operations."""
    impact = np.zeros(len(q))
    if r.impact_bps != 0.0 and volumes is not None:
        known = ~np.isnan(volumes)
        positive = known & (volumes > 0)
        with np.errstate(divide="ignore", invalid="ignore"):
            raw = np.minimum(r.impact_bps * np.sqrt(q / volumes), r.max_impact_bps)
        impact = np.where(positive, raw, np.where(known, r.max_impact_bps, 0.0))
    adverse = r.half_spread_bps * r.spread_factor + impact * r.impact_factor + r.timing_bps
    shift = p * adverse / 10_000.0
    fill = p + shift if side == "buy" else p - shift
    value = fill * q
    least = np.minimum(r.fee_min, r.fee_min_share * value)
    return fill, np.maximum(r.fee_flat + r.fee_bps / 10_000.0 * value, least)


# ---- the simulation ------------------------------------------------------------------


@dataclass(frozen=True)
class PortfolioRun:
    """One simulated book: equity at each bar's close and what it traded."""

    dates: pd.DatetimeIndex
    #: Cash plus holdings at each bar's (carried forward) closes.
    equity: np.ndarray
    #: Cash at each bar's close.
    cash: np.ndarray
    #: Money traded per bar (both sides, at fill prices).
    traded: np.ndarray
    #: Spread, impact, fees and commissions paid per bar.
    costs: np.ndarray
    #: Bars a decision was made on, and the names it targeted.
    decisions: pd.DatetimeIndex
    names: np.ndarray
    initial_cash: float

    @property
    def returns(self) -> pd.Series:
        values = np.concatenate([[self.initial_cash], self.equity])
        return pd.Series(values[1:] / values[:-1] - 1.0, index=self.dates)

    @property
    def total_return(self) -> float:
        if not len(self.equity):
            return 0.0
        return float(self.equity[-1] / self.initial_cash - 1.0)

    def segment(self, lo: int, hi: int) -> dict[str, float]:
        """Yearly return, yearly one-way turnover, yearly cost and mean
        names targeted between bar positions ``lo`` and ``hi`` (inclusive).
        The first bar's value is the start, so a segment from 0 starts at
        the initial cash."""
        if hi <= lo or hi >= len(self.equity):
            nan = float("nan")
            return {"yearly_return": nan, "turnover": nan, "cost": nan, "names": nan}
        span = [
            cast(pd.Timestamp, self.dates[lo]).to_pydatetime(),
            cast(pd.Timestamp, self.dates[hi]).to_pydatetime(),
        ]
        years = years_spanned(span)
        start_value = self.initial_cash if lo == 0 else float(self.equity[lo])
        window = slice(lo if lo == 0 else lo + 1, hi + 1)
        average = float(np.mean(self.equity[window]))
        picked = (self.decisions >= self.dates[lo]) & (self.decisions <= self.dates[hi])
        names = self.names[picked]
        return {
            "yearly_return": cagr(start_value, float(self.equity[hi]), years),
            "turnover": float(self.traded[window].sum()) / 2.0 / average / years
            if average > 0
            else float("nan"),
            "cost": float(self.costs[window].sum()) / average / years
            if average > 0
            else float("nan"),
            "names": float(np.mean(names)) if len(names) else float("nan"),
        }


class _Book:
    """The arrays of one simulated book (cash account, long only)."""

    def __init__(self, panel: MarketPanel, cost_model: CostModel, cash: float) -> None:
        self.panel = panel
        self.model = cost_model
        self.tickers = panel.tickers
        self.classes: list[AssetClass] = [panel.asset_class(t) for t in self.tickers]
        n = len(self.tickers)
        self.q = np.zeros(n)
        self.cash = float(cash)
        self.pending = np.zeros(n)
        self.opens = panel.opens.to_numpy(dtype=float)
        self.factor = (
            panel.price_factor.to_numpy(dtype=float) if panel.price_factor is not None else None
        )
        self.volumes = panel.volumes.to_numpy(dtype=float) if panel.volumes is not None else None
        self.stats = (
            {k: v.to_numpy(dtype=float) for k, v in panel.stats.items()} if panel.stats else None
        )
        if getattr(cost_model, "market_stats_spec", None) is not None and self.stats is None:
            raise ValueError("this cost model reads lagged statistics: build the panel with it")
        self.periods = [calendar_for(c).periods_per_year(panel.interval) for c in self.classes]
        #: The model's rates per column when the arrays can price it.
        self.rates = _array_rates(cost_model, self.classes)

    def fill(self, i: int) -> tuple[float, float]:
        """Fill the queued orders of the names with an open at bar ``i``;
        returns ``(money traded, costs paid)``."""
        o = self.opens[i]
        ready = (self.pending != 0) & np.isfinite(o) & (o > 0)
        if not ready.any():
            return 0.0, 0.0
        traded = paid = 0.0
        sells = np.nonzero(ready & (self.pending < 0) & (self.q > 0))[0]
        if len(sells):
            # long only: a sell never goes beyond the holding
            qty = np.minimum(-self.pending[sells], self.q[sells])
            notional, fees, adverse = self._price(i, sells, qty, "sell")
            self.cash += float(notional.sum() - fees.sum())
            self.q[sells] -= qty
            traded += float(notional.sum())
            paid += float(fees.sum() + adverse.sum())
        buys = np.nonzero(ready & (self.pending > 0))[0]
        if len(buys):
            qty = self.pending[buys].copy()
            notional, fees, adverse = self._price(i, buys, qty, "buy")
            if notional.sum() + fees.sum() > self.cash:
                # cash binds: every buy shrinks by the same share (module doc)
                room = self.cash - float(fees.sum())
                scale = max(0.0, room / float(notional.sum())) if notional.sum() > 0 else 0.0
                qty = qty * scale
                notional, fees, adverse = self._price(i, buys, qty, "buy")
                keep = qty > 0
                qty, notional, fees, adverse = qty[keep], notional[keep], fees[keep], adverse[keep]
                buys = buys[keep]
            self.cash -= float(notional.sum() + fees.sum())
            self.q[buys] += qty
            traded += float(notional.sum())
            paid += float(fees.sum() + adverse.sum())
        self.pending[ready] = 0.0
        return traded, paid

    def _price(
        self, i: int, cols: np.ndarray, qty: np.ndarray, side: str
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``(money at fill prices, fees, money lost to the adverse price)``
        of trading ``qty`` adjusted shares of ``cols`` at bar ``i``'s open."""
        pf = self.factor[i, cols] if self.factor is not None else np.ones(len(cols))
        pf = np.where(np.isfinite(pf) & (pf > 0), pf, 1.0)
        raw_qty = qty * pf
        raw_open = self.opens[i, cols] / pf
        volumes = self.volumes[i, cols] if self.volumes is not None else None
        if self.rates is not None:
            fills, fees = _price_arrays(self.rates.take(cols), side, raw_qty, raw_open, volumes)
            return raw_qty * fills, fees, raw_qty * np.abs(fills - raw_open)
        fills, fees = price_trades(
            self.model,
            tickers=[self.tickers[c] for c in cols],
            side=side,
            quantities=raw_qty,
            prices=raw_open,
            volumes=volumes,
            asset_classes=[self.classes[c] for c in cols],
            stats={k: v[i, cols] for k, v in self.stats.items()} if self.stats else None,
            periods_per_year=[self.periods[c] for c in cols],
            day=cast(pd.Timestamp, self.panel.opens.index[i]).date(),
        )
        notional = raw_qty * fills
        adverse = raw_qty * np.abs(fills - raw_open)
        return notional, fees, adverse

    def decide(self, weights: np.ndarray, marks: np.ndarray) -> int:
        """Queue the orders that move the book to ``weights`` of its equity
        at ``marks``; returns the number of names targeted."""
        priced = np.isfinite(marks) & (marks > 0)
        equity = self.cash + float(np.dot(self.q, np.where(priced, marks, 0.0)))
        safe = np.where(priced, marks, 1.0)
        target = np.where(priced, weights * equity / safe, self.q)
        delta = target - self.q
        fresh = np.abs(delta) > ORDER_DUST * np.maximum(np.abs(target), np.abs(self.q))
        self.pending = np.where(fresh, delta, self.pending)
        return int(np.count_nonzero(priced & (weights > 0)))

    def value(self, marks: np.ndarray) -> float:
        return self.cash + float(np.dot(self.q, np.where(np.isfinite(marks), marks, 0.0)))


def simulate_portfolio(
    panel: MarketPanel,
    targets: pd.DataFrame,
    *,
    cost_model: CostModel | None = None,
    cash: float = 1_000_000.0,
) -> PortfolioRun:
    """Run ``targets`` (rows: decision bars of ``panel``; columns: tickers;
    values: fractions of equity, NaN = 0) through the engine's execution
    convention and ``cost_model`` (module doc). Long only: a negative
    weight is refused, and so is a decision row that is not a bar."""
    if cash <= 0 or not math.isfinite(cash):
        raise ValueError(f"cash must be a positive number, got {cash}")
    index = panel.closes.index
    weights = targets.reindex(columns=panel.closes.columns).astype(float).fillna(0.0)
    values = weights.to_numpy(dtype=float)
    if (values < 0).any() or not np.isfinite(values).all():
        raise ValueError("target weights must be finite and >= 0 (long only)")
    rows = index.get_indexer(weights.index)
    if (rows < 0).any():
        raise ValueError("every decision row must be a bar of the panel")
    by_bar = dict(zip(rows.tolist(), range(len(rows)), strict=True))
    book = _Book(panel, cost_model or FixedCostModel(), cash)
    closes = panel.closes.to_numpy(dtype=float)
    last = np.full(closes.shape[1], np.nan)
    n_bars = len(index)
    equity, held_cash = np.empty(n_bars), np.empty(n_bars)
    traded, costs = np.zeros(n_bars), np.zeros(n_bars)
    decided: list[int] = []
    names: list[int] = []
    for i in range(n_bars):
        traded[i], costs[i] = book.fill(i)
        row = closes[i]
        valid = np.isfinite(row) & (row > 0)
        last = np.where(valid, row, last)
        k = by_bar.get(i)
        if k is not None:
            decided.append(i)
            names.append(book.decide(values[k], last))
        equity[i] = book.value(last)
        held_cash[i] = book.cash
    return PortfolioRun(
        dates=pd.DatetimeIndex(index),
        equity=equity,
        cash=held_cash,
        traded=traded,
        costs=costs,
        decisions=pd.DatetimeIndex(index[decided]),
        names=np.asarray(names, dtype=float),
        initial_cash=float(cash),
    )


def decision_rows(index: pd.Index, every_bars: int, start: Any = None) -> pd.DatetimeIndex:
    """Every ``every_bars``-th bar of ``index`` from the first on or after
    ``start``: the engine's rebalance cadence, counted in bars."""
    if every_bars < 1:
        raise ValueError(f"every_bars must be >= 1, got {every_bars}")
    stamps = pd.DatetimeIndex(index)
    if start is not None:
        stamps = stamps[stamps >= pd.Timestamp(as_datetime(start))]
    return stamps[::every_bars]


# ---- parameter grids ------------------------------------------------------------------


@dataclass(frozen=True)
class GridRun:
    """One parameter set of :func:`grid_backtest`; ``run`` is ``None`` and
    ``error`` says why when its weights could not be built."""

    params: Params
    run: PortfolioRun | None
    error: str | None = None

    def sharpe(self) -> float:
        if self.run is None:
            return float("nan")
        periods = calendar_for("equity").periods_per_year(Interval.DAY_1)
        values = self.run.returns.to_numpy()
        if len(values) < 2:
            return float("nan")
        sd = float(np.std(values, ddof=1))
        if sd == 0.0 or not math.isfinite(sd):
            return float("nan")
        return float(np.mean(values)) / sd * math.sqrt(periods)


def grid_backtest(
    strategy_cls: type[Any],
    candidates: Sequence[Params],
    panel: MarketPanel,
    *,
    cost_model: CostModel | None = None,
    cash: float = 1_000_000.0,
    start: Any = None,
    every_bars: int = 1,
) -> list[GridRun]:
    """Every candidate of a :class:`VectorizedStrategy` through
    :func:`simulate_portfolio`, in candidate order. Weights come from the
    whole adjusted close table (rows before ``start`` are warm-up), and the
    book trades from ``start`` every ``every_bars`` bars. A candidate whose
    weights raise is kept with its error, so the caller still counts it as
    a trial (P2)."""
    if not supports_vectorized(strategy_cls):
        raise TypeError(f"{strategy_cls.__name__} has no target_positions")
    rows = decision_rows(panel.closes.index, every_bars, start)
    trading = panel
    if start is not None:
        keep = np.asarray(panel.closes.index >= pd.Timestamp(as_datetime(start)))
        trading = _rows(panel, keep)
    out: list[GridRun] = []
    for params in candidates:
        try:
            weights = strategy_cls.target_positions(panel.closes, params)
            run = simulate_portfolio(
                trading, weights.reindex(rows).fillna(0.0), cost_model=cost_model, cash=cash
            )
        except Exception as exc:
            _log.warning("vectorized.grid_candidate_failed", params=dict(params), error=str(exc))
            out.append(GridRun(params=dict(params), run=None, error=str(exc)))
            continue
        out.append(GridRun(params=dict(params), run=run))
    return out


def _rows(panel: MarketPanel, keep: np.ndarray) -> MarketPanel:
    def cut(frame: pd.DataFrame | None) -> pd.DataFrame | None:
        return None if frame is None else frame.loc[keep]

    return MarketPanel(
        opens=panel.opens.loc[keep],
        closes=panel.closes.loc[keep],
        volumes=cut(panel.volumes),
        price_factor=cut(panel.price_factor),
        asset_classes=panel.asset_classes,
        stats={k: v.loc[keep] for k, v in panel.stats.items()} if panel.stats else None,
        interval=panel.interval,
    )
