"""Strategies that fail on purpose, at module scope so worker processes can
import them (REQ-STRAT-XC-1)."""

from __future__ import annotations

from typing import Any

from stonks.core.types import Order
from stonks.sandbox import SandboxTimeout
from stonks.strategies._common import close_all_positions, equal_weight_new_picks
from stonks.strategies.examples.momentum import Momentum
from stonks.strategies.rule_based import RuleStrategy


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


class Planned(Momentum):
    """Picks each ticker of ``plan`` from its first day to its last, and
    raises on every ticker from ``breaks`` on."""

    parallel_scoring = False
    plan: dict[str, tuple[str, str]] = {}
    breaks = "9999"
    score = 0.1

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        day = f"{as_of:%Y-%m-%d}"
        if day >= self.breaks:
            raise ZeroDivisionError("broken")
        first, last = self.plan.get(ticker, ("9999", ""))
        return self.score if first <= day <= last else None

    def decide(self, my_picks, portfolio, prices, as_of):
        return equal_weight_new_picks(self.id, my_picks, portfolio, prices, as_of)


class QuitsUp(Planned):
    """Buys UP.US on 17 March and has no opinion on anything from 19 March."""

    id = "quits_up"
    plan = {"UP.US": ("2026-03-17", "2026-03-18")}


class MovesToFlat(Planned):
    """Held UP.US last week, and prefers FLAT.US since 16 March."""

    id = "moves_to_flat"
    plan = {"UP.US": ("2026-03-12", "2026-03-13"), "FLAT.US": ("2026-03-16", "2026-12-31")}


class BuysUpThenBreaks(Planned):
    """Buys UP.US on 17 March and cannot be scored the day it fills."""

    id = "buys_up_then_breaks"
    plan = {"UP.US": ("2026-03-17", "2026-12-31")}
    breaks = "2026-03-18"
    score = 0.2


class DropsUpTheNextDay(Planned):
    """Buys UP.US on 17 March with another strategy, and drops it the day after."""

    id = "drops_up_the_next_day"
    plan = {"UP.US": ("2026-03-17", "2026-03-17")}


class RulesRaiseOnDownFromFebruary(RuleStrategy):
    """A rule strategy that cannot score DOWN.US from February on. ``stop``
    is its stop-loss, as a part of the price paid."""

    parallel_scoring = False

    def __init__(self, stop: float | None) -> None:
        close = {"type": "indicator", "id": "close"}
        spec = {
            "version": 1,
            "name": "Everything with a price",
            "interval": "1d",
            "universe": {"asset_classes": ["equity"]},
            "indicators": [{"id": "close", "kind": "close"}],
            "entry": {"type": "compare", "left": close, "op": ">=", "right": close},
            "exit_when_entry_false": True,
            "rank": {"by": "close", "order": "desc"},
            "sizing": {"max_positions": 2, "allocation": 0.9},
            "risk": {} if stop is None else {"stop_loss_pct": stop},
        }
        super().__init__({"spec": spec})

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        if ticker == "DOWN.US" and f"{as_of:%Y-%m}" >= "2026-02":
            raise ZeroDivisionError("no volume")
        return super().estimate_return(ticker, as_of, lake)


class ShortsDownThenBuysUp(Momentum):
    """All of the book short DOWN.US in January. From February it raises on
    that name, and wants to be all long UP.US instead."""

    id = "shorts_down_then_buys_up"
    parallel_scoring = False
    supports_short = True

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        later = f"{as_of:%Y-%m}" >= "2026-02"
        if ticker == "DOWN.US":
            if later:
                raise ZeroDivisionError("no volume")
            return -0.1
        return 0.1 if later and ticker == "UP.US" else None

    def decide(self, my_picks, portfolio, prices, as_of):
        orders = close_all_positions(self.id, portfolio, as_of)
        picked = {t for _, t in my_picks}
        if set(portfolio.positions) == picked:
            return []
        for score, ticker in my_picks:
            side = "buy" if score > 0 else "sell"
            quantity = portfolio.total_value(prices) / prices[ticker]
            orders.append(Order(f"{as_of:%F}:{ticker}:{side}", ticker, side, quantity))
        return orders
