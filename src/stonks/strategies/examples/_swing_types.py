"""Types shared by the investments_swing playbook engine. Contract between
the SETUPS, CONTEXT and INTEGRATION lanes; plain data, no logic."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol

import numpy as np

Family = Literal["breakout", "retest", "rebound", "trend", "pullback", "reversal", "event"]
GateState = Literal["pass", "wait", "fail", "unavailable", "n/a"]
WatchStatus = Literal[
    "watch", "near_pivot", "awaiting_confirmation", "confirmed", "extended", "invalidated"
]
ExitPlan = Literal["standard", "target_exits_all", "velez", "impulse"]
Action = Literal["flat", "enter", "hold", "partial", "add", "exit"]


@dataclass(frozen=True)
class Bars:
    """One ticker's completed daily bars, oldest first, adjusted."""

    stamps: np.ndarray  # datetime64[ns]
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    volume: np.ndarray

    def __len__(self) -> int:
        return len(self.close)


class IndicatorBank(Protocol):
    """Indicator series of one window, each the length of the window.
    Names: "ema:<n>", "sma:<n>", "atr:<n>", "rsi:<n>", "vmean:<n>" (mean of
    the n volumes BEFORE each bar), "hh:<n>"/"ll:<n>" (highest high / lowest
    low of the n bars BEFORE each bar), "kdj_k", "kdj_d", "kdj_j",
    "bb_mid:20", "bb_low:20", "macd_hist", "obv", "clv" (close location
    0..1), "nr:<n>" (range is the narrowest of n incl. the bar),
    "swing_high:<k>", "swing_low:<k>" (NaN except at confirmed pivots, set
    on the bar the pivot is confirmed, k bars later: no look-ahead),
    "weekly_impulse" (-1 red, 0 blue, 1 green, of the last completed week)."""

    def get(self, name: str) -> np.ndarray: ...


@dataclass(frozen=True)
class ScanInputs:
    """Per-ticker inputs from outside the ticker's bars, on its stamps."""

    index_close: np.ndarray | None  # NaN where the index has no bar
    sector_close: np.ndarray | None  # the ticker's sector ETF (label or proxy)
    early_close: np.ndarray  # bool, an exchange early-close session
    reaction_session: np.ndarray  # bool, an earnings reaction session
    first: int  # first bar index that may trigger


@dataclass(frozen=True)
class Plan:
    """A trade plan triggered on a completed bar, from bars only."""

    setup: str  # registry id
    family: Family
    label: str  # "initial breakout", "day 2", "late volume", ...
    bar: int  # trigger bar
    signal_bar: int  # the initial event bar (<= bar)
    entry: float  # trigger close (decision price)
    max_entry: float  # highest acceptable fill
    stop: float
    targets: tuple[float, ...]  # ascending; targets[0] is the first attainable one
    pivot: float = math.nan
    invalidation: float = math.nan  # close level that cancels before the fill
    exit_plan: ExitPlan = "standard"
    elder: bool = False
    evidence: Mapping[str, Any] = field(default_factory=dict, compare=False)
    alternates: tuple[Plan, ...] = field(default=(), compare=False, repr=False)

    @property
    def risk(self) -> float:
        return self.max_entry - self.stop

    def reward_risk(self, at: float | None = None, cost: float = 0.0) -> float:
        price = self.entry if at is None else at
        risk = price - self.stop + cost
        return (self.targets[0] - price - cost) / risk if risk > 0 else -math.inf

    def in_money(self, unit: float) -> Plan:
        """This plan's prices in a book's money (:meth:`Outcome.in_money`)."""
        if unit == 1.0:
            return self
        return replace(
            self,
            entry=self.entry * unit,
            max_entry=self.max_entry * unit,
            stop=self.stop * unit,
            targets=tuple(t * unit for t in self.targets),
            pivot=self.pivot * unit,
            invalidation=self.invalidation * unit,
        )


@dataclass(frozen=True)
class Held:
    plan: Plan
    bar: int  # trigger bar
    fill: float  # fill estimate (next open, or the entry)
    risk: float  # initial R per share
    stop: float  # current stop, only ever raised
    partial_taken: bool = False
    up_1r: bool = False
    tranches: int = 1
    #: the first target (or partial R) was reached with no partial sale
    #: planned: the trail runs from here (``partial_policy=setup``)
    trail_on: bool = False
    #: share sold and price of the partial sale, once taken
    partial_fraction: float = 0.0
    partial_price: float = math.nan


@dataclass(frozen=True)
class ClosedTrade:
    setup: str
    entry_bar: int
    exit_bar: int
    exit_stamp: Any
    r: float  # result in R, whole position, before costs
    reason: str


@dataclass(frozen=True)
class Outcome:
    action: Action
    held: Held | None = None  # for "exit", the one just closed
    bars_held: int = 0
    reason: str = ""
    status: WatchStatus | None = None
    pending: Plan | None = None
    closed_this_month: tuple[ClosedTrade, ...] = ()
    review_flags: tuple[str, ...] = ()

    @property
    def long(self) -> bool:
        return self.action in ("enter", "hold", "partial", "add")

    def in_money(self, unit: float) -> Outcome:
        """This outcome's plan and stops in a book's money, at ``unit`` per
        price of the bars (``Portfolio.unit``)."""
        if unit == 1.0 or self.held is None:
            return self
        h = self.held
        held = replace(
            h,
            plan=h.plan.in_money(unit),
            fill=h.fill * unit,
            risk=h.risk * unit,
            stop=h.stop * unit,
            partial_price=h.partial_price * unit,
        )
        return replace(self, held=held)


@dataclass(frozen=True)
class GateDecision:
    multiplier: float  # > 0 allows, 0 blocks
    occupy: bool = True  # a block that still occupies the replay
    reasons: tuple[str, ...] = ()


EntryGate = Callable[[int, Plan], GateDecision]


@dataclass(frozen=True)
class ExitInputs:
    sessions_to_reaction: np.ndarray  # float, inf when none known
    weekly_impulse: np.ndarray | None


@dataclass(frozen=True)
class MarketState:
    regime: Literal["uptrend", "mixed", "correction"]
    exposure: float  # 0..1; 1.0 with the layer off
    family_mult: Mapping[str, float]  # Family -> multiplier
    evidence: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GateResult:
    state: GateState
    value: Any = None
    note: str = ""


@dataclass(frozen=True)
class Eligibility:
    ok: bool  # False blocks new entries
    checks: Mapping[str, GateResult]
    evidence: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SectorView:
    leaders: tuple[str, ...]  # top ETF tickers
    ticker_etf: Mapping[str, str]  # ticker -> ETF ticker
    proxied: frozenset[str]  # mapped by the correlation proxy
    etf_returns: Mapping[str, Mapping[str, float]]  # ETF -> {"d5","d20","rel20","ytd",...}
    stale: bool = False


@dataclass(frozen=True)
class Evidence:
    """Everything that ranks or reports one candidate today."""

    rs_rank: float | None
    strength: Mapping[str, Any]
    sector: Mapping[str, Any]
    flow: Mapping[str, Any]
    ownership: Mapping[str, Any]
    business: Mapping[str, Any]
    catalyst: str  # status label
    minervini: Mapping[str, GateResult]
    #: Report-only facts: gap, drop cause, peers, options, funds.
    events: Mapping[str, Any] = field(default_factory=dict)
