"""Any factor of the factor library as a screen metric (REQ-UNIV-SCR-6).

A screen names a library factor as ``factor:<id>`` (``factor:ROC20``,
``factor:piotroski_f``). The value is the factor's at the close of the
screen date, from the data known on it (P12), the same number its tear
sheet and the factor bench read. One source of truth (P44): the screener
never copies a factor's formula.

A saved ranking system is a metric too, as ``factor:rks_...@3``
(REQ-LEAD-RANK-2). The screen's spec carries the system written out whole
(``ScreenSpec.rankings``), so the screen, its alerts and a universe made from
it keep the version they were saved with. Its score ranks the screen's
candidates against each other.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import cache
from typing import TYPE_CHECKING

from stonks.screener.metrics.base import MetricGroup, ScreenMetric

if TYPE_CHECKING:  # pragma: no cover
    from stonks.factors.base import Factor
    from stonks.screener.data import ScreenData

#: What a factor metric id starts with.
FACTOR_PREFIX = "factor:"


def factor_id_of(metric_id: str) -> str | None:
    """The factor id inside ``metric_id``, or ``None`` when it names none."""
    if not metric_id.startswith(FACTOR_PREFIX):
        return None
    return metric_id[len(FACTOR_PREFIX) :] or None


def ranking_ref_of(metric_id: str) -> tuple[str, int | None] | None:
    """``(id, version)`` when ``metric_id`` names a saved ranking system."""
    from stonks.factors.ranking_ref import ranking_ref

    factor = factor_id_of(metric_id)
    return None if factor is None else ranking_ref(factor)


def is_factor_metric(metric_id: str) -> bool:
    """``metric_id`` names a factor of the library."""
    from stonks.factors.registry import factor_catalog

    factor = factor_id_of(metric_id)
    return factor is not None and factor in factor_catalog()


class FactorMetric(ScreenMetric):
    """A factor read on the screen date. Built per factor, so the registry
    does not list it among the built-in metrics."""

    unit = "ratio"

    def __init__(self, factor: Factor) -> None:
        self._factor = factor
        self.id = f"{FACTOR_PREFIX}{factor.id}"  # type: ignore[misc]
        self.label = factor.id  # type: ignore[misc]
        self.description = factor.description  # type: ignore[misc]
        group: MetricGroup = "fundamental" if factor.kind == "fundamental" else "price"
        self.group = group  # type: ignore[misc]

    @property
    def factor(self) -> Factor:
        return self._factor

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.values_of(self._factor)


@cache
def factor_metric(metric_id: str) -> FactorMetric:
    """The metric of ``factor:<id>`` (``KeyError`` when it names no factor)."""
    factor = factor_id_of(metric_id)
    if factor is None or not is_factor_metric(metric_id):
        raise KeyError(metric_id)
    from stonks.factors.registry import get_factor

    return FactorMetric(get_factor(factor))


def ranking_metric(metric_id: str, rankings: Mapping[str, str]) -> FactorMetric | None:
    """The metric of a ranking system from the frozen texts of a screen,
    ``None`` when ``metric_id`` names no ranking system."""
    from stonks.factors.registry import resolve_factor

    if ranking_ref_of(metric_id) is None:
        return None
    text = rankings.get(factor_id_of(metric_id) or "")
    if text is None:
        raise KeyError(f"this screen names the ranking system {metric_id!r} without its factors")
    return FactorMetric(resolve_factor(text))
