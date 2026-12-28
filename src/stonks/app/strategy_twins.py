"""Strategies that are almost the same (REQ-LEAD-LIB-8, P17).

Two strategies are almost the same when they run the same rules, or when
their daily test returns are correlated above :data:`TWIN_CORRELATION` over
at least :data:`TWIN_MIN_DAYS` shared days. A list folds each such strategy
under the first listed one it is almost the same as, so two entries with
identical figures never sit side by side looking like two pieces of
evidence.

The same rules: the same class and the same settings, leaving out the words
a person writes about a rule strategy (its name, description and
hypothesis), which never change a trade.

The daily test returns are the lab run's validation backtest, one close a
day, stored in the artifact's ``meta.json`` under ``test_returns`` when the
lab registers a strategy (:func:`daily_test_returns`). A strategy without
them can still fold by its rules.

An entry folds only under an entry that leads its own group and that it is
itself almost the same as, so nothing chains: when A is close to B and B is
close to C but A is not close to C, C leads its own entry.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field

#: Daily test returns correlated above this are almost the same.
TWIN_CORRELATION = 0.95
#: Fewest shared days a correlation needs to count.
TWIN_MIN_DAYS = 250
#: Words in a rule spec that never change a trade.
_WORDS = ("name", "description", "hypothesis")

TwinReason = Literal["same_rules", "correlated"]


class StrategyTwin(BaseModel):
    """The entry a strategy folds under, and why."""

    strategy_id: str = Field(description="The strategy this one is almost the same as.")
    reason: TwinReason = Field(
        description="same_rules: the same rules. correlated: daily test returns moved together."
    )
    correlation: float | None = Field(
        default=None, description="The correlation of their daily test returns, when it counted."
    )
    shared_days: int | None = Field(
        default=None, description="Test days both have, when the correlation counted."
    )


@dataclass(frozen=True)
class TwinCandidate:
    strategy_id: str
    class_path: str
    params: Mapping[str, Any]
    #: Daily test return by day; empty when none were stored.
    returns: Mapping[date, float] = field(default_factory=dict)


def rules_key(class_path: str, params: Mapping[str, Any]) -> str:
    """One text per set of rules: the class and its settings without the
    words a person writes about them."""
    settings = dict(params)
    spec = settings.get("spec")
    if isinstance(spec, Mapping):
        settings["spec"] = {k: v for k, v in spec.items() if k not in _WORDS}
    return class_path + "|" + json.dumps(settings, sort_keys=True, default=str)


def daily_test_returns(stamps: Sequence[date], values: Sequence[float]) -> dict[str, list[Any]]:
    """A test's value curve as daily returns, one close a day, for the
    artifact's ``meta.json``. A day after a value of zero or less has no
    return."""
    closes: dict[date, float] = {}
    for stamp, value in zip(stamps, values, strict=True):
        day = stamp.date() if isinstance(stamp, datetime) else stamp
        closes[day] = float(value)
    days: list[str] = []
    returns: list[float] = []
    previous: float | None = None
    for day in sorted(closes):
        value = closes[day]
        if previous is not None and previous > 0 and math.isfinite(value):
            days.append(day.isoformat())
            returns.append(value / previous - 1.0)
        previous = value
    return {"days": days, "returns": returns}


def read_meta(artifact_path: Path | str) -> dict[str, Any]:
    """A strategy's ``meta.json``; empty when missing or unreadable."""
    try:
        loaded = json.loads((Path(artifact_path) / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def stored_test_returns(meta: Mapping[str, Any]) -> dict[date, float]:
    """The daily test returns in an artifact's ``meta.json``, empty when
    none or when they cannot be read."""
    stored = meta.get("test_returns")
    if not isinstance(stored, Mapping):
        return {}
    days, returns = stored.get("days"), stored.get("returns")
    if not isinstance(days, list) or not isinstance(returns, list) or len(days) != len(returns):
        return {}
    out: dict[date, float] = {}
    try:
        for day, value in zip(days, returns, strict=True):
            if isinstance(value, int | float) and math.isfinite(value):
                out[date.fromisoformat(str(day))] = float(value)
    except ValueError:
        return {}
    return out


def _correlated(a: Mapping[date, float], b: Mapping[date, float]) -> tuple[float, int] | None:
    shared = sorted(a.keys() & b.keys())
    if len(shared) < TWIN_MIN_DAYS:
        return None
    x = np.array([a[d] for d in shared], dtype=float)
    y = np.array([b[d] for d in shared], dtype=float)
    if not (x.std() > 0 and y.std() > 0):
        return None
    corr = float(np.corrcoef(x, y)[0, 1])
    if not math.isfinite(corr) or corr <= TWIN_CORRELATION:
        return None
    return corr, len(shared)


def _twin(
    entry: TwinCandidate, key: str, lead: TwinCandidate, lead_key: str
) -> StrategyTwin | None:
    if key == lead_key:
        return StrategyTwin(strategy_id=lead.strategy_id, reason="same_rules")
    found = _correlated(entry.returns, lead.returns)
    if found is None:
        return None
    corr, days = found
    return StrategyTwin(
        strategy_id=lead.strategy_id, reason="correlated", correlation=corr, shared_days=days
    )


def find_twins(entries: Sequence[TwinCandidate]) -> dict[str, StrategyTwin]:
    """Each folded strategy's id with the entry it folds under. ``entries``
    are in list order: the first of a group leads it."""
    leads: list[tuple[TwinCandidate, str]] = []
    folded: dict[str, StrategyTwin] = {}
    for entry in entries:
        key = rules_key(entry.class_path, entry.params)
        twin = None
        for lead, lead_key in leads:
            twin = _twin(entry, key, lead, lead_key)
            if twin is not None:
                break
        if twin is None:
            leads.append((entry, key))
        else:
            folded[entry.strategy_id] = twin
    return folded
