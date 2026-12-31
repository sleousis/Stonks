"""A ranking strategy with and without its separate sell rank
(REQ-LEAD-RANK-12, P2, P23).

A strategy that buys above one rank and sells only below a lower one trades
less. The test backtests the fitted strategy and the same strategy without
the gap (``without_rank_gap()``) on the same window, names and costs, and
its result shows turnover, cost and yearly return for both. It is for
information and never fails a run.

The runner adds it to every run of a strategy whose sell rank is below its
buy rank, whatever preset was asked for. The strategy with the gap is the
run's winner, so it is a trial already. The runner scores the one without
the gap as one more trial of the run (``LabRunner``), before any count of
trials is read.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal

from stonks.core.protocols import Strategy, SurvivalReport
from stonks.lab.backtesting import run_backtest

__all__ = ["RankGapTest", "gap_twin"]

_WINDOWS = ("val", "full")


def gap_twin(strategy: Any) -> Any | None:
    """The same strategy without its rank gap, ``None`` when it has none."""
    make = getattr(strategy, "without_rank_gap", None)
    return make() if callable(make) else None


class RankGapTest:
    id = "rank_gap"

    option_help: ClassVar[dict[str, str]] = {
        "window": "Which data to test on: val is the held-out window, full is all of it.",
    }

    def __init__(self, window: Literal["val", "full"] = "val") -> None:
        if window not in _WINDOWS:
            raise ValueError(f"window must be one of {_WINDOWS}, got {window!r}")
        self._window = window

    def run(self, strategy: Strategy, context: Any) -> SurvivalReport:
        twin = gap_twin(strategy)
        if twin is None:
            return SurvivalReport(self.id, True, {}, "n/a: the strategy has no separate sell rank")
        window = context.val_window if self._window == "val" else context.full_window
        metrics: dict[str, float] = {}
        for label, one in (("gap", strategy), ("no_gap", twin)):
            report = run_backtest(one, context, window, benchmark=None)
            stats = report.trade_stats
            metrics[f"{label}_turnover"] = float(stats.turnover_annual) if stats else 0.0
            metrics[f"{label}_cost"] = float(stats.cost_drag_annual) if stats else 0.0
            metrics[f"{label}_cagr"] = float(report.cagr)
        notes = (
            "With the separate sell rank the book traded "
            f"{metrics['gap_turnover']:.1f} times its size a year, paid "
            f"{metrics['gap_cost']:.2%} in costs and returned {metrics['gap_cagr']:+.2%}. "
            f"Without it: {metrics['no_gap_turnover']:.1f} times, "
            f"{metrics['no_gap_cost']:.2%} and {metrics['no_gap_cagr']:+.2%}."
        )
        return SurvivalReport(self.id, True, metrics, notes)
