"""The screen metric registry: every concrete
:class:`~stonks.screener.metrics.base.ScreenMetric` subclass with an ``id``
in a :mod:`stonks.screener.metrics` module. Adding one is one new class;
no list is edited. Modules starting with ``_`` and ``base`` are skipped."""

from __future__ import annotations

from functools import cache

from stonks.core.discovery import discover_instances
from stonks.screener.metrics.base import ScreenMetric


@cache
def _metrics() -> dict[str, ScreenMetric]:
    from stonks.screener import metrics

    found = discover_instances(metrics, ScreenMetric, "id", require_key=False, what="screen metric")
    return dict(sorted(found.items()))


def metric_ids() -> list[str]:
    return list(_metrics())


def all_metrics() -> list[ScreenMetric]:
    return list(_metrics().values())


def metric_for(metric_id: str) -> ScreenMetric:
    try:
        return _metrics()[metric_id]
    except KeyError:
        raise KeyError(f"unknown metric {metric_id!r}; choose one of {metric_ids()}") from None
