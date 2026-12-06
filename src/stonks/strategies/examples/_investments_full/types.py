"""Shared types of ``investments_full`` (docs/strategies/investments-full.md).

The contract between the setups, the context and the strategy class.
Change it only through the orchestrator: all three lanes build on it.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

Family = Literal["breakout", "retest", "pullback", "rebound", "trend", "event"]
SetupStatus = Literal[
    "watch", "near_pivot", "awaiting_confirmation", "confirmed", "extended", "invalidated"
]
GateState = Literal["pass", "wait", "fail", "unavailable", "n/a"]
StopTrigger = Literal["intraday", "close"]
TrailKind = Literal["none", "ema21", "ema10", "higher_low", "prior_day_low", "two_bar_low"]
PartialAt = Literal["none", "target", "r_multiple"]
EarningsHold = Literal["exit", "reduce", "hold"]
TimeAction = Literal["exit", "review"]
ExitReason = Literal[
    "stop",
    "target",
    "partial",
    "trail",
    "failed_breakout",
    "time",
    "max_hold",
    "impulse",
    "earnings",
    "distribution",
]
ReplayAction = Literal["flat", "enter", "hold", "partial", "exit"]
RegimeName = Literal["uptrend", "mixed", "correction"]
CatalystStatus = Literal[
    "upcoming", "recently_triggered", "priced_in", "invalidated", "none", "unavailable"
]

NAN = float("nan")


@dataclass(frozen=True)
class Bars:
    """One ticker's adjusted daily bars, completed sessions only, oldest
    first. ``stamps`` is ``datetime64[ns]``; prices and volume are float."""

    stamps: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    volume: np.ndarray

    def __len__(self) -> int:
        return len(self.close)


@dataclass(frozen=True)
class EarningsSchedule:
    """A ticker's report dates (``datetime64[D]``, ascending) with their
    timing (``before`` / ``during`` / ``after`` / None) and surprise in
    percent (NaN when unknown). A surprise may be read only for reports
    whose session is complete at the decision; the dates themselves are the
    announced schedule (see ``_swing_context.earnings_soon``)."""

    dates: np.ndarray
    timing: tuple[str | None, ...]
    surprise_pct: np.ndarray


@dataclass(frozen=True)
class ScanContext:
    """What a setup or an exit may read besides the bars, point in time and
    aligned to ``Bars.stamps`` (NaN where the series has no bar)."""

    ticker: str
    index_close: np.ndarray | None = None
    sector_close: np.ndarray | None = None
    earnings: EarningsSchedule | None = None
    early_close: np.ndarray | None = None  # bool per bar: an exchange half day


@dataclass(frozen=True)
class ExitPlan:
    """The exits chosen before entry (spec section 4.4)."""

    stop_trigger: StopTrigger = "intraday"
    partial_at: PartialAt = "target"
    partial_fraction: float = 0.5
    partial_r: float = 2.0
    breakeven_at_r: float | None = None
    trail: TrailKind = "ema21"
    trail_after_r: float | None = 1.0
    target_exits_all: bool = False
    failed_breakout: bool = False
    distribution_exit: bool = False
    time_review_bars: int | None = 10
    time_action: TimeAction = "exit"
    max_hold_bars: int = 60
    impulse_exit: bool = False
    earnings_hold: EarningsHold = "exit"


@dataclass(frozen=True)
class Candidate:
    """A planned entry from one setup on completed bar ``bar``: the plan's
    entry reference (the trigger close), its maximum acceptable fill, the
    structural stop, attainable targets (ascending), the pivot (NaN when the
    setup has none) and the close-based invalidation of the unfilled plan
    (NaN: the stop). ``labels`` are report tags (``early``, ``day2``,
    ``late_confirmation``, ``supplementary``, ``countertrend``, ``proxy``
    ...). ``evidence`` holds JSON-safe values for the report."""

    setup: str
    family: Family
    bar: int
    entry: float
    max_entry: float
    stop: float
    targets: tuple[float, ...]
    pivot: float = NAN
    invalidation: float = NAN
    exit_plan: ExitPlan = field(default_factory=ExitPlan)
    labels: tuple[str, ...] = ()
    evidence: Mapping[str, Any] = field(default_factory=dict, compare=False)

    @property
    def risk(self) -> float:
        """Per-share risk at the maximum entry (the worst accepted fill)."""
        return self.max_entry - self.stop

    def reward_risk(self, target: int = 0) -> float:
        """Gross R to ``targets[target]`` from the maximum entry."""
        risk = self.risk
        if risk <= 0 or not self.targets:
            return -math.inf
        return (self.targets[min(target, len(self.targets) - 1)] - self.max_entry) / risk

    @property
    def setup_id(self) -> str:
        return f"{self.setup}@{self.bar}"


@dataclass(frozen=True)
class GateResult:
    """One gate or check: its state, a short plain reason and a value."""

    name: str
    state: GateState
    detail: str = ""
    value: float | None = None


@dataclass(frozen=True)
class Position:
    """An open replayed position."""

    candidate: Candidate
    entry_bar: int
    fill: float
    stop: float
    risk: float
    fraction: float = 1.0
    partial_taken: bool = False
    adds: int = 0


@dataclass(frozen=True)
class ExitEvent:
    bar: int
    reason: ExitReason
    fraction: float  # of the original position sold on this bar
    reference: float  # the level that fired (stop, target, trail ...)


@dataclass(frozen=True)
class ClosedTrade:
    setup: str
    entry_bar: int
    exit_bar: int
    r_multiple: float
    reason: ExitReason


@dataclass(frozen=True)
class Watch:
    setup: str
    status: SetupStatus
    pivot: float
    invalidation: float
    since_bar: int
    detail: str = ""


@dataclass(frozen=True)
class TickerReplay:
    """The replay's answer at the last bar."""

    action: ReplayAction
    position: Position | None
    entry_today: Candidate | None
    exit_today: ExitEvent | None
    watch: Watch | None
    closed: tuple[ClosedTrade, ...] = ()
    reviews: tuple[str, ...] = ()  # review flags on the last bar, no action


#: ``gate(bar, candidate) -> multiplier``: 0 blocks the entry on that day
#: (the trigger still occupies the replay), > 0 allows it. Built by the
#: strategy from the day's regime, eligibility, events and Minervini mode.
EntryGate = Callable[[int, Candidate], float]


@dataclass(frozen=True)
class ReplayParams:
    max_hold_bars: int = 60
    allow_adds: bool = False
    add_min_r: float = 1.0
    max_adds: int = 1
