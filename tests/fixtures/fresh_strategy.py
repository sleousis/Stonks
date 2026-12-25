"""A rule strategy as the trading run uses it (REQ-FLOW-BLOCK-18)."""

from __future__ import annotations

from typing import Any

from stonks.core.types import Order
from stonks.strategies.rule_based import RuleStrategy


class FreshEachBar:
    """A new :class:`RuleStrategy` for every decision, which remembers
    nothing of the days before. It must trade like one that never stopped."""

    id = RuleStrategy.id
    applicable_asset_classes = ("equity",)

    def __init__(self, spec: dict[str, Any]) -> None:
        self._spec = spec
        self._bar: Any = None
        self._now = RuleStrategy({"spec": spec})

    def _at(self, as_of: Any) -> RuleStrategy:
        if as_of != self._bar:
            self._bar, self._now = as_of, RuleStrategy({"spec": self._spec})
        return self._now

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        return self._at(as_of).estimate_return(ticker, as_of, lake)

    def decide(self, my_picks: Any, portfolio: Any, prices: Any, as_of: Any) -> list[Order]:
        return self._at(as_of).decide(my_picks, portfolio, prices, as_of)
