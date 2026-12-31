"""What goes to a rented machine: the run and the bars it needs
(REQ-LEAD-RENT-4)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from stonks.lab.parallel import LakeSnapshot
from stonks.store.lake import DuckDBLake

#: The parts of a lab run request that say what to run. Anything else of a
#: request (its owner, a universe's id, a note) stays at home.
RUN_FIELDS = frozenset(
    {
        "class_path",
        "strategy",
        "params",
        "universe",
        "start",
        "end",
        "interval",
        "tuner",
        "tuner_options",
        "objective",
        "budget",
        "train_ratio",
        "seed",
        "survival_tests",
        "preset",
        "benchmark",
    }
)


def run_order(request: Mapping[str, Any]) -> dict[str, Any]:
    """The run without anything about a person."""
    return {k: v for k, v in request.items() if k in RUN_FIELDS}


def run_lake(lake: DuckDBLake, tickers: Sequence[str], *, end: date) -> LakeSnapshot:
    """A lake with only ``tickers`` and their bars up to ``end``. Close it
    when it was sent."""
    return LakeSnapshot.build(lake, list(dict.fromkeys(tickers)), end=end)
