"""When a case counts (REQ-LEAD-SPEED-2).

A case counts only when every engine ran it, all made the same trades and
all ended within 0.01% of the same value under the same cost rule.
Anything else is published as Not comparable with the reason, and its
times are shown but never ranked.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from tools.engine_bench.rule import Trade

#: Largest spread of final values, as a share of the smallest, that still
#: counts as the same result.
VALUE_TOLERANCE = 0.0001


def trade_digest(trades: Iterable[Trade]) -> str:
    """SHA-256 of the sorted trades, quantities to 6 decimals: two engines
    made the same trades when their digests match."""
    h = hashlib.sha256()
    for t in sorted(trades):
        h.update(f"{t.timestamp}|{t.ticker}|{t.side}|{t.quantity:.6f}\n".encode())
    return h.hexdigest()


@dataclass(frozen=True)
class EngineResult:
    """One engine's run of one case, as the parent process records it."""

    engine: str
    status: str  # "ran" or "not_run"
    reason: str = ""
    version: str = ""
    seconds: float | None = None
    bars_per_second: float | None = None
    peak_memory_mb: float | None = None
    #: One per trial.
    final_values: tuple[float, ...] = ()
    trade_count: int = 0
    trade_digest: str = ""


@dataclass(frozen=True)
class Verdict:
    comparable: bool
    reason: str


def compare(results: Mapping[str, EngineResult], required: Sequence[str]) -> Verdict:
    """The verdict for one case over the ``required`` engines."""
    if len(required) < 2:
        return Verdict(False, "a comparison needs at least two engines")
    missing = [name for name in required if name not in results]
    if missing:
        return Verdict(False, f"{', '.join(missing)} not run")
    for name in required:
        result = results[name]
        if result.status != "ran":
            return Verdict(False, f"{name} did not run: {result.reason}")
        if not result.final_values:
            return Verdict(False, f"{name} reported no final value")
    first = results[required[0]]
    for name in required[1:]:
        other = results[name]
        if len(other.final_values) != len(first.final_values):
            return Verdict(False, f"{name} ran another number of trials than {first.engine}")
        if other.trade_digest != first.trade_digest:
            return Verdict(
                False,
                f"{name} made other trades than {first.engine} "
                f"({other.trade_count} against {first.trade_count})",
            )
    worst = 0.0
    for trial in range(len(first.final_values)):
        values = [results[name].final_values[trial] for name in required]
        low, high = min(values), max(values)
        if low <= 0:
            return Verdict(False, f"a final value of trial {trial + 1} is not positive")
        worst = max(worst, high / low - 1.0)
    if worst > VALUE_TOLERANCE:
        return Verdict(
            False, f"final values differ by {worst:.4%}, more than {VALUE_TOLERANCE:.2%}"
        )
    return Verdict(True, f"same {first.trade_count} trades, final values within {worst:.5%}")
