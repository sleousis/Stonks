"""How often a strategy decides, in one word (REQ-LEAD-LIB-1).

:func:`trading_rhythm` reads it off the settings when they say it: the rule's
or the strategy's bar size, a ``rhythm``, a ``rebalance`` or the ``rebalance_months``. Otherwise
the class says it (:attr:`~stonks.strategies.base.BaseStrategy.decides`,
every day by default). A wrapper has the rhythm of the strategy inside it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from stonks.core.interval import Interval
from stonks.strategies.base import TradingRhythm

__all__ = ["trading_rhythm"]

_BY_MONTHS: dict[int, TradingRhythm] = {
    12: "monthly",
    4: "quarterly",
    2: "half_yearly",
    1: "yearly",
}
_SETTINGS: dict[str, TradingRhythm] = {
    "daily": "daily",
    "weekly": "weekly",
    "monthly": "monthly",
    "quarterly": "quarterly",
    "yearly": "yearly",
    "never": "once",
}


def trading_rhythm(strategy: Any) -> TradingRhythm:
    """The rhythm of a strategy built with its settings."""
    from stonks.strategies._wrapping import InnerStrategyWrapper

    while isinstance(strategy, InnerStrategyWrapper):
        strategy = strategy.inner
    params: Mapping[str, Any] = getattr(strategy, "params", None) or {}
    spec = params.get("spec")
    for given in (spec if isinstance(spec, Mapping) else {}, params):
        said = _SETTINGS.get(str(given.get("rhythm") or given.get("rebalance")))
        if said is not None:
            return said
        if given.get("interval") and Interval.parse(given["interval"]).is_intraday:
            return "intraday"
        months = given.get("rebalance_months")
        if months:
            count = len({m for m in str(months).split(",") if m.strip()})
            return _BY_MONTHS.get(count, "monthly")
    return getattr(strategy, "decides", "daily")
