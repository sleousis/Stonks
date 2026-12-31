"""The screen metric registry: every concrete
:class:`~stonks.screener.metrics.base.ScreenMetric` subclass with an ``id``
in a :mod:`stonks.screener.metrics` module. Adding one is one new class;
no list is edited. Modules starting with ``_`` and ``base`` are skipped.

Any factor of the factor library is a metric too, as ``factor:<id>``
(:mod:`stonks.screener.factor_metric`, REQ-UNIV-SCR-6). Those are not
listed by :func:`metric_ids`, which names the built-in metrics."""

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


def is_known(metric_id: str) -> bool:
    """A built-in metric, ``factor:<id>`` of a library factor or
    ``factor:rks_...`` of a saved ranking system."""
    from stonks.screener.factor_metric import is_factor_metric, ranking_ref_of

    return (
        metric_id in _metrics()
        or is_factor_metric(metric_id)
        or ranking_ref_of(metric_id) is not None
    )


def metric_for(metric_id: str) -> ScreenMetric:
    found = _metrics().get(metric_id)
    if found is not None:
        return found
    from stonks.screener.factor_metric import factor_metric

    try:
        return factor_metric(metric_id)
    except KeyError:
        raise KeyError(
            f"unknown metric {metric_id!r}; choose one of {metric_ids()} or factor:<factor id>"
        ) from None
