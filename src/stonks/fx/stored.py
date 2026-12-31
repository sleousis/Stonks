"""One stored FX rate, for a caller that holds no lake.

A broker adapter asks for a rate when the broker itself has no quote (an
IBKR login without currency market data). It opens the lake only then, for
that one read. A rate too old to measure a limit with (``fx/freshness.py``),
a missing file or a lake another process holds is no rate: the caller then
refuses, as it does with no quote.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import duckdb

from stonks.core.clock import SYSTEM_CLOCK, Clock, today
from stonks.fx.freshness import convert_fresh
from stonks.fx.rates import load_fx_rates
from stonks.logging import get_logger

__all__ = ["RateLookup", "stored_rate_lookup"]

#: ``(source, target)`` to units of ``target`` per one ``source``.
RateLookup = Callable[[str, str], float | None]

_log = get_logger("stonks.fx.stored")


def stored_rate_lookup(lake_path: str | Path, clock: Clock = SYSTEM_CLOCK) -> RateLookup:
    """The rate the lake at ``lake_path`` holds for today. Never raises."""
    path = Path(lake_path)

    def rate(source: str, target: str) -> float | None:
        try:
            value, problem = _read(path, source, target, clock)
        except Exception as exc:
            value, problem = None, f"{type(exc).__name__}: {exc}"
        if value is None:
            _log.warning("fx.stored_rate_unavailable", source=source, target=target, error=problem)
        return value

    return rate


def _read(path: Path, source: str, target: str, clock: Clock) -> tuple[float | None, str | None]:
    from stonks.store.lake import DuckDBLake

    if not path.is_file():
        return None, "there is no lake file"
    try:
        lake = DuckDBLake(path, read_only=True)
    except duckdb.ConnectionException:
        # this process already holds it for writing, and DuckDB wants every
        # connection of one process opened the same way
        lake = DuckDBLake(path)
    with lake:
        return convert_fresh(
            load_fx_rates(lake, (source, target)), 1.0, source, target, today(clock)
        )
