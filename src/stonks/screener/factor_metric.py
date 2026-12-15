"""Any factor of the factor library as a screen metric (REQ-UNIV-SCR-6).

A screen names a library factor as ``factor:<id>`` (``factor:ROC20``,
``factor:piotroski_f``). The value is the factor's at the close of the
screen date, from the data known on it (P12), the same number its tear
sheet and the factor bench read. One source of truth (P44): the screener
never copies a factor's formula.
"""

from __future__ import annotations

from datetime import datetime, time
from functools import cache
from typing import TYPE_CHECKING

from stonks.screener.metrics.base import MetricGroup, ScreenMetric

if TYPE_CHECKING:  # pragma: no cover
    from stonks.screener.data import ScreenData

#: What a factor metric id starts with.
FACTOR_PREFIX = "factor:"


def factor_id_of(metric_id: str) -> str | None:
    """The factor id inside ``metric_id``, or ``None`` when it names none."""
    if not metric_id.startswith(FACTOR_PREFIX):
        return None
    return metric_id[len(FACTOR_PREFIX) :] or None


def is_factor_metric(metric_id: str) -> bool:
    """``metric_id`` names a factor of the library."""
    from stonks.factors.registry import factor_catalog

    factor = factor_id_of(metric_id)
    return factor is not None and factor in factor_catalog()


class FactorMetric(ScreenMetric):
    """A library factor read on the screen date. Built per factor id, so
    the registry does not list it among the built-in metrics."""

    unit = "ratio"

    def __init__(self, factor_id: str) -> None:
        from stonks.factors.registry import get_factor

        factor = get_factor(factor_id)
        self.factor_id = factor.id
        self.id = f"{FACTOR_PREFIX}{factor.id}"  # type: ignore[misc]
        self.label = factor.id  # type: ignore[misc]
        self.description = factor.description  # type: ignore[misc]
        group: MetricGroup = "fundamental" if factor.kind == "fundamental" else "price"
        self.group = group  # type: ignore[misc]

    def compute(self, data: ScreenData) -> dict[str, float]:
        from stonks.factors.registry import get_factor

        if not data.tickers:
            return {}
        when = datetime.combine(data.as_of, time())
        return get_factor(self.factor_id).values_at(data.lake, data.tickers, when)


@cache
def factor_metric(metric_id: str) -> FactorMetric:
    """The metric of ``factor:<id>`` (``KeyError`` when it names no factor)."""
    factor = factor_id_of(metric_id)
    if factor is None or not is_factor_metric(metric_id):
        raise KeyError(metric_id)
    return FactorMetric(factor)
