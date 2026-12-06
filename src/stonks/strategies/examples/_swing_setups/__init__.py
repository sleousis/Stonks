"""The setups of the investments_swing playbook engine: a registry.

Every public module of this package (a name not starting with ``_``)
holds one or more :class:`SwingSetup` subclasses with an ``id``; they are
discovered here, so a new setup is one new module. The ``setups``
parameter picks the active ids. On a bar that several setups trigger,
the lower ``priority`` comes first and the others are its ``alternates``.

Supplementary setups are built off by default and labelled, never called
initial breakouts (R-1710-1).
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Mapping, Sequence
from dataclasses import replace
from functools import cache
from typing import Any

from stonks.core.params import ParameterSpec
from stonks.strategies.examples._swing_setups._base import SwingSetup
from stonks.strategies.examples._swing_setups._discipline import (
    SHARED_CLASSIC,
    SHARED_PARAMS,
    discipline_needs,
)
from stonks.strategies.examples._swing_setups._exits import EXIT_CLASSIC, EXIT_PARAMS, exit_needs
from stonks.strategies.examples._swing_types import Bars, IndicatorBank, Plan, ScanInputs

__all__ = [
    "CLASSIC_SETUPS",
    "SwingSetup",
    "default_setups",
    "indicator_needs",
    "instantiate",
    "parse_setups",
    "scan_plans",
    "setup_classes",
    "setup_params",
    "setups_classic_values",
    "share_structures",
]

#: The classic engine's three branches, in its priority order.
CLASSIC_SETUPS = ("breakout", "range_breakout", "oversold_rebound")
#: Bank names the review flags and the watch status read.
_REVIEW_NEEDS = frozenset({"kdj_k", "kdj_d", "atr:14", "ema:8", "clv"})


@cache
def setup_classes() -> tuple[type[SwingSetup], ...]:
    """Every setup class of the package, in priority order."""
    found: dict[str, type[SwingSetup]] = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        for obj in vars(module).values():
            if (
                isinstance(obj, type)
                and issubclass(obj, SwingSetup)
                and obj is not SwingSetup
                and not obj.__name__.startswith("_")
                and getattr(obj, "id", None)
                and obj.__module__ == module.__name__
            ):
                if obj.id in found:
                    raise ValueError(f"two swing setups with id {obj.id!r}")
                found[obj.id] = obj
    return tuple(sorted(found.values(), key=lambda c: (c.priority, c.id)))


def _by_id() -> dict[str, type[SwingSetup]]:
    return {c.id: c for c in setup_classes()}


def setup_params() -> list[ParameterSpec]:
    """The shared discipline and exit parameters, then every setup's."""
    out = [*SHARED_PARAMS, *EXIT_PARAMS]
    for cls in setup_classes():
        out.extend(cls.params())
    return out


def setups_classic_values() -> dict[str, Any]:
    """Every parameter of :func:`setup_params` at its classic value."""
    out = {**SHARED_CLASSIC, **EXIT_CLASSIC}
    for cls in setup_classes():
        out.update(cls.classic_values())
    return out


def default_setups() -> str:
    """The comma list of the setups on by default."""
    return ",".join(c.id for c in setup_classes() if c.default_on)


def parse_setups(spec: str) -> tuple[str, ...]:
    """The setup ids of a comma list, in priority order; raises on an
    unknown id."""
    names = [s.strip() for s in str(spec).split(",") if s.strip()]
    known = _by_id()
    unknown = [n for n in names if n not in known]
    if unknown:
        raise ValueError(f"setups has unknown ids {unknown}; choose from {sorted(known)}")
    return tuple(c.id for c in setup_classes() if c.id in names)


def instantiate(active: Sequence[str], params: Mapping[str, Any]) -> tuple[SwingSetup, ...]:
    """Instances of the ``active`` setups, in priority order, sharing the
    breakout and range structure memos (``pivot_retest`` reads the same
    bases as ``breakout``)."""
    known = _by_id()
    out = tuple(known[name](params) for name in parse_setups(",".join(active)))
    share_structures(out)
    return out


def share_structures(setups: Sequence[SwingSetup]) -> None:
    """Let every setup that re-reads breakout bases use the breakout and
    range breakout instances of ``setups`` (one memo, one computation)."""
    by_id = {s.id: s for s in setups}
    for s in setups:
        if s.id != "breakout" and "breakout" in by_id and hasattr(s, "_breakout"):
            s._breakout = by_id["breakout"]  # type: ignore[attr-defined]
        if s.id != "range_breakout" and "range_breakout" in by_id and hasattr(s, "_range"):
            s._range = by_id["range_breakout"]  # type: ignore[attr-defined]


def indicator_needs(active: Sequence[str], params: Mapping[str, Any]) -> frozenset[str]:
    """The bank names the active setups, the discipline and the exits read."""
    known = _by_id()
    out = set(discipline_needs(params)) | set(exit_needs(params)) | _REVIEW_NEEDS
    out.add(f"hh:{int(params['base_bars'])}")
    for name in active:
        out |= known[name].needs_for(params)
    return frozenset(out)


def scan_plans(
    active: Sequence[SwingSetup], bars: Bars, ind: IndicatorBank, inputs: ScanInputs
) -> list[Plan | None]:
    """The plan of each bar: the first active setup by priority that
    triggered, the others as its alternates."""
    n = len(bars)
    found: dict[int, list[Plan]] = {}
    if n < inputs.first + 1:
        return [None] * n
    for setup in sorted(active, key=lambda s: (s.priority, s.id)):
        for i, plan in setup.scan(bars, ind, inputs).items():
            if i >= inputs.first:
                found.setdefault(i, []).append(plan)
    out: list[Plan | None] = [None] * n
    for i, plans in found.items():
        out[i] = replace(plans[0], alternates=tuple(plans[1:])) if len(plans) > 1 else plans[0]
    return out
