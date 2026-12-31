"""A short-lived, in-process cache of screen results (roadmap 20.11).

The key is the spec (as canonical JSON, so field order and defaults do not
matter), the as-of date and a stamp of the lake's data (:func:`data_stamp`).
A result is reused for ``ttl_seconds`` at most, and a write of bars,
statements or the other inputs a screen reads changes the stamp, so the
next run reads the lake again (REQ-UNIV-SCR-13). Each result was computed
with only the data known on its date (P12), and the cache never changes
the date a result belongs to.
"""

from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import date
from typing import TYPE_CHECKING, Any

from stonks.logging import get_logger
from stonks.screener.engine import ScreenResult
from stonks.screener.spec import ScreenSpec

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake

__all__ = ["ScreenCache", "cache_key", "data_stamp"]

_log = get_logger("stonks.screener.cache")

#: What a screen reads, with a column whose newest value moves on a write.
#: ``bar_series_writes`` records every bar write, whichever store holds the
#: bars (lake migration 031). A statement upsert adds a row or a version.
_STAMP_TABLES: tuple[tuple[str, str | None], ...] = (
    ("bar_series_writes", "written_at"),
    ("income_statement", None),
    ("income_statement_versions", "known_at"),
    ("balance_sheet", None),
    ("balance_sheet_versions", "known_at"),
    ("market_cap_history", "date"),
    ("dividends", "ex_date"),
    ("stock_splits", "date"),
    ("earnings_calendar_versions", "known_at"),
    ("dividend_calendar_versions", "known_at"),
    ("calendar_withdrawals", "withdrawn_at"),
    ("calendar_withdrawals", "relisted_at"),
    ("instrument_sector_versions", "known_at"),
    ("fx_rates", "observation_date"),
)


def data_stamp(lake: DuckDBLake) -> str:
    """A short text that changes when bars, statements, market caps,
    dividends, splits, calendar events, sector labels or FX rates are written
    (REQ-UNIV-SCR-13).
    Row counts and the newest stamp of each table: whole-table aggregates
    DuckDB answers from its column statistics, so it stays cheap."""
    parts: list[Any] = []
    for table, column in _STAMP_TABLES:
        newest = f", max({column})" if column else ""
        try:
            row = lake.con.execute(f"SELECT count(*){newest} FROM {table}").fetchone()
        except Exception as exc:  # an older lake without the table
            _log.debug("screener.stamp_table_missing", table=table, error=str(exc))
            row = None
        parts.append([table, *(str(v) for v in (row or ()))])
    return json.dumps(parts)


def cache_key(spec: ScreenSpec, as_of: date, stamp: str = "") -> str:
    body = spec.model_dump(mode="json")
    return json.dumps({"spec": body, "as_of": as_of.isoformat(), "stamp": stamp}, sort_keys=True)


class ScreenCache:
    """Thread safe. The oldest entry goes when ``max_entries`` is reached
    (a hit counts as use). ``ttl_seconds`` of 0 keeps nothing."""

    def __init__(
        self,
        ttl_seconds: float,
        max_entries: int,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._max = max_entries
        self._clock = clock
        self._items: OrderedDict[str, tuple[float, ScreenResult]] = OrderedDict()
        self._lock = threading.Lock()

    def __len__(self) -> int:
        with self._lock:
            self._expire()
            return len(self._items)

    def get(self, spec: ScreenSpec, as_of: date, *, stamp: str = "") -> ScreenResult | None:
        key = cache_key(spec, as_of, stamp)
        with self._lock:
            self._expire()
            item = self._items.get(key)
            if item is None:
                return None
            self._items.move_to_end(key)
            return item[1]

    def put(self, spec: ScreenSpec, as_of: date, result: ScreenResult, *, stamp: str = "") -> None:
        if self._ttl <= 0:
            return
        key = cache_key(spec, as_of, stamp)
        with self._lock:
            self._items[key] = (self._clock() + self._ttl, result)
            self._items.move_to_end(key)
            while len(self._items) > self._max:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def _expire(self) -> None:
        now = self._clock()
        for key in [k for k, (expires, _) in self._items.items() if expires <= now]:
            del self._items[key]
