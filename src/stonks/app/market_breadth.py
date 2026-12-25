"""Market breadth for the Today card (roadmap 23.14), served time-bounded
(P49).

Why: on the owner's full lake breadth measured every ``equity`` row, about
320,000 names with European funds, ETFs and delisted names, and listed each
one's bar folder on the request thread. No request ever finished, and each
dashboard load held one more API worker thread for good.

- **Who is measured** (:func:`breadth_members`): a stored universe when
  ``[breadth] universe_id`` is set, else the stored ``members_index`` (the
  S&P 500) on the day, else the common stocks listed on
  ``stock_exchanges`` with a bar in the last ``recent_days``. One query
  over ``instruments`` and the ``bar_series`` index.
- **How the bars are read** (:func:`read_closes`): one scan over the
  partition files the ``bar_partitions`` index names for the window
  (``DuckDBLake.prices_window``), never a folder listing per ticker.
- **How it is served** (:class:`BreadthReader`): the route waits at most
  ``wait_seconds`` for a fresh value, then answers with the last known one
  and its age while one background refresh goes on. With no value yet it
  answers ``computing``, and ``failed`` with the reason when the read
  failed. A prices ingest makes the value stale and starts the refresh
  (``refresh``), so the first view after it is warm.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any, Literal, cast

import duckdb
import pandas as pd
from pydantic import BaseModel, Field, computed_field

from stonks.app.last_known import LastKnown
from stonks.breadth import Breadth, BreadthSettings
from stonks.breadth.settings import US_EXCHANGES
from stonks.logging import get_logger
from stonks.store.bars import prices_relation
from stonks.store.corporate_actions import volume_in_todays_shares

_log = get_logger(__name__)

BreadthStatus = Literal["ready", "computing", "failed"]

#: What people read when a measurement failed. The raw error goes to the log.
BREADTH_FAILED = "breadth could not be measured"

STOCK_RULE_LABEL = "US common stocks with recent prices"
#: Days with their own cached value (the latest day is one of them).
MAX_DAYS = 8


class BreadthView(BaseModel):
    status: BreadthStatus = Field(
        description=(
            "ready: breadth holds a value (maybe refreshing). computing: the first value "
            "is being measured. failed: it could not be measured, see error."
        )
    )
    universe: str | None = Field(description="What was measured, in words; null until measured.")
    breadth: Breadth | None = Field(description="Null until the first value is measured.")
    age_seconds: float | None = Field(description="Seconds since the value was measured.")
    refreshing: bool = Field(description="A newer value is being measured.")
    error: str | None = Field(description="Why the last measurement failed, when it did.")
    running_seconds: float | None = Field(
        description="Seconds the running measurement has taken so far."
    )
    expected_seconds: float = Field(
        description="How long a measurement takes: the last one, or an estimate before any."
    )

    @computed_field(
        description="The last day with bars behind the value; null until measured "
        "(REQ-API-CORE-18)."
    )
    @property
    def data_as_of(self) -> date | None:
        return self.breadth.as_of if self.breadth is not None else None


@dataclass(frozen=True)
class BreadthResult:
    universe: str
    breadth: Breadth
    #: Seconds the measurement took.
    seconds: float
    #: When the measurement started (the reader's clock), set by the reader.
    started_at: float | None = None


Compute = Callable[[date | None], BreadthResult]


class BreadthReader:
    """One :class:`LastKnown` per day asked for (``None``: the latest day),
    at most ``max_days`` of them, and one measurement at a time across all
    of them."""

    def __init__(
        self,
        compute: Compute,
        *,
        wait_seconds: float,
        fresh_seconds: float,
        first_run_seconds: float,
        max_days: int = MAX_DAYS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._compute = compute
        self._wait = wait_seconds
        self._fresh = fresh_seconds
        self._first_run = first_run_seconds
        self._max_days = max_days
        self._clock = clock
        self._lock = threading.Lock()
        #: Measurements share the lake: one runs at a time.
        self._measure = threading.Lock()
        self._days: OrderedDict[date | None, LastKnown[BreadthResult]] = OrderedDict()
        #: When the prices last changed: a value read before is stale.
        self._changed_at: float | None = None
        self._last_seconds: float | None = None

    def configure(self, *, wait_seconds: float, fresh_seconds: float, first_run: float) -> None:
        """Follow the current ``[breadth]`` settings (console overrides)."""
        self._fresh = fresh_seconds
        self._first_run = first_run
        if wait_seconds != self._wait:
            with self._lock:
                self._wait = wait_seconds
                self._days.clear()

    def get(self, as_of: date | None) -> BreadthView:
        """What is known for ``as_of`` within ``wait_seconds``. Never
        raises and never waits longer."""
        cache = self._cache(as_of)
        if cache is None:
            return self._view(None, None, error="too many days are being measured; try again")
        try:
            reading = cache.get(lambda: self._run(as_of), fresh_for=self._fresh_for(cache))
        except Exception:  # the first measurement failed: say so, retry next time
            # ``last_known`` logs the raw error: it can name files (REQ-DATA-SURF-14)
            return self._view(None, cache, error=BREADTH_FAILED)
        error = None if reading.error is None else BREADTH_FAILED
        return self._view(reading.value, cache, age=reading.age_seconds, error=error)

    def refresh(self) -> bool:
        """The prices changed: values measured before are stale, and the
        latest day is measured again in the background now. True when a
        measurement runs now. One that started before this call does not
        count: the next view measures again."""
        with self._lock:
            self._changed_at = self._clock()
        cache = self._cache(None)
        return cache is not None and cache.start(lambda: self._run(None))

    def wait_idle(self, timeout: float) -> bool:
        """Tests: wait for every running measurement to end."""
        with self._lock:
            caches = list(self._days.values())
        return all(c.wait_idle(timeout) for c in caches)

    def kept_days(self) -> int:
        with self._lock:
            return len(self._days)

    # ---- internals -----------------------------------------------------------------

    def _cache(self, as_of: date | None) -> LastKnown[BreadthResult] | None:
        with self._lock:
            cache = self._days.get(as_of)
            if cache is not None:
                self._days.move_to_end(as_of)
                return cache
            if len(self._days) >= self._max_days and not self._evict():
                return None
            name = "breadth" if as_of is None else f"breadth-{as_of.isoformat()}"
            cache = LastKnown[BreadthResult](name, wait_seconds=self._wait, clock=self._clock)
            self._days[as_of] = cache
            return cache

    def _evict(self) -> bool:
        """Under the lock: drop the least recently asked idle day (never the
        latest day). False when every one is measuring."""
        for key, cache in self._days.items():
            if key is not None and cache.peek().running_seconds is None:
                del self._days[key]
                return True
        return False

    def _fresh_for(self, cache: LastKnown[BreadthResult]) -> float:
        """``fresh_for`` for this read: 0 when the value predates a prices
        change, so it is measured again."""
        value = cache.peek().value
        with self._lock:
            changed = self._changed_at
        if changed is not None and value is not None:
            started = value.started_at if value.started_at is not None else float("-inf")
            if started < changed:
                return 0.0
        return self._fresh

    def _run(self, as_of: date | None) -> BreadthResult:
        with self._measure:
            started = self._clock()
            result = replace(self._compute(as_of), started_at=started)
        self._last_seconds = result.seconds
        _log.info(
            "breadth.measured",
            as_of=None if as_of is None else as_of.isoformat(),
            universe=result.universe,
            members=result.breadth.members,
            seconds=round(result.seconds, 3),
        )
        return result

    def _view(
        self,
        value: BreadthResult | None,
        cache: LastKnown[BreadthResult] | None,
        *,
        age: float | None = None,
        error: str | None = None,
    ) -> BreadthView:
        known = cache.peek() if cache is not None else None
        running = known.running_seconds if known is not None else None
        if value is None and known is not None and known.value is not None:
            # the measurement ended after the wait: serve what it found
            value, age = known.value, known.age_seconds
        expected = self._last_seconds if self._last_seconds is not None else self._first_run
        if value is None:
            status: BreadthStatus = "computing" if running is not None else "failed"
            if status == "failed" and error is None:
                error = BREADTH_FAILED
        else:
            status = "ready"
        return BreadthView(
            status=status,
            universe=value.universe if value else None,
            breadth=value.breadth if value else None,
            age_seconds=None if age is None else round(age, 1),
            refreshing=running is not None and value is not None,
            error=error,
            running_seconds=None if running is None else round(running, 1),
            expected_seconds=round(expected, 1),
        )


# ---- members and bars ------------------------------------------------------------------


def breadth_members(lake: Any, settings: BreadthSettings, day: date) -> tuple[list[str], str]:
    """The tickers to measure on ``day`` and what they are, in words."""
    if settings.universe_id:
        members = sorted(lake.members_as_of(settings.universe_id, day))
        return members, f"universe {settings.universe_id}"
    if settings.members_index:
        members = _index_members(lake, settings.members_index, day)
        if members:
            return [t for t in members if t != settings.index], _index_label(settings.members_index)
    return _common_stocks(lake, settings, day), _stock_label(settings)


def _index_members(lake: Any, index_id: str, day: date) -> list[str]:
    from stonks.app.indices import members_on
    from stonks.universes import UniverseStore

    history = UniverseStore(lake).index_history(index_id)
    return [] if history is None else members_on(history, day)


def _index_label(index_id: str) -> str:
    from stonks.universes.index_catalog import default_name, index_offers

    names = {o.index_id: o.name for o in reversed(index_offers())}
    return f"the {names.get(index_id) or default_name(index_id)}"


def _stock_label(settings: BreadthSettings) -> str:
    if settings.stock_exchanges == US_EXCHANGES:
        return STOCK_RULE_LABEL
    return f"common stocks on {', '.join(settings.stock_exchanges)} with recent prices"


def _common_stocks(lake: Any, settings: BreadthSettings, day: date) -> list[str]:
    """Common stocks listed on ``stock_exchanges`` with a bar in the
    ``recent_days`` up to ``day``: one query over ``instruments`` and the
    ``bar_series`` index (or the ``prices`` table on a DuckDB lake). A
    stock without a stored type counts; funds with a holdings list, the
    index and anything typed fund or ETF do not."""
    since = day - timedelta(days=settings.recent_days)
    exchanges = [e.upper() for e in settings.stock_exchanges]
    where = [
        "coalesce(i.asset_class, 'equity') = 'equity'",
        "coalesce(i.security_type, 'common_stock') = 'common_stock'",
        "(upper(i.exchange) = ANY(?) OR (i.exchange IS NULL"
        " AND upper(regexp_extract(i.id, '\\.([^.]+)$', 1)) = ANY(?)))",
        "i.id NOT IN (SELECT DISTINCT fund FROM fund_holdings)",
        "i.id IS DISTINCT FROM ?",
    ]
    params: list[Any] = [exchanges, exchanges, settings.index]
    join = ""
    if _bar_index_ready(lake):
        join = " JOIN bar_series s ON s.ticker = i.id AND s.interval = '1d'"
        where.append("s.last_bar >= ? AND s.first_bar < ?")
        params += [_midnight(since), _midnight(day + timedelta(days=1))]
    elif getattr(lake, "bar_backend", "duckdb") == "duckdb":
        where.append("i.id IN (SELECT DISTINCT ticker FROM prices WHERE date BETWEEN ? AND ?)")
        params += [since, day]
    else:  # a Parquet lake without its index: no whole-store scan, listed names only
        where.append("NOT coalesce(i.is_delisted, false)")
    df = lake.sql(f"SELECT i.id FROM instruments i{join} WHERE {' AND '.join(where)}", params)
    return sorted(str(t) for t in df["id"])


def read_closes(lake: Any, tickers: list[str], start: date, end: date) -> pd.DataFrame:
    """``ticker, date, close, volume`` (adjusted closes) of ``tickers`` in
    ``(start, end]``, in one scan over the window's partition files."""
    if not tickers:
        return pd.DataFrame(columns=["ticker", "date", "close", "volume"])
    sql = (
        "SELECT ticker, date, COALESCE(adj_close, close) AS close, volume FROM {rel}"
        " WHERE ticker = ANY(?) AND date > ? AND date <= ? ORDER BY ticker, date"
    )
    params = [tickers, start, end]
    window = getattr(lake, "prices_window", None)
    if callable(window):
        try:
            return lake.sql(sql.format(rel=window(tickers, start, end)), params)
        except duckdb.IOException as exc:  # the index names a file the disk lost
            _log.warning("breadth.window_read_failed", error=str(exc))
    return lake.sql(sql.format(rel=prices_relation(lake, tickers)), params)


def index_closes(lake: Any, ticker: str, start: date, end: date) -> pd.DataFrame:
    """:func:`read_closes` of the index, with its volume in today's shares: a
    distribution day compares a day's volume with the day before, and a split
    between them is no buying or selling."""
    frame = read_closes(lake, [ticker], start, end)
    return volume_in_todays_shares(lake, ticker, frame, cast(pd.Series, frame["date"]))


def _bar_index_ready(lake: Any) -> bool:
    ready = getattr(lake, "bar_series_ready", None)
    return bool(ready()) if callable(ready) else False


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day)
