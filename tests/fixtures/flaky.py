"""Strategies that fail on purpose, at module scope so worker processes can
import them (REQ-STRAT-XC-1)."""

from __future__ import annotations

from typing import Any

from stonks.strategies.examples.momentum import Momentum


class RaisesOnDown(Momentum):
    """``Momentum`` that raises on one ticker, every time."""

    id = "raises_on_down"
    parallel_scoring = False

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        if ticker == "DOWN.US":
            raise ZeroDivisionError("no volume")
        return super().estimate_return(ticker, as_of, lake)


class RaisesOnAll(Momentum):
    id = "raises_on_all"

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        raise ZeroDivisionError("broken")
