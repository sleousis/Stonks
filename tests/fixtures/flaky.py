"""Strategies that fail on purpose, at module scope so worker processes can
import them (REQ-STRAT-XC-1)."""

from __future__ import annotations

from typing import Any

from stonks.sandbox import SandboxTimeout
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


class RaisesOnDownInAWorker(RaisesOnDown):
    """The same, scored in worker processes."""

    id = "raises_on_down_in_a_worker"
    parallel_scoring = True


class RaisesOnUpFromFebruary(Momentum):
    """``Momentum`` that buys UP.US, then raises on it while it is held."""

    id = "raises_on_up_from_february"
    parallel_scoring = False

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        if ticker == "UP.US" and f"{as_of:%Y-%m}" >= "2026-02":
            raise ZeroDivisionError("no volume")
        return super().estimate_return(ticker, as_of, lake)


class WorkerDiesOnDown(Momentum):
    """``Momentum`` whose sandbox worker is stopped on one ticker, so the
    tickers after it cannot be scored either."""

    id = "worker_dies_on_down"
    parallel_scoring = False

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        if ticker == "DOWN.US":
            raise SandboxTimeout("the call passed its time limit")
        return super().estimate_return(ticker, as_of, lake)


class WorkerDiesOnDownInAWorker(WorkerDiesOnDown):
    id = "worker_dies_on_down_in_a_worker"
    parallel_scoring = True
