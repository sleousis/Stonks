"""Run a stored rank test again (REQ-LEAD-RANK-10, P46).

A recorded rank test keeps, in its ledger run's manifest under
``rank_test``, the request it ran, a data fingerprint over the names and
window it read (:func:`stonks.lab.manifest.panel_fingerprint`), the code
identity and its figures (:func:`rank_test_figures`). A rerun on today's
lake answers two questions:

- did the data change? The fingerprint is recomputed and the tickers whose
  bars, corporate actions or statement versions changed are named;
- did the numbers change? Every figure is compared, and each one that
  moved by more than ``tolerance`` is listed with its size.

On unchanged code and data the figures match exactly (the test is
deterministic), so the default tolerance only absorbs float noise.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "MANIFEST_KEY",
    "FigureDrift",
    "RankTestCheck",
    "compare_figures",
    "rank_test_figures",
]

#: Where a rank test's rerun record sits in its run's manifest.
MANIFEST_KEY = "rank_test"
#: Figures read per period of a bucket or the universe.
#: The name a figure is stored under, and its field in the result. A stored
#: name never changes: a rerun would read every older run as drifted.
_PERIOD_FIGURES = {"yearly_return": "yearly_return", "turnover": "turnover", "cost": "costs"}


@dataclass(frozen=True)
class FigureDrift:
    #: ``spread.whole``, ``bucket 3.first_half.yearly_return``, ...
    name: str
    stored: float | None
    current: float | None
    #: The absolute change, infinite when one side has no value.
    change: float


@dataclass(frozen=True)
class RankTestCheck:
    run_id: str
    factor: str
    window: tuple[str, str]
    tolerance: float
    #: True when the code differs from the stored run's, None when unknown.
    code_changed: bool | None
    #: True when any bar, corporate action or statement version it read changed.
    data_changed: bool
    #: Tickers whose bars, corporate actions or statement versions changed.
    changed_tickers: list[str] = field(default_factory=list)
    #: Figures that moved by more than ``tolerance``, largest first.
    drifts: list[FigureDrift] = field(default_factory=list)

    @property
    def max_drift(self) -> float:
        return max((d.change for d in self.drifts), default=0.0)

    @property
    def moved(self) -> bool:
        return bool(self.drifts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "factor": self.factor,
            "window": list(self.window),
            "tolerance": self.tolerance,
            "code_changed": self.code_changed,
            "data_changed": self.data_changed,
            "changed_tickers": list(self.changed_tickers),
            "moved": self.moved,
            "max_drift": None if math.isinf(self.max_drift) else self.max_drift,
            "drifts": [
                {
                    "name": d.name,
                    "stored": d.stored,
                    "current": d.current,
                    "change": None if math.isinf(d.change) else d.change,
                }
                for d in self.drifts
            ],
        }


def _number(value: Any) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def rank_test_figures(result: Mapping[str, Any]) -> dict[str, float | None]:
    """The figures of a rank test (:meth:`RankTestResult.to_dict`), one name
    each: the spread per period, and the yearly return, turnover and cost of
    each bucket and of the equal-weight universe per period."""
    out: dict[str, float | None] = {"decisions": _number(result.get("n_decisions"))}
    for period, value in (result.get("spread") or {}).items():
        out[f"spread.{period}"] = _number(value)
    rows = [(f"bucket {b['bucket']}", b.get("periods") or []) for b in result.get("buckets") or []]
    rows.append(("universe", result.get("universe") or []))
    for label, periods in rows:
        for p in periods:
            for name, field_name in _PERIOD_FIGURES.items():
                out[f"{label}.{p['period']}.{name}"] = _number(p.get(field_name))
    return out


def compare_figures(
    stored: Mapping[str, float | None],
    current: Mapping[str, float | None],
    *,
    tolerance: float = 1e-9,
) -> list[FigureDrift]:
    """Every figure that differs by more than ``tolerance``, largest change
    first. A figure on one side only, or with a value on one side only, is a
    drift of unknown (infinite) size."""
    drifts: list[FigureDrift] = []
    for name in sorted(set(stored) | set(current)):
        before, after = stored.get(name), current.get(name)
        if before is None and after is None:
            continue
        if before is None or after is None:
            drifts.append(FigureDrift(name, before, after, math.inf))
            continue
        change = abs(after - before)
        if change > tolerance:
            drifts.append(FigureDrift(name, before, after, change))
    return sorted(drifts, key=lambda d: (-d.change, d.name))
