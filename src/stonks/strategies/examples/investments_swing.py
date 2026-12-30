"""InvestmentsSwing: the owner's swing framework as one lab strategy
(docs/strategies/investments-swing.md, the source of truth for every rule).

Three entry branches, each a separate assessment, on adjusted daily bars:

1. ``breakout``: the eight-condition Trend Template, a contracting base
   (VCP) on drying volume, a completed close above the pivot on volume,
   not extended, with the RS line at its high. Stop at the last
   contraction's low, target pivot plus base height.
2. ``range_breakout``: a tight horizontal range touched at both
   boundaries, a completed close above it on volume. Stop
   ``max(lower, upper - 1.5 ATR14)``, target upper plus height.
3. ``oversold_rebound``: after a correction, a KDJ J under zero and
   turning up near or under the middle Bollinger band (the gate bar),
   then a close above the gate bar's high within a few sessions. Stop at
   the recent low, target the middle band.

An entry needs ``(target - entry) / (entry - stop) >= min_rr``.

**Stateless replay.** Every call replays the ticker's positions from its
bars: each raw entry trigger (from bars only), then the exits in the spec
order (stop, partial at target, breakeven, trail, failed breakout, time
stop, max hold). A position lives at most ``max_hold_bars`` bars (the max
hold exit comes before a partial sale and also fires on a bar without a
close) and an exit bar never opens a new one, so a stretch of
``max_hold_bars`` bars without a trigger proves the ticker flat whatever
came before. The replay starts after the latest such stretch (or at the
start of the series), so the answer does not depend on how far back the
bars were read. The RS line's index is read over the ticker's own dates
for the same reason.

**Two branches on one bar.** A bar can trigger more than one branch.
The first in the order breakout, range_breakout, oversold_rebound that
passes the context gates of its day (the RS rank and the regime, both
recomputed for that day from the universe's bars) opens the position, so
a breakout that fails the RS rank leaves the bar to its range breakout.
When none passes, the first one occupies the replay as below.

**Entry context**, applied only to today's entries (``estimate_return``,
then ``decide``): the cross-sectional RS rank (part of the Trend
Template), the earnings blackout, and the market regime's risk multiplier.
The sector and insider context only rank. A trigger that the context
blocked (or that found no cash) still occupies the ticker's replay until
its exits fire, so the ticker cannot re-enter in that time.

**Sizing** in ``decide``: ``floor(equity * risk_per_trade * multiplier /
R)`` shares, at most ``max_position_weight`` of equity, at most
``max_positions`` open, best score first while cash lasts. Held names are
sold when they leave the picks (an exit), and the partial sale sells
``partial_fraction`` on the bar the target is first reached. Long only.

``decide`` needs the evaluation of its ``as_of`` that ``estimate_return``
computed. A fresh instance that never evaluated that day (a production
tick loads one per step) makes no new buys and no partial sales; it still
sells names that left the picks.
"""

from __future__ import annotations

import hashlib
import math
import sys
import weakref
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, ClassVar, Literal

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.core.params import ParameterSpec, ParamUnit
from stonks.core.types import AssetClass, Features, Order, Portfolio
from stonks.features.swing import (
    detect_base,
    detect_range,
    ibd_weighted_return,
    percentile_ranks,
    trend_template,
)
from stonks.logging import get_logger
from stonks.strategies._common import LakeBarCaches, as_datetime, is_fresh, iso, memo_scope
from stonks.strategies.base import BaseStrategy
from stonks.strategies.examples._cross_section import (
    CrossSectionMemo,
    lake_universe,
    parse_universe,
    session_cutoff,
)
from stonks.strategies.examples._swing_context import (
    Regime,
    context_tickers,
    earnings_soon,
    insider_buyers,
    market_regime,
    sector_leaders,
    ticker_sectors,
)
from stonks.strategies.examples._swing_playbook import PlaybookEngine
from stonks.strategies.examples._swing_presets import (
    RULE_PRESETS,
    apply_preset,
    migrate_preset,
    new_switch_classic,
)

__all__ = [
    "BRANCHES",
    "Entry",
    "InvestmentsSwing",
    "Position",
    "TickerState",
    "position_shares",
    "warm_bars",
]

_log = get_logger("stonks.strategies.investments_swing")

Branch = Literal["breakout", "range_breakout", "oversold_rebound"]
Action = Literal["flat", "enter", "hold", "partial", "exit"]

#: The branches in priority order: a bar that triggers two takes the first.
BRANCHES: tuple[Branch, ...] = ("breakout", "range_breakout", "oversold_rebound")
_PIVOT_BRANCHES = ("breakout", "range_breakout")

#: Bars a trigger needs behind it: the Trend Template's 52 week window
#: (the other indicators need fewer, and the recursive KDJ and EMA settle
#: well inside it). A long ``sma200_rising_bars`` needs more, see
#: :func:`warm_bars`.
WARM_BARS = 252
_SMA200 = 200
#: Closes the IBD weighted return reads.
_RS_BARS = 253
#: Context evaluations (RS ranks, regimes, sectors) kept per run: about
#: four kinds for each day a replay window spans, oldest dropped first.
_CONTEXT_MEMO = 4096
#: Distinct universe tuples kept for sharing across context keys (a run
#: has one universe, or one per membership change).
_INTERNED_UNIVERSES = 64
#: KDJ (9, 3, 3), Bollinger (20, 2), the correction high and the 20
#: session high of the rebound branch, and the ATR of the range stop.
_KDJ_N, _BAND_N, _BAND_K = 9, 20, 2.0
_CORRECTION_BARS = 60
_REBOUND_HIGH_BARS = 20
_NEAR_MIDDLE = 0.01
_ATR_BARS = 14
#: Volume bars the base's dry-up check reads.
_DRY_UP_BARS = 50
#: Read length on the first try is ``warm_bars + this * max_hold_bars``.
_FIRST_HOLDS = 3
_EPS_SCORE = 1e-6
#: The parameters a lab search varies. The rest keep their spec defaults
#: unless set by hand: 37 tuned parameters would make a search space no
#: survival test can correct for (every trial counts in the deflated
#: Sharpe), and its 2**37 corners could not even be checked.
_TUNED = frozenset(
    {
        "min_rs_rank",
        "base_bars",
        "vol_mult",
        "max_extension",
        "range_bars",
        "min_correction",
        "min_rr",
        "max_hold_bars",
    }
)
#: The area of each setting, as the lab's trials view groups them.
_GROUPS: dict[str, tuple[str, ...]] = {
    "Setups": ("setups", "universe"),
    "Market": ("index_ticker", "vix_ticker", "breadth_low", "breadth_high", "vix_stress"),
    "Entry": ("min_rr", "earnings_blackout_days"),
    "Breakout": (
        "require_trend_template",
        "sma200_rising_bars",
        "min_above_low",
        "max_below_high",
        "min_rs_rank",
        "base_bars",
        "max_base_depth",
        "max_last_contraction",
        "vol_mult",
        "vol_window",
        "max_extension",
        "require_rs_high",
    ),
    "Range breakout": (
        "range_bars",
        "max_range_height",
        "min_touches",
        "touch_tolerance",
        "stop_atr_mult",
    ),
    "Oversold rebound": ("min_correction", "band_tolerance", "trigger_window", "stop_lookback"),
    "Exits": (
        "partial_fraction",
        "breakeven_at_1r",
        "trail_ema",
        "time_stop_bars",
        "max_hold_bars",
    ),
    "Ranking": ("sector_priority", "insider_priority", "insider_days"),
    "Sizing": ("risk_per_trade", "max_position_weight", "max_positions"),
}
_GROUP_OF = {name: group for group, names in _GROUPS.items() for name in names}


def _units(unit: ParamUnit, *names: str) -> dict[str, ParamUnit]:
    return dict.fromkeys(names, unit)


#: How each value reads: fractions as percents, multiples with an x, and the
#: unit of a count. The rest are plain numbers.
_UNIT_OF: dict[str, ParamUnit] = {
    **_units(
        "fraction",
        "min_above_low",
        "max_below_high",
        "max_base_depth",
        "max_last_contraction",
        "max_extension",
        "max_range_height",
        "touch_tolerance",
        "min_correction",
        "band_tolerance",
        "partial_fraction",
        "breadth_low",
        "breadth_high",
        "risk_per_trade",
        "max_position_weight",
    ),
    **_units("times", "vol_mult", "stop_atr_mult"),
    **_units(
        "sessions",
        "sma200_rising_bars",
        "base_bars",
        "vol_window",
        "range_bars",
        "trigger_window",
        "stop_lookback",
        "earnings_blackout_days",
        "time_stop_bars",
        "max_hold_bars",
    ),
    **_units("days", "trail_ema", "insider_days"),
}
_TEMPLATE_KEYS = (
    "price_above_sma150_sma200",
    "sma150_above_sma200",
    "sma200_rising",
    "sma50_above_sma150_sma200",
    "price_above_sma50",
    "above_52w_low",
    "near_52w_high",
)


# ---- values ------------------------------------------------------------------------


def warm_bars(sma200_rising_bars: int) -> int:
    """Bars a trigger needs behind it: the 52 week window, or the 200 day
    SMA ``sma200_rising_bars`` bars back when that reaches further."""
    return max(WARM_BARS, _SMA200 + int(sma200_rising_bars))


@dataclass(frozen=True)
class Entry:
    """A raw entry trigger on a completed bar, from bars only. ``pivot`` is
    the breakout level (NaN for a rebound). ``alternates`` are the other
    branches the same bar triggered, in priority order."""

    branch: Branch
    entry: float
    stop: float
    target: float
    pivot: float
    alternates: tuple[Entry, ...] = field(default=(), compare=False, repr=False)

    @property
    def risk(self) -> float:
        return self.entry - self.stop

    @property
    def reward_risk(self) -> float:
        risk = self.risk
        return (self.target - self.entry) / risk if risk > 0 else -math.inf


@dataclass(frozen=True)
class Position:
    """A replayed position: the entry it came from and its running state."""

    branch: Branch
    bar: int
    entry: float
    risk: float
    stop: float
    target: float
    pivot: float
    partial_taken: bool = False
    up_1r: bool = False


@dataclass(frozen=True)
class TickerState:
    """What the replay did on the last bar. ``position`` is the open
    position (for ``exit``, the one just closed), ``reason`` the exit rule."""

    action: Action
    position: Position | None = None
    bars_held: int = 0
    reason: str = ""

    @property
    def long(self) -> bool:
        return self.action in ("enter", "hold", "partial")


@dataclass(frozen=True)
class _TickerEval:
    state: TickerState
    rs_return: float | None
    settled: bool


@dataclass(frozen=True)
class _Evaluation:
    at: datetime
    states: dict[str, TickerState]
    scores: dict[str, float]
    #: Today's admitted entries and their regime risk multiplier.
    entries: dict[str, tuple[Entry, float]]


def position_shares(
    equity: float,
    risk_per_trade: float,
    multiplier: float,
    risk_per_share: float,
    price: float,
    max_weight: float,
) -> int:
    """Whole shares risking ``equity * risk_per_trade * multiplier`` over a
    per-share risk of ``risk_per_share``, capped at ``max_weight`` of
    equity. 0 when any input rules a buy out."""
    values = (equity, risk_per_trade, multiplier, risk_per_share, price, max_weight)
    if not all(math.isfinite(v) for v in values):
        return 0
    if equity <= 0 or multiplier <= 0 or risk_per_share <= 0 or price <= 0:
        return 0
    by_risk = math.floor(equity * risk_per_trade * multiplier / risk_per_share)
    by_weight = math.floor(equity * max_weight / price)
    return max(0, min(by_risk, by_weight))


#: The area of each playbook context module's settings, by the module's
#: params function, for the lab's trials view.
_CONTEXT_AREAS: tuple[tuple[str, str, str], ...] = (
    ("_swing_market", "market_params", "Market"),
    ("_swing_sectors", "sector_params", "Sectors"),
    ("_swing_strength", "strength_params", "Ranking"),
    ("_swing_universe", "universe_params", "Universe"),
    ("_swing_fundamentals", "fundamentals_params", "Fundamentals"),
    ("_swing_ownership", "ownership_params", "Ranking"),
    ("_swing_events", "events_params", "Earnings"),
    ("_swing_sizing", "sizing_params", "Sizing"),
    ("_swing_portfolio", "portfolio_params", "Sizing"),
    ("_swing_rank", "rank_params", "Ranking"),
    ("_swing_evidence", "evidence_params", "Ranking"),
    ("_swing_minervini", "minervini_params", "Ranking"),
)
#: Playbook settings that are fractions, shown as percents.
_LANE_FRACTIONS = frozenset(
    {
        "max_entry_pct",
        "retest_band",
        "flag_thrust_min",
        "flag_thrust_max",
        "flag_min_atr_pct",
        "first_pullback_band",
        "ramp_step",
        "max_trade_risk",
        "liquidity_cap",
        "monthly_risk_cap",
    }
)


def _lane_areas() -> dict[str, str]:
    """The area of every playbook setting: shared discipline under Entry,
    exits under Exits, each setup's under Setups, and the context modules'
    by :data:`_CONTEXT_AREAS`."""
    import importlib

    from stonks.strategies.examples._swing_setups import (
        EXIT_PARAMS,
        SHARED_PARAMS,
        setup_classes,
    )

    out: dict[str, str] = {}
    out.update(dict.fromkeys((s.name for s in SHARED_PARAMS), "Entry"))
    out.update(dict.fromkeys((s.name for s in EXIT_PARAMS), "Exits"))
    for cls in setup_classes():
        out.update(dict.fromkeys((s.name for s in cls.params()), "Setups"))
    package = "stonks.strategies.examples"
    for module, func, area in _CONTEXT_AREAS:
        params = getattr(importlib.import_module(f"{package}.{module}"), func)()
        out.update(dict.fromkeys((s.name for s in params), area))
    return out


def _lane_params() -> list[ParameterSpec]:
    """The parameters the playbook engine's setups and context declare
    (``_swing_setups.setup_params``, ``_swing_context.context_params``),
    each with its area and unit for the lab's trials view."""
    from stonks.strategies.examples._swing_context import context_params
    from stonks.strategies.examples._swing_setups import setup_params

    areas = _lane_areas()
    out: list[ParameterSpec] = []
    for spec in (*setup_params(), *context_params()):
        unit = spec.unit or ("fraction" if spec.name in _LANE_FRACTIONS else None)
        out.append(replace(spec, group=spec.group or areas.get(spec.name), unit=unit))
    return out


def _tuned(spec: ParameterSpec) -> ParameterSpec:
    """``spec`` tunable only when it is one of the :data:`_TUNED` names."""
    tunable = spec.name in _TUNED
    return spec if spec.tunable == tunable else replace(spec, tunable=tunable)


def _parse_setups(spec: str) -> tuple[Branch, ...]:
    names = parse_universe(spec)
    unknown = [n for n in names if n not in BRANCHES]
    if unknown:
        raise ValueError(f"setups has unknown branches {unknown}; choose from {BRANCHES}")
    return tuple(b for b in BRANCHES if b in names)


def _col(bars: pd.DataFrame, name: str) -> pd.Series:
    """Column ``name`` of ``bars`` as floats."""
    return pd.Series(bars[name], index=bars.index, dtype=float)


def _finite(*values: float) -> bool:
    return all(math.isfinite(v) for v in values)


_COLUMNS = ("close", "high", "low", "volume")
#: An index series as arrays: bar stamps and closes.
_IndexCloses = tuple[np.ndarray, np.ndarray]


@dataclass(frozen=True)
class _Window:
    """One ticker's bars as float arrays, oldest first, with their stamps."""

    stamps: np.ndarray
    close: np.ndarray
    high: np.ndarray
    low: np.ndarray
    volume: np.ndarray

    def __len__(self) -> int:
        return len(self.close)

    @classmethod
    def of(cls, bars: pd.DataFrame) -> _Window:
        return cls(
            pd.DatetimeIndex(bars.index).to_numpy(dtype="datetime64[ns]"),
            *(_col(bars, name).to_numpy() for name in _COLUMNS),
        )


@dataclass(frozen=True)
class _Indicators:
    """The indicator series of one window (see ``InvestmentsSwing._indicators``)."""

    #: Mean of the ``vol_window`` volumes before each bar.
    vmean: np.ndarray
    #: Highest high of the ``base_bars`` and the ``range_bars`` before each
    #: bar, lowest low of the ``range_bars`` before it.
    pivot: np.ndarray
    upper: np.ndarray
    lower: np.ndarray
    #: ATR(14), simple mean of the true range.
    atr: np.ndarray
    #: KDJ J, the 20 bar Bollinger middle band and the 60 bar high.
    j: np.ndarray
    middle: np.ndarray
    high60: np.ndarray
    #: The trailing EMA of the exits.
    ema: np.ndarray


def _kdj_columns(
    high: np.ndarray, low: np.ndarray, close: np.ndarray, n: int, m1: int = 3, m2: int = 3
) -> tuple[np.ndarray, np.ndarray]:
    """:func:`stonks.features.swing.kdj_arrays` on every column of ``(bars,
    names)`` arrays at once: the same float steps per element, so each
    column equals the one-name result bit for bit."""
    hh = pd.DataFrame(high).rolling(n, min_periods=n).max().to_numpy(dtype=float)
    ll = pd.DataFrame(low).rolling(n, min_periods=n).min().to_numpy(dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        valid = ~(np.isnan(hh) | np.isnan(ll) | np.isnan(close))
        span = hh - ll
        moves = valid & (span > 0)
        # the elementwise steps of kdj_arrays, hoisted out of the recursion
        rsv_part = (close - ll) / span * 100.0 / m1
    k_keep, d_keep = 1 - 1 / m1, 1 - 1 / m2
    k_out = np.empty(close.shape)
    d_out = np.empty(close.shape)
    k_prev = np.full(close.shape[1], 50.0)
    d_prev = np.full(close.shape[1], 50.0)
    for i in range(close.shape[0]):
        k_prev = np.where(moves[i], k_keep * k_prev + rsv_part[i], k_prev)
        d_prev = np.where(moves[i], d_keep * d_prev + k_prev / m2, d_prev)
        k_out[i] = k_prev
        d_out[i] = d_prev
    k_out[~valid] = np.nan
    d_out[~valid] = np.nan
    return k_out, d_out


def _index_history(cache: Any, index: str, cutoff: datetime) -> _IndexCloses:
    """Every index close complete at ``cutoff``, adjusted as of it."""
    stamps, cols = cache.last_n_arrays(index, Interval.DAY_1, cutoff, sys.maxsize, ("close",))
    return stamps, cols["close"]


def _index_from(history: _IndexCloses, since: np.datetime64) -> _IndexCloses | None:
    stamps, closes = history
    if len(stamps) == 0:
        return None
    lo = int(np.searchsorted(stamps, np.datetime64(since).astype(stamps.dtype), side="left"))
    if lo >= len(stamps):
        return None
    return stamps[lo:], closes[lo:]


_FLAT = TickerState("flat")


@dataclass
class _DayMemo:
    """A memo that keeps what the last decision used: ``turn`` starts a new
    decision, and entries the previous one never read are dropped."""

    current: dict[bytes, Any] = field(default_factory=dict)
    previous: dict[bytes, Any] = field(default_factory=dict)
    day: Any = None

    def turn(self, day: Any) -> None:
        if day != self.day:
            self.previous, self.current, self.day = self.current, {}, day


# ---- the strategy ------------------------------------------------------------------


class InvestmentsSwing(PlaybookEngine, BaseStrategy):
    id = "investments_swing"
    title = "Swing framework"
    summary = (
        "Buys base breakouts, range breakouts and oversold rebounds with a planned stop and "
        "target, sized by risk and by the market's mood."
    )
    hypothesis = (
        "Leading stocks that break out of a tight base or range on heavy volume "
        "keep moving as institutions add to them, and sharp sell-offs inside "
        "healthy stocks snap back once selling dries up (Minervini, Market "
        "Strength). A planned stop, a target at least twice the risk and less "
        "risk in weak markets keep losers small. Fails in choppy markets where "
        "breakouts fail and rebounds keep falling, and costs and gaps eat the "
        "edge; none of these rules has a verified edge after costs."
    )
    alpha_family = "trend"
    premise = "trend"
    label_horizon_bars = 60
    required_history_bars = WARM_BARS
    data_tables: ClassVar[tuple[str, ...]] = (
        "earnings_calendar",
        "insider_transactions",
        "instrument_sector_versions",
    )
    applicable_asset_classes: ClassVar[tuple[AssetClass, ...]] = ("equity",)

    #: Tests only: run this engine whatever the parameters say.
    _force_engine: ClassVar[Literal["classic", "playbook"] | None] = None

    def __init__(self, params: Any) -> None:
        raw = dict(params)
        # design 3.1 and 3.3: the preset fills what the set leaves out, an
        # explicit value always wins, and a complete pre-extension set
        # keeps its old meaning (classic)
        preset = migrate_preset(raw)
        super().__init__(apply_preset(raw, preset, self.parameter_spec()))
        self._engine = self._choose_engine()
        if self._engine == "classic":
            self._setups = _parse_setups(str(self.params["setups"]))
        else:
            self._setups = ()
            self._playbook_init()
        self._warm = warm_bars(int(self.params["sma200_rising_bars"]))
        self._index = str(self.params["index_ticker"])
        self._bar_caches = LakeBarCaches()
        self._memo = CrossSectionMemo()
        self._context: weakref.WeakKeyDictionary[Any, dict[tuple[Any, ...], Any]] = (
            weakref.WeakKeyDictionary()
        )
        #: One shared tuple per distinct universe in the context keys, so
        #: 4096 keys do not each hold a copy of a large universe.
        self._universes: dict[tuple[Any, ...], tuple[Any, ...]] = {}
        self._last: _Evaluation | None = None
        self._warned_index = False
        #: Breakout setups by their bars' values (see ``_breakout_setup``).
        self._setup_memo = _DayMemo()
        #: The index history of the last decision: ``(cache, cutoff, closes)``.
        self._index_memo: tuple[weakref.ref[Any], datetime, _IndexCloses] | None = None

    def _choose_engine(self) -> Literal["classic", "playbook"]:
        """``classic`` (today's code path, unchanged) when every parameter
        the extension added holds its classic value and only the three old
        setups run; else ``playbook`` (design 3.4)."""
        if self._force_engine is not None:
            return self._force_engine
        if all(self.params.get(k) == v for k, v in new_switch_classic().items()) and set(
            parse_universe(str(self.params["setups"]))
        ) <= set(BRANCHES):
            return "classic"
        return "playbook"

    def param_metadata(self) -> dict[str, int]:
        return {
            "label_horizon_bars": int(self.params["max_hold_bars"]),
            "required_history_bars": warm_bars(int(self.params["sma200_rising_bars"])),
        }

    @classmethod
    def parameter_spec(cls):
        def p(name, kind, default, bounds, description, tunable=True):
            tunable = tunable and name in _TUNED
            return ParameterSpec(
                name,
                kind,
                default,
                bounds,
                tunable,
                description,
                group=_GROUP_OF[name],
                unit=_UNIT_OF.get(name),
            )

        return [
            p(
                "setups",
                "categorical",
                "",
                None,
                "Comma list of the setups to run (docs/strategies/investments-swing.md); "
                "empty runs the preset's: five setups under playbook, "
                "breakout,range_breakout,oversold_rebound under classic.",
                tunable=False,
            ),
            p(
                "universe",
                "categorical",
                "",
                None,
                "Comma-separated tickers ranked together; empty = the lake's.",
                tunable=False,
            ),
            p(
                "index_ticker",
                "categorical",
                "SPY.US",
                None,
                "Index for the RS line and the market regime; empty disables both.",
                tunable=False,
            ),
            p(
                "vix_ticker",
                "categorical",
                "VIX.INDX",
                None,
                "Volatility index that halves risk above vix_stress; empty disables it.",
                tunable=False,
            ),
            # breakout
            p("require_trend_template", "bool", True, None, "Breakouts need the Trend Template."),
            p("sma200_rising_bars", "int", 21, (10, 63), "Bars the 200 day average must rise."),
            p("min_above_low", "float", 0.25, (0.1, 0.5), "Least rise above the 52 week low."),
            p("max_below_high", "float", 0.25, (0.05, 0.5), "Most drop below the 52 week high."),
            p("min_rs_rank", "float", 70.0, (0.0, 95.0), "Least RS rank (0 to 100)."),
            p("base_bars", "int", 35, (15, 65), "Sessions in the base before the signal."),
            p("max_base_depth", "float", 0.35, (0.1, 0.5), "Deepest base from its pivot."),
            p(
                "max_last_contraction",
                "float",
                0.08,
                (0.03, 0.15),
                "Deepest last third of the base.",
            ),
            p("vol_mult", "float", 1.5, (1.0, 3.0), "Signal volume over its recent mean."),
            p("vol_window", "int", 20, (10, 50), "Sessions in the volume mean."),
            p(
                "max_extension",
                "float",
                0.05,
                (0.01, 0.1),
                "Highest close above the pivot or range top.",
            ),
            p(
                "require_rs_high",
                "bool",
                False,
                None,
                "Breakouts need the RS line at its high; off, the high only ranks "
                "(R-41-1). The classic preset turns it on.",
            ),
            # range breakout
            p("range_bars", "int", 20, (10, 60), "Sessions in the range."),
            p("max_range_height", "float", 0.15, (0.05, 0.3), "Tallest range over its bottom."),
            p("min_touches", "int", 2, (1, 5), "Sessions touching each boundary."),
            p("touch_tolerance", "float", 0.02, (0.005, 0.05), "How near a touch must come."),
            p("stop_atr_mult", "float", 1.5, (0.5, 3.0), "Range stop in ATRs under the top."),
            # oversold rebound
            p("min_correction", "float", 0.10, (0.05, 0.3), "Least drop from the 60 day high."),
            p(
                "band_tolerance",
                "float",
                0.0,
                (0.0, 0.05),
                "How far over the middle band the rebound gate may close (R-4128-4); "
                "the classic preset uses 0.01.",
            ),
            p("trigger_window", "int", 3, (1, 10), "Sessions after the gate bar to trigger."),
            p("stop_lookback", "int", 5, (2, 20), "Sessions whose lowest low is the stop."),
            # entry discipline
            p("min_rr", "float", 2.0, (1.0, 5.0), "Least reward over risk to enter."),
            p(
                "earnings_blackout_days",
                "int",
                3,
                (0, 10),
                "No entry with earnings this many sessions ahead; 0 disables it.",
            ),
            # exits
            p("partial_fraction", "float", 0.5, (0.25, 0.75), "Share sold at the target."),
            p("breakeven_at_1r", "bool", False, None, "Move the stop to entry once up 1R."),
            p("trail_ema", "int", 21, (10, 50), "Days in the trailing average."),
            p("time_stop_bars", "int", 10, (5, 30), "Sessions before a flat trade is closed."),
            p("max_hold_bars", "int", 60, (20, 120), "Longest hold in sessions."),
            # regime
            p("breadth_low", "float", 0.40, (0.2, 0.5), "Breadth under this is a correction."),
            p("breadth_high", "float", 0.60, (0.5, 0.8), "Breadth at least this is an uptrend."),
            p("vix_stress", "float", 30.0, (20.0, 50.0), "VIX close that halves risk."),
            # ranking
            p("sector_priority", "float", 0.25, (0.0, 1.0), "Score bonus in a top 3 sector."),
            p("insider_priority", "float", 0.25, (0.0, 1.0), "Score bonus after insider buys."),
            p("insider_days", "int", 90, (30, 180), "Days of insider purchases that count."),
            # sizing
            p("risk_per_trade", "float", 0.01, (0.0025, 0.03), "Equity risked per trade."),
            p("max_position_weight", "float", 0.20, (0.05, 0.5), "Largest position weight."),
            p("max_positions", "int", 8, (1, 20), "Most open positions."),
            *(_tuned(spec) for spec in _lane_params()),
            ParameterSpec(
                "rule_preset",
                "categorical",
                "playbook",
                list(RULE_PRESETS),
                False,
                "playbook runs every playbook rule; classic switches the full playbook "
                "rules off and behaves as before the extension.",
                group="Setups",
            ),
        ]

    # ---- entries from bars ---------------------------------------------------------

    def scan_entries(self, bars: pd.DataFrame, index_close: pd.Series | None) -> list[Entry | None]:
        """The entry trigger of each bar (``None`` when none passes
        ``min_rr``). ``bars`` holds ``close``, ``high``, ``low`` and
        ``volume``; its index matches ``index_close`` for the RS line. Bars
        with fewer than :func:`warm_bars` bars behind them never trigger. A
        bar that triggers several branches gets the first, with the others
        as its ``alternates``."""
        window = _Window.of(bars)
        index = None
        if index_close is not None:
            index = (
                pd.DatetimeIndex(index_close.index).to_numpy(dtype="datetime64[ns]"),
                index_close.to_numpy(dtype=float),
            )
        return self._scan(window, index, self._indicators([window])[0])

    def _indicators(self, windows: Sequence[_Window]) -> list[_Indicators]:
        """The indicator series of each window, computed for all windows of
        one length at once: column ``k`` of a frame gets exactly the values
        the same pandas call gives on window ``k`` alone (rolling means and
        EWMs run per column), and the KDJ recursion runs on every column with
        the same float steps, so a name's values do not depend on the names
        evaluated with it. A cross section reads hundreds of names a day; one
        call per indicator instead of one per name and indicator."""
        out: list[_Indicators | None] = [None] * len(windows)
        groups: dict[int, list[int]] = {}
        for k, w in enumerate(windows):
            groups.setdefault(len(w), []).append(k)
        p = self.params
        for keys in groups.values():
            close = pd.DataFrame(np.column_stack([windows[k].close for k in keys]))
            high = pd.DataFrame(np.column_stack([windows[k].high for k in keys]))
            low = pd.DataFrame(np.column_stack([windows[k].low for k in keys]))
            volume = pd.DataFrame(np.column_stack([windows[k].volume for k in keys]))
            prev_high, prev_low = high.shift(1), low.shift(1)
            # the true range as features.indicators.atr: NaN on the first bar
            prev_close = close.shift(1).to_numpy()
            h, lo = high.to_numpy(), low.to_numpy()
            true_range = np.stack(
                [h - lo, np.abs(h - prev_close), np.abs(lo - prev_close)], axis=0
            ).max(axis=0)
            k_line, d_line = _kdj_columns(h, lo, close.to_numpy(), _KDJ_N)
            columns = {
                "vmean": volume.shift(1).rolling(int(p["vol_window"])).mean(),
                "pivot": prev_high.rolling(int(p["base_bars"])).max(),
                "upper": prev_high.rolling(int(p["range_bars"])).max(),
                "lower": prev_low.rolling(int(p["range_bars"])).min(),
                "atr": pd.DataFrame(true_range).rolling(_ATR_BARS).mean(),
                "middle": close.rolling(_BAND_N, min_periods=_BAND_N).mean(),
                "high60": high.rolling(_CORRECTION_BARS).max(),
                "ema": close.ewm(span=int(p["trail_ema"]), adjust=False).mean(),
            }
            values = {name: frame.to_numpy(dtype=float) for name, frame in columns.items()}
            j_line = 3 * k_line - 2 * d_line
            for col, k in enumerate(keys):
                out[k] = _Indicators(
                    j=j_line[:, col].copy(), **{n: v[:, col].copy() for n, v in values.items()}
                )
        return [ind for ind in out if ind is not None]

    def _scan(self, w: _Window, index: _IndexCloses | None, ind: _Indicators) -> list[Entry | None]:
        n = len(w)
        out: list[Entry | None] = [None] * n
        if n < self._warm:
            return out
        p = self.params
        c = w.close
        with np.errstate(divide="ignore", invalid="ignore"):
            vol_mult = w.volume / ind.vmean
        candidates: dict[int, list[Entry]] = {}
        min_rr = float(p["min_rr"])

        def add(i: int, entry: Entry | None) -> None:
            if entry is not None and entry.reward_risk >= min_rr:
                candidates.setdefault(i, []).append(entry)

        first = self._warm - 1
        ext = float(p["max_extension"])
        if "breakout" in self._setups:
            pivot = ind.pivot
            hits = (c > pivot) & (c <= pivot * (1 + ext)) & (vol_mult >= float(p["vol_mult"]))
            for i in np.flatnonzero(hits):
                if i >= first:
                    add(int(i), self._breakout(w, int(i), index))
        if "range_breakout" in self._setups:
            upper, lower = ind.upper, ind.lower
            with np.errstate(invalid="ignore", divide="ignore"):
                tight = (upper - lower) / lower <= float(p["max_range_height"])
            hits = (
                (c > upper) & (c <= upper * (1 + ext)) & (vol_mult >= float(p["vol_mult"])) & tight
            )
            if hits[first:].any():
                atrs = ind.atr
                for i in np.flatnonzero(hits):
                    if i >= first:
                        add(int(i), self._range(w, int(i), float(atrs[i])))
        if "oversold_rebound" in self._setups:
            for i, entry in self._rebounds(w, ind, first):
                add(i, entry)
        for i, found in candidates.items():
            ordered = sorted(found, key=lambda e: BRANCHES.index(e.branch))
            out[i] = replace(ordered[0], alternates=tuple(ordered[1:]))
        return out

    def _breakout(self, w: _Window, t: int, index: _IndexCloses | None) -> Entry | None:
        p = self.params
        first = t - self._warm + 1
        entry = self._breakout_setup(w, t, first)
        # an empty index_ticker turns the RS line off; a named one without
        # data fails the check (spec: missing data fails)
        year = max(first, t + 1 - WARM_BARS)
        if (
            entry is None
            or not bool(p["require_rs_high"])
            or not self._index
            or self._rs_high(
                w.stamps[year : t + 1], w.close[year : t + 1], int(p["base_bars"]), index
            )
        ):
            return entry
        return None

    def _breakout_setup(self, w: _Window, t: int, first: int) -> Entry | None:
        """The breakout on bar ``t`` before the RS line check: the base and
        the Trend Template, from the bars ``first`` to ``t`` only.

        Memoized on those bars' exact values: a backtest asks again for the
        same bar on every later day while it stays in the window, and with
        unchanged bars (no new split or dividend behind them) the answer
        cannot change. Entries unused for a whole decision are dropped."""
        p = self.params
        base_bars = int(p["base_bars"])
        lo = max(0, t - max(base_bars, _DRY_UP_BARS))
        digest = hashlib.blake2b(digest_size=16)
        for values in (w.high[first : t + 1], w.low[first : t + 1], w.close[first : t + 1]):
            digest.update(values.tobytes())
        digest.update(w.volume[lo:t].tobytes())
        key = digest.digest()
        memo = self._setup_memo
        if key in memo.current:
            return memo.current[key]
        if key in memo.previous:
            found = memo.current[key] = memo.previous[key]
            return found
        base = detect_base(
            w.high[lo:t],
            w.low[lo:t],
            w.close[lo:t],
            w.volume[lo:t],
            base_bars=base_bars,
            max_base_depth=float(p["max_base_depth"]),
            max_last_contraction=float(p["max_last_contraction"]),
        )
        entry: Entry | None = None
        if base is not None and base.contracting and base.volume_dry:
            passed = True
            if bool(p["require_trend_template"]):
                result = trend_template(
                    pd.Series(w.close[first : t + 1]),
                    pd.Series(w.high[first : t + 1]),
                    pd.Series(w.low[first : t + 1]),
                    None,
                    min_above_low=float(p["min_above_low"]),
                    max_below_high=float(p["max_below_high"]),
                    sma200_rising_bars=int(p["sma200_rising_bars"]),
                )
                passed = all(result.checks[k] is True for k in _TEMPLATE_KEYS)
            close = float(w.close[t])
            if passed and _finite(close, base.pivot, base.low, base.last_contraction_low):
                entry = Entry(
                    branch="breakout",
                    entry=close,
                    stop=base.last_contraction_low,
                    target=base.pivot + (base.pivot - base.low),
                    pivot=base.pivot,
                )
        memo.current[key] = entry
        return entry

    @staticmethod
    def _rs_high(
        stamps: np.ndarray, close: np.ndarray, base_bars: int, index: _IndexCloses | None
    ) -> bool:
        """The RS line (:func:`rs_line`: the close over the index close on
        their common dates) has its 52 week high in the base or on the
        signal bar (the last ``base_bars + 1`` of the year's ``stamps``)."""
        if index is None or len(index[0]) == 0:
            return False
        index_stamps, index_close = index
        pos = np.searchsorted(index_stamps, stamps)
        at = np.minimum(pos, len(index_stamps) - 1)
        common = (pos < len(index_stamps)) & (index_stamps[at] == stamps)
        c = close[common]
        i = index_close[at[common]]
        with np.errstate(invalid="ignore"):
            keep = ~np.isnan(c) & ~np.isnan(i) & (i > 0)
        rs = c[keep] / i[keep]
        rs_stamps = stamps[common][keep]
        if len(rs) == 0 or rs_stamps[-1] != stamps[-1]:
            return False
        recent = rs[rs_stamps >= stamps[-base_bars - 1]]
        return bool(recent.max() >= rs.max())

    def _range(self, w: _Window, t: int, atr_now: float) -> Entry | None:
        p = self.params
        rb = int(p["range_bars"])
        rng = detect_range(
            w.high[t - rb : t],
            w.low[t - rb : t],
            range_bars=rb,
            max_range_height=float(p["max_range_height"]),
            min_touches=int(p["min_touches"]),
            touch_tolerance=float(p["touch_tolerance"]),
        )
        entry = float(w.close[t])
        if rng is None or not _finite(atr_now, entry):
            return None
        stop = max(rng.lower, rng.upper - float(p["stop_atr_mult"]) * atr_now)
        return Entry(
            branch="range_breakout",
            entry=entry,
            stop=stop,
            target=rng.upper + (rng.upper - rng.lower),
            pivot=rng.upper,
        )

    def _rebounds(self, w: _Window, ind: _Indicators, first: int) -> list[tuple[int, Entry]]:
        p = self.params
        c, h, lo = w.close, w.high, w.low
        j, middle, high60 = ind.j, ind.middle, ind.high60
        prev_j = np.concatenate([[np.nan], j[:-1]])
        with np.errstate(invalid="ignore"):
            gate = (
                (j < 0)
                & (j > prev_j)
                & (c <= middle * (1 + float(p["band_tolerance"])))
                & (c <= high60 * (1 - float(p["min_correction"])))
            )
        window = int(p["trigger_window"])
        lookback = int(p["stop_lookback"])
        out: list[tuple[int, Entry]] = []
        gates = np.flatnonzero(gate)
        if len(gates) == 0:
            return out
        cl, hl, ll = c.tolist(), h.tolist(), lo.tolist()
        for g in gates.tolist():
            for t in range(g + 1, min(g + window, len(cl) - 1) + 1):
                if not math.isfinite(cl[t]):
                    break
                if cl[t] > hl[g]:
                    if t >= first:
                        entry = self._rebound_entry(c, h, lo, middle, t, lookback)
                        if entry is not None:
                            out.append((t, entry))
                    break  # the first break of the gate bar's high only
                if cl[t] < ll[g]:
                    break  # cancelled
        # a later gate wins on a bar two gates trigger: keep the last per bar
        return list(dict(out).items())

    @staticmethod
    def _rebound_entry(
        c: np.ndarray, h: np.ndarray, lo: np.ndarray, middle: np.ndarray, t: int, lookback: int
    ) -> Entry | None:
        entry = float(c[t])
        stop = float(np.min(lo[t - lookback + 1 : t + 1]))
        mid = float(middle[t])
        if not _finite(entry, stop, mid):
            return None
        if entry >= mid * (1 - _NEAR_MIDDLE):
            target = float(np.max(h[t - _REBOUND_HIGH_BARS + 1 : t + 1]))
        else:
            target = mid
        if not math.isfinite(target):
            return None
        return Entry("oversold_rebound", entry=entry, stop=stop, target=target, pivot=math.nan)

    # ---- the replay ------------------------------------------------------------------

    def replay(
        self, bars: pd.DataFrame, entries: Sequence[Entry | None], start: int = 0
    ) -> TickerState:
        """Replay positions from flat at bar ``start`` to the last bar and
        return what happened on the last bar."""
        window = _Window.of(bars)
        return self._replay(window, self._indicators([window])[0], entries, start)

    def _replay(
        self, w: _Window, ind: _Indicators, entries: Sequence[Entry | None], start: int
    ) -> TickerState:
        c = w.close.tolist()
        v = w.volume.tolist()
        vm = ind.vmean.tolist()
        ema = ind.ema.tolist()
        state = _FLAT
        pos: Position | None = None
        for i in range(start, len(c)):
            if pos is not None:
                pos, state = self._manage(pos, i, c[i], v[i], vm[i], ema[i])
                continue
            entry = entries[i]
            if entry is None:
                state = _FLAT
                continue
            pos = Position(
                branch=entry.branch,
                bar=i,
                entry=entry.entry,
                risk=entry.risk,
                stop=entry.stop,
                target=entry.target,
                pivot=entry.pivot,
            )
            state = TickerState("enter", pos, 0)
        return state

    def _manage(
        self, pos: Position, i: int, c: float, v: float, vmean: float, ema: float
    ) -> tuple[Position | None, TickerState]:
        """One bar of a held position: the exits in the spec order."""
        p = self.params
        held = i - pos.bar
        max_hold = int(p["max_hold_bars"])

        def leave(reason: str) -> tuple[None, TickerState]:
            return None, TickerState("exit", pos, held, reason)

        if not math.isfinite(c):
            # no close, no price rule; the max hold still ends the trade
            return leave("max_hold") if held >= max_hold else (pos, TickerState("hold", pos, held))

        up_1r = pos.up_1r or bool(c >= pos.entry + pos.risk)
        stop = pos.stop
        if bool(p["breakeven_at_1r"]) and up_1r:
            stop = max(stop, pos.entry)
        if c < pos.stop:
            return leave("stop")
        if c >= pos.target and pos.branch == "oversold_rebound":
            return leave("target")
        if held >= max_hold:
            # before the partial: a position never outlives max_hold_bars,
            # which the settle point relies on
            return leave("max_hold")
        if c >= pos.target and not pos.partial_taken:
            moved = replace(pos, partial_taken=True, up_1r=up_1r, stop=stop)
            return moved, TickerState("partial", moved, held)
        trailing = pos.partial_taken or (pos.branch in _PIVOT_BRANCHES and up_1r)
        if trailing and math.isfinite(ema) and c < ema:
            return leave("trail")
        if (
            pos.branch in _PIVOT_BRANCHES
            and c < pos.pivot
            and math.isfinite(vmean)
            and math.isfinite(v)
            and v > vmean
        ):
            return leave("failed_breakout")
        if held >= int(p["time_stop_bars"]) and c <= pos.entry:
            return leave("time_stop")
        if up_1r != pos.up_1r or stop != pos.stop:
            pos = replace(pos, up_1r=up_1r, stop=stop)
        return pos, TickerState("hold", pos, held)

    @staticmethod
    def _settle_point(triggers: np.ndarray, max_hold: int, warm: int = WARM_BARS) -> int | None:
        """The latest bar ``s`` before the last after which the ticker is
        flat whatever came before: no trigger in the ``max_hold`` bars up
        to ``s``, all of them past the warm-up of ``warm`` bars."""
        n = len(triggers)
        counts = np.convolve(triggers.astype(int), np.ones(max_hold, dtype=int))[:n]
        lo = warm - 1 + max_hold - 1
        for s in range(n - 2, lo - 1, -1):
            if counts[s] == 0:
                return s
        return None

    # ---- lake reads --------------------------------------------------------------------

    def _ticker_state(
        self,
        ticker: str,
        as_of: Any,
        lake: Any,
        *,
        first_n: int | None = None,
        universe: Sequence[str] | None = None,
    ) -> _TickerEval | None:
        """The replayed state of ``ticker`` at ``as_of``; ``None`` when the
        name is stale or has too little history. ``universe`` (default the
        strategy's) is the cross section for a bar that triggers two
        branches."""
        if lake is None:
            return None
        return self._ticker_states([ticker], as_of, lake, first_n=first_n, universe=universe).get(
            ticker
        )

    def _ticker_states(
        self,
        tickers: Sequence[str],
        as_of: Any,
        lake: Any,
        *,
        first_n: int | None = None,
        universe: Sequence[str] | None = None,
    ) -> dict[str, _TickerEval]:
        """:meth:`_ticker_state` of each of ``tickers`` (in their order,
        leaving out the ``None`` ones), the indicators computed for all of
        them at once. A name whose window holds no settle point is read
        again with twice the bars, on its own."""
        if lake is None:
            return {}
        _, cutoff = session_cutoff(as_of)
        cache = self._bar_caches.for_lake(lake)
        self._setup_memo.turn(cutoff)
        max_hold = int(self.params["max_hold_bars"])
        n = first_n or self._warm + _FIRST_HOLDS * max_hold
        windows: dict[str, _Window] = {}
        for ticker in tickers:
            if not is_fresh(cache, ticker, cutoff):
                continue
            stamps, cols = cache.last_n_arrays(ticker, Interval.DAY_1, cutoff, n, _COLUMNS)
            if len(stamps) >= self._warm:
                windows[ticker] = _Window(
                    stamps, cols["close"], cols["high"], cols["low"], cols["volume"]
                )
        out: dict[str, _TickerEval] = {}
        indicators = self._indicators(list(windows.values()))
        for (ticker, w), ind in zip(windows.items(), indicators, strict=True):
            ev = self._evaluate_window(ticker, w, ind, n, cache, cutoff, as_of, lake, universe)
            if ev is None:  # no settle point in n bars: read twice as many
                ev = self._ticker_state(ticker, as_of, lake, first_n=2 * n, universe=universe)
            if ev is not None:
                out[ticker] = ev
        return out

    def _evaluate_window(
        self,
        ticker: str,
        w: _Window,
        ind: _Indicators,
        n: int,
        cache: Any,
        cutoff: datetime,
        as_of: Any,
        lake: Any,
        universe: Sequence[str] | None,
    ) -> _TickerEval | None:
        """The state on the last bar of ``w`` (``n`` bars asked for), or
        ``None`` when a full window holds no settle point."""
        index = None
        if self._index:
            index = self._index_since(cache, cutoff, w.stamps[0])
            if index is None and not self._warned_index:
                self._warned_index = True
                _log.warning("investments_swing.index_unavailable", index=self._index)
        entries = self._scan(w, index, ind)
        triggers = np.array([e is not None for e in entries])
        settle = self._settle_point(triggers, int(self.params["max_hold_bars"]), self._warm)
        if settle is None and len(w) >= n:
            return None
        start = settle + 1 if settle is not None else self._warm - 1
        if any(e is not None and e.alternates for e in entries[start:]):
            names = list(universe) if universe is not None else self._universe(lake)
            entries = self._resolve(
                entries, pd.DatetimeIndex(w.stamps), start, ticker, as_of, lake, names
            )
        state = self._replay(w, ind, entries, start)
        return _TickerEval(state, ibd_weighted_return(w.close), settle is not None)

    def _index_since(
        self, cache: Any, cutoff: datetime, since: np.datetime64
    ) -> _IndexCloses | None:
        """:meth:`_index_close` as arrays, the index read once per decision
        (every name on the day asks for it)."""
        memo = self._index_memo
        if memo is not None and memo[0]() is cache and memo[1] == cutoff:
            history = memo[2]
        else:
            history = _index_history(cache, self._index, cutoff)
            try:
                self._index_memo = (weakref.ref(cache), cutoff, history)
            except TypeError:  # a cache that can't be weakly referenced
                self._index_memo = None
        return _index_from(history, since)

    @staticmethod
    def _index_close(
        cache: Any, index: str, cutoff: datetime, since: pd.Timestamp
    ) -> pd.Series | None:
        """The index closes complete at ``cutoff`` from ``since`` on: by
        date, so the RS line's window does not depend on how many bars the
        ticker has (gaps, halts)."""
        got = _index_from(_index_history(cache, index, cutoff), np.datetime64(since))
        if got is None:
            return None
        return pd.Series(got[1], index=pd.DatetimeIndex(got[0]))

    def data_tickers(self) -> tuple[str, ...]:
        base = context_tickers(str(self.params["index_ticker"]), str(self.params["vix_ticker"]))
        if self._engine == "classic":
            return base
        from stonks.strategies.examples._swing_context import playbook_context_tickers

        return tuple(dict.fromkeys((*base, *playbook_context_tickers(self.params))))

    def _universe(self, lake: Any) -> list[str]:
        explicit = parse_universe(str(self.params["universe"]))
        if explicit:
            return explicit
        skip = set(self.data_tickers())
        return self._memo.universe(
            lake,
            lambda: [
                t for t in lake_universe(lake, self.applicable_asset_classes) if t not in skip
            ],
        )

    # ---- the context of a day -----------------------------------------------------------

    def _memoized(self, lake: Any, key: tuple[Any, ...], compute: Callable[[], Any]) -> Any:
        """``compute()`` once per run and ``key``. Keyed by the run's
        session (:func:`memo_scope`), not the day's view: a context value
        of a day reads only bars up to that day, which every later view of
        the run shows the same, so ``_resolve`` does not recompute a past
        day's ranks and regime on every new day."""
        try:
            slot = self._context.setdefault(memo_scope(lake), {})
        except TypeError:  # a lake that can't be weakly referenced
            return compute()
        if key not in slot:
            key = tuple(self._interned(k) if isinstance(k, tuple) else k for k in key)
            while len(slot) >= _CONTEXT_MEMO:
                del slot[next(iter(slot))]
            slot[key] = compute()
        return slot[key]

    def _interned(self, universe: tuple[Any, ...]) -> tuple[Any, ...]:
        """The shared copy of ``universe`` (the 2026-12-08 memory incident:
        each context key held its own copy of a whole-lake universe)."""
        shared = self._universes.get(universe)
        if shared is None:
            if len(self._universes) >= _INTERNED_UNIVERSES:
                self._universes.clear()
            shared = self._universes[universe] = universe
        return shared

    def _ranks_at(self, lake: Any, universe: Sequence[str], as_of: Any) -> dict[str, float]:
        """RS ranks (0 to 100) of the universe at a decision on ``as_of``,
        from the last :data:`_RS_BARS` closes of each fresh name."""
        at = as_datetime(as_of)

        def compute() -> dict[str, float]:
            _, cutoff = session_cutoff(at)
            cache = self._bar_caches.for_lake(lake)
            values: dict[str, float] = {}
            for t in dict.fromkeys(universe):
                if not is_fresh(cache, t, cutoff):
                    continue
                closes = cache.last_n_closes(t, Interval.DAY_1, cutoff, _RS_BARS)
                value = ibd_weighted_return(np.asarray(closes, dtype=float))
                if value is not None:
                    values[t] = value
            return percentile_ranks(values)

        return self._memoized(lake, ("ranks", at, tuple(universe)), compute)

    def _regime_at(self, lake: Any, universe: Sequence[str], as_of: Any) -> Regime:
        p = self.params
        at = as_datetime(as_of)
        return self._memoized(
            lake,
            ("regime", at, tuple(universe)),
            lambda: market_regime(
                lake,
                at,
                list(universe),
                index_ticker=self._index,
                vix_ticker=str(p["vix_ticker"]),
                breadth_low=float(p["breadth_low"]),
                breadth_high=float(p["breadth_high"]),
                vix_stress=float(p["vix_stress"]),
                bar_caches=self._bar_caches,
            ),
        )

    def _gate(self, ticker: str, entry: Entry, ranks: Mapping[str, float], regime: Regime) -> float:
        """The risk multiplier of ``entry`` on a day with ``ranks`` and
        ``regime``; 0 when the RS rank or the regime blocks it."""
        p = self.params
        if (
            entry.branch == "breakout"
            and bool(p["require_trend_template"])
            and ranks.get(ticker, -1.0) < float(p["min_rs_rank"])
        ):
            return 0.0
        mult = regime.rebound_mult if entry.branch == "oversold_rebound" else regime.breakout_mult
        return max(mult, 0.0)

    def _resolve(
        self,
        entries: list[Entry | None],
        stamps: pd.DatetimeIndex,
        start: int,
        ticker: str,
        as_of: Any,
        lake: Any,
        universe: Sequence[str],
    ) -> list[Entry | None]:
        """Each bar from ``start`` with several branches keeps the first
        that its day's RS rank and regime let through (else the first)."""
        out = list(entries)
        last = len(entries) - 1
        for i in range(start, len(entries)):
            entry = entries[i]
            if entry is None or not entry.alternates:
                continue
            day = as_of if i == last else stamps[i].to_pydatetime()
            ranks = self._ranks_at(lake, universe, day)
            regime = self._regime_at(lake, universe, day)
            for option in (entry, *entry.alternates):
                if self._gate(ticker, option, ranks, regime) > 0:
                    out[i] = replace(option, alternates=())
                    break
        return out

    # ---- the cross section ---------------------------------------------------------------

    def _evaluate(self, tickers: Sequence[str], as_of: Any, lake: Any) -> _Evaluation:
        at = as_datetime(as_of)
        universe = list(dict.fromkeys(tickers))
        evals = self._ticker_states(universe, as_of, lake, universe=universe)
        ranks = self._ranks_at(lake, universe, as_of)
        states = {t: e.state for t, e in evals.items()}
        entering = [t for t, s in states.items() if s.action == "enter"]
        admitted = self._admit(entering, states, ranks, universe, as_of, lake)
        bonus = self._bonuses(list(admitted), as_of, lake)
        scores: dict[str, float] = {}
        for t, s in states.items():
            if s.action in ("hold", "partial") or t in admitted:
                score = ranks.get(t, 0.0) / 100.0 + bonus.get(t, 0.0)
                scores[t] = max(score, _EPS_SCORE)
        return _Evaluation(at=at, states=states, scores=scores, entries=admitted)

    def _admit(
        self,
        entering: list[str],
        states: Mapping[str, TickerState],
        ranks: Mapping[str, float],
        universe: Sequence[str],
        as_of: Any,
        lake: Any,
    ) -> dict[str, tuple[Entry, float]]:
        """Today's triggers that pass the RS rank, the earnings blackout and
        the regime, each with its risk multiplier."""
        if not entering:
            return {}
        regime = self._regime_at(lake, universe, as_of)
        days = int(self.params["earnings_blackout_days"])
        blackout = earnings_soon(lake, entering, as_of, sessions=days) if days > 0 else set()
        out: dict[str, tuple[Entry, float]] = {}
        for t in entering:
            pos = states[t].position
            assert pos is not None
            if t in blackout:
                continue
            entry = Entry(pos.branch, pos.entry, pos.entry - pos.risk, pos.target, pos.pivot)
            mult = self._gate(t, entry, ranks, regime)
            if mult > 0:
                out[t] = (entry, mult)
        return out

    def _bonuses(self, tickers: list[str], as_of: Any, lake: Any) -> dict[str, float]:
        """The sector and insider score bonus of each ticker."""
        p = self.params
        sector_bonus = float(p["sector_priority"])
        insider_bonus = float(p["insider_priority"])
        out = dict.fromkeys(tickers, 0.0)
        if not tickers:
            return out
        if sector_bonus > 0:
            leaders = sector_leaders(lake, as_of, bar_caches=self._bar_caches)
            if leaders:
                for t, sector in ticker_sectors(lake, tickers, as_of).items():
                    if sector in leaders:
                        out[t] += sector_bonus
        if insider_bonus > 0:
            for t in insider_buyers(lake, tickers, as_of, days=int(p["insider_days"])):
                if t in out:
                    out[t] += insider_bonus
        return out

    # ---- Strategy Protocol -----------------------------------------------------------------

    def extract_features(self, ticker: str, as_of: date, lake: Any) -> Features:
        if self._engine == "playbook":
            return Features(values=self._pb_features(ticker, as_of, lake) if lake else {})
        ev = self._ticker_state(ticker, as_of, lake)
        if ev is None:
            return Features(values={})
        state = ev.state
        values: dict[str, float] = {
            "signal": 1.0 if state.long else 0.0,
            "bars_held": float(state.bars_held),
        }
        if ev.rs_return is not None:
            values["rs_weighted_return"] = ev.rs_return
        pos = state.position
        if pos is not None and state.long:
            values.update(
                branch=float(BRANCHES.index(pos.branch)),
                entry=pos.entry,
                stop=pos.stop,
                target=pos.target,
                partial_taken=1.0 if pos.partial_taken else 0.0,
            )
        return Features(values={k: v for k, v in values.items() if math.isfinite(v)})

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        if lake is None:
            return None
        at = as_datetime(as_of)
        if self._engine == "playbook":
            pb = self._memo.get(
                lake, at, lambda: self._pb_evaluate(self._universe(lake), as_of, lake)
            )
            self._pb_last = pb
            return pb.scores.get(ticker)
        ev = self._memo.get(lake, at, lambda: self._evaluate(self._universe(lake), as_of, lake))
        self._last = ev
        return ev.scores.get(ticker)

    def decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: Any,
    ) -> list[Order]:
        if self._engine == "playbook":
            return self._pb_decide(my_picks, portfolio, prices, as_of)
        p = self.params
        at = as_datetime(as_of)
        ev = self._last if self._last is not None and self._last.at == at else None
        picked = {t: r for r, t in my_picks if r > 0}
        held = {t: q for t, q in sorted(portfolio.positions.items()) if q > 0}
        orders: list[Order] = []
        cash = float(portfolio.cash)
        for t, qty in held.items():
            state = ev.states.get(t) if ev is not None else None
            if t not in picked:
                orders.append(self._order("sell", t, qty, at))
            elif state is not None and state.action == "partial":
                part = qty * float(p["partial_fraction"])
                if part > 0:
                    orders.append(self._order("sell", t, part, at, token="partial"))
            else:
                continue
            price = prices.get(t)
            if price and price > 0:
                cash += orders[-1].quantity * price
        if ev is None:
            if any(t not in held for t in picked):
                _log.warning("investments_swing.no_evaluation", as_of=iso(at))
            return orders
        equity = float(portfolio.cash) + sum(
            q * float(prices.get(t) or 0.0) for t, q in held.items()
        )
        open_count = sum(1 for t in held if t in picked)
        ranked = sorted(ev.entries, key=lambda t: (-picked.get(t, 0.0), t))
        for t in ranked:
            if t not in picked or t in held:
                continue
            if open_count >= int(p["max_positions"]):
                break
            price = prices.get(t)
            if not price or price <= 0:
                continue
            entry, mult = ev.entries[t]
            qty = position_shares(
                equity,
                float(p["risk_per_trade"]),
                mult,
                entry.risk * portfolio.unit(t),
                float(price),
                float(p["max_position_weight"]),
            )
            qty = min(qty, math.floor(cash / price)) if cash > 0 else 0
            if qty <= 0:
                continue
            orders.append(self._order("buy", t, float(qty), at))
            cash -= qty * price
            open_count += 1
        return orders

    def _order(
        self, side: str, ticker: str, quantity: float, at: datetime, token: str | None = None
    ) -> Order:
        return Order(
            client_id=f"{self.id}:{token or side}:{ticker}:{iso(at)}",
            ticker=ticker,
            side=side,  # type: ignore[arg-type]
            quantity=quantity,
            order_type="market",
            strategy_id=self.id,
        )
