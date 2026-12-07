"""The setup seam of the playbook engine.

A setup is one :class:`SwingSetup` subclass in its own public module of
this package; :mod:`stonks.strategies.examples._swing_setups` discovers it.
``scan`` returns the plans each bar triggers, from bars only, already
through the shared entry discipline (:func:`_discipline.finish`).

Every setup declares its own parameters (named with one of its
``prefixes``) and ``classic_values``, the values that switch its new rules
off. Supplementary setups are labelled and never called initial
breakouts (R-1710-1, R-1805-1, R-1835-1).
"""

from __future__ import annotations

import hashlib
import math
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar

import numpy as np

from stonks.core.params import ParameterSpec
from stonks.strategies.examples._swing_types import (
    Bars,
    ExitPlan,
    Family,
    IndicatorBank,
    Plan,
    ScanInputs,
)

__all__ = [
    "Raw",
    "SwingSetup",
    "TwoGenMemo",
    "finite",
    "spec",
    "warm_bars",
]

#: The 52 week window, and the 200 day SMA (see ``investments_swing.warm_bars``).
WARM_BARS = 252
_SMA200 = 200


def warm_bars(sma200_rising_bars: int) -> int:
    """Bars a trigger needs behind it, as the classic engine counts them."""
    return max(WARM_BARS, _SMA200 + int(sma200_rising_bars))


def finite(*values: float) -> bool:
    return all(math.isfinite(v) for v in values)


def spec(
    name: str,
    kind: str,
    default: Any,
    bounds: Any,
    description: str,
    *,
    tunable: bool = False,
) -> ParameterSpec:
    return ParameterSpec(name, kind, default, bounds, tunable, description)  # type: ignore[arg-type]


@dataclass(frozen=True)
class Raw:
    """A raw trigger before the shared discipline: the structure a setup
    found. ``measured`` is the measured-move target; ``ref`` the level the
    maximum entry is measured from (the pivot when NaN, else the close)."""

    setup: str
    family: Family
    label: str
    bar: int
    signal_bar: int
    stop: float
    measured: float
    pivot: float = math.nan
    ref: float = math.nan
    invalidation: float = math.nan
    exit_plan: ExitPlan = "standard"
    elder: bool = False
    #: the leg low behind the pivot, for the Fibonacci target option
    leg_low: float = math.nan
    evidence: Mapping[str, Any] = field(default_factory=dict)


class TwoGenMemo:
    """A bounded memo for values keyed by the bars they read: a backtest
    asks again for the same bar on every later day while it stays in the
    window. When the current generation fills, it becomes the previous
    one, so entries unused for a whole generation are dropped. A generation
    holds a whole day's working set of a 500 name universe (each name asks
    for a few dozen breakout bars a day), so a backtest keeps its hits."""

    def __init__(self, size: int = 150_000) -> None:
        self.size = size
        self.current: dict[bytes, Any] = {}
        self.previous: dict[bytes, Any] = {}

    @staticmethod
    def key(*arrays: np.ndarray) -> bytes:
        digest = hashlib.blake2b(digest_size=16)
        for a in arrays:
            digest.update(np.ascontiguousarray(a).tobytes())
        return digest.digest()

    def get(self, key: bytes) -> tuple[bool, Any]:
        if key in self.current:
            return True, self.current[key]
        if key in self.previous:
            value = self.current[key] = self.previous[key]
            return True, value
        return False, None

    def put(self, key: bytes, value: Any) -> Any:
        if len(self.current) >= self.size:
            self.previous, self.current = self.current, {}
        self.current[key] = value
        return value


class SwingSetup(ABC):
    """One entry setup of the playbook."""

    id: ClassVar[str]
    family: ClassVar[Family]
    priority: ClassVar[int]
    default_on: ClassVar[bool] = False
    needs: ClassVar[frozenset[str]] = frozenset()
    #: Name prefixes of this setup's parameters (default ``f"{id}_"``).
    prefixes: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def param_prefixes(cls) -> tuple[str, ...]:
        return cls.prefixes or (f"{cls.id}_",)

    @classmethod
    def params(cls) -> list[ParameterSpec]:
        return []

    @classmethod
    def classic_values(cls) -> dict[str, Any]:
        """This setup's parameters at the values that switch its rules
        off (an inert knob keeps its default)."""
        return {s.name: s.default for s in cls.params()}

    @classmethod
    def needs_for(cls, params: Mapping[str, Any]) -> frozenset[str]:
        """The bank names a scan with ``params`` reads."""
        del params
        return cls.needs

    def __init__(self, params: Mapping[str, Any]) -> None:
        self.p = params

    @abstractmethod
    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        """The plans per trigger bar, already through the discipline."""

    #: The label of every plan of a supplementary setup (R-1710-1).
    label: ClassVar[str] = ""

    def plan(
        self,
        bars: Bars,
        ind: IndicatorBank,
        t: int,
        s: int,
        stop: float,
        measured: float,
        *,
        pivot: float = math.nan,
        ref: float = math.nan,
        invalidation: float = math.nan,
        exit_plan: ExitPlan = "standard",
        elder: bool = False,
        evidence: Mapping[str, Any] | None = None,
    ) -> Plan | None:
        """The plan triggered on bar ``t`` by the setup bar ``s``, through
        the shared discipline."""
        from stonks.strategies.examples._swing_setups._discipline import finish

        if not finite(stop, measured) or stop >= float(bars.close[t]):
            return None
        raw = Raw(
            setup=self.id,
            family=self.family,
            label=self.label or self.id.replace("_", " "),
            bar=t,
            signal_bar=s,
            stop=stop,
            measured=measured,
            pivot=pivot,
            ref=ref,
            invalidation=invalidation,
            exit_plan=exit_plan,
            elder=elder,
            evidence=dict(evidence or {}),
        )
        return finish(raw, bars, ind, self.p)

    def first_scan_bar(self, inputs: ScanInputs, lookback: int = 1) -> int:
        return max(inputs.first, lookback)


def collect_window(
    out: dict[int, Plan],
    b: int,
    candidates: list[tuple[int, str]],
    make: Any,
) -> None:
    """Add the plans of one initial breakout on bar ``b`` to ``out``:
    ``b``'s own plan (which replaces a follow-up another breakout left on
    that bar) and the first later candidate whose plan passes (kept only
    where no plan is yet)."""
    for t, label in candidates:
        plan = make(t, label)
        if plan is None:
            continue
        if t == b:
            out[t] = plan
            continue
        out.setdefault(t, plan)
        break


#: R multiple of the default first target of a supplementary setup whose
#: source names no target (an assumption; the resistance cap still applies).
DEFAULT_TARGET_R = 3.0


def default_target(level: float, stop: float) -> float:
    """``level`` plus :data:`DEFAULT_TARGET_R` times its risk."""
    return level + DEFAULT_TARGET_R * (level - stop)


def close_above(
    close: np.ndarray, level: float, s: int, window: int, cancel: float = math.nan
) -> int | None:
    """The first bar in ``s + 1 .. s + window`` that closes above
    ``level``; ``None`` when none does or a close under ``cancel`` comes
    first."""
    for t in range(s + 1, min(s + window, len(close) - 1) + 1):
        c = close[t]
        if not math.isfinite(c):
            return None
        if c > level:
            return t
        if c < cancel:
            return None
    return None


def elder_ok(ind: IndicatorBank, t: int) -> bool:
    """Neither the daily nor the weekly Impulse (completed bars) is red
    (R-807-1: it filters only the Elder setups)."""
    daily = ind.get("impulse")[t]
    weekly = ind.get("weekly_impulse")[t]
    return not (daily < 0 or weekly < 0)


def prev(x: np.ndarray) -> np.ndarray:
    return np.concatenate([[np.nan], np.asarray(x, dtype=float)[:-1]])


def shifted(x: np.ndarray, k: int) -> np.ndarray:
    x = np.asarray(x, dtype=float)
    return np.concatenate([np.full(k, np.nan), x[:-k]]) if 0 < k < len(x) else x * np.nan
