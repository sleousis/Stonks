"""Past trades from the data vendor: planned first, fetched by day, and a
plan without them says so plainly (REQ-LEAD-TICK-2)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from stonks.ingest.sources.base import (
    DataSourceError,
    PlanLacksDataError,
    QuotaExceededError,
)
from stonks.raw_trades.history import (
    HistoryRangeError,
    fetch_history,
    plan_fetch,
    session_windows,
)
from stonks.raw_trades.settings import RawTradeSettings
from stonks.raw_trades.store import RawTradeStore

TODAY = date(2026, 12, 25)
MONDAY = date(2026, 12, 21)


@dataclass(frozen=True)
class _Session:
    date: date
    open: datetime
    close: datetime


def _sessions(n: int = 3) -> list[_Session]:
    out = []
    for i in range(n):
        day = MONDAY + timedelta(days=i)
        opens = datetime(day.year, day.month, day.day, 14, 30, tzinfo=UTC)
        out.append(_Session(day, opens, opens + timedelta(hours=6, minutes=30)))
    return out


class _Vendor:
    """Three trades per window, and both ends of a window count, as the real
    vendor's do."""

    def __init__(self, fails: dict[date, Exception] | None = None, empty: bool = False) -> None:
        self.fails, self.empty = fails or {}, empty
        self.asked: list[tuple[datetime, datetime]] = []

    def fetch_trades(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame:
        self.asked.append((start, end))
        if start.date() in self.fails:
            raise self.fails[start.date()]
        stamps = [] if self.empty else [start, start + (end - start) / 2, end]
        return pd.DataFrame(
            {
                "timestamp": [s.replace(tzinfo=None) for s in stamps],
                "price": [100.0] * len(stamps),
                "size": [10.0] * len(stamps),
                "seq": [int(s.timestamp()) for s in stamps],
            }
        )


def _plan(store: RawTradeStore, settings: RawTradeSettings | None = None, n: int = 3, **volumes):
    sessions = _sessions(n)
    known = volumes.get("volumes", {s.date: 6_200_000.0 for s in sessions})
    return plan_fetch(
        "AAPL.US", sessions, known, store, settings or RawTradeSettings(), today=TODAY
    )


def test_a_session_is_asked_for_in_half_hours() -> None:
    windows = session_windows(_sessions(1)[0])
    assert len(windows) == 13
    assert windows[0][1] == windows[1][0]
    assert windows[-1][1] == _sessions(1)[0].close


def test_the_plan_says_days_calls_size_and_time(tmp_path: Path) -> None:
    plan = _plan(RawTradeStore(tmp_path))
    assert (len(plan.sessions), plan.calls, plan.held) == (3, 39, 0)
    assert plan.trades == pytest.approx(300_000, rel=0.01)
    assert plan.bytes == pytest.approx(2_400_000, rel=0.01)
    assert plan.seconds > 39
    assert plan.refused is None and plan.days_without_volume == 0


def test_a_day_without_a_stored_volume_is_named_as_a_guess(tmp_path: Path) -> None:
    plan = _plan(RawTradeStore(tmp_path), volumes={MONDAY: 6_200_000.0})
    assert plan.days_without_volume == 2


def test_days_here_already_cost_nothing(tmp_path: Path) -> None:
    store = RawTradeStore(tmp_path)
    settings = RawTradeSettings(dir=str(tmp_path))
    fetch_history(_plan(store, n=1), _Vendor(), store, settings)
    plan = _plan(store)
    assert (len(plan.sessions), plan.held, plan.calls) == (2, 1, 26)


def test_a_range_the_limits_cannot_hold_is_refused_in_plain_words(tmp_path: Path) -> None:
    store = RawTradeStore(tmp_path)
    too_long = _plan(store, RawTradeSettings(max_days=2))
    assert too_long.refused is not None and "room for 2 days" in too_long.refused
    assert too_long.refused_by == "days"
    too_big = _plan(store, RawTradeSettings(max_gb=0.001))
    assert too_big.refused is not None and "limit of 0.001 GB" in too_big.refused
    assert too_big.refused_by == "size"
    with pytest.raises(HistoryRangeError, match="room for 2 days"):
        fetch_history(too_long, _Vendor(), store, RawTradeSettings())


def test_today_and_an_empty_range_are_refused(tmp_path: Path) -> None:
    store = RawTradeStore(tmp_path)
    with pytest.raises(HistoryRangeError, match="no trading day"):
        plan_fetch("AAPL.US", [], {}, store, RawTradeSettings(), today=TODAY)
    with pytest.raises(HistoryRangeError, match="not complete yet"):
        plan_fetch("AAPL.US", _sessions(1), {}, store, RawTradeSettings(), today=MONDAY)


def test_each_day_is_stored_once_with_each_trade_once(tmp_path: Path) -> None:
    store, days = RawTradeStore(tmp_path), []
    result = fetch_history(
        _plan(store), _Vendor(), store, RawTradeSettings(dir=str(tmp_path)), on_day=days.append
    )
    assert result.days == days == store.days()
    # 13 windows share their ends: 13 starts, 13 middles and the last close
    assert result.trades == 3 * 27
    assert store.day_contents(MONDAY)[0].trades == 27
    assert result.stopped is None and not result.failed


def test_a_plan_without_history_ends_with_its_plain_sentence(tmp_path: Path) -> None:
    store, vendor = RawTradeStore(tmp_path), _Vendor({MONDAY: PlanLacksDataError("No history.")})
    result = fetch_history(_plan(store), vendor, store, RawTradeSettings())
    assert result.stopped == "No history."
    assert len(vendor.asked) == 1  # the next days would say the same
    assert store.days() == []


def test_a_used_up_allowance_keeps_the_days_it_has(tmp_path: Path) -> None:
    store = RawTradeStore(tmp_path)
    vendor = _Vendor({MONDAY + timedelta(days=1): QuotaExceededError("402")})
    result = fetch_history(_plan(store), vendor, store, RawTradeSettings())
    assert store.days() == [MONDAY]
    assert result.stopped is not None and "used up" in result.stopped


def test_one_bad_day_does_not_stop_the_others(tmp_path: Path) -> None:
    store = RawTradeStore(tmp_path)
    vendor = _Vendor({MONDAY + timedelta(days=1): DataSourceError("half an answer")})
    result = fetch_history(_plan(store), vendor, store, RawTradeSettings())
    assert result.failed == [MONDAY + timedelta(days=1)]
    assert store.days() == [MONDAY, MONDAY + timedelta(days=2)]


def test_a_day_without_trades_is_listed(tmp_path: Path) -> None:
    store = RawTradeStore(tmp_path)
    result = fetch_history(_plan(store, n=1), _Vendor(empty=True), store, RawTradeSettings())
    assert result.empty == [MONDAY] and store.days() == []


def test_the_size_limit_ends_a_fetch_that_outgrows_its_estimate(tmp_path: Path) -> None:
    store = RawTradeStore(tmp_path)
    tiny = RawTradeSettings(max_gb=0.000001)
    result = fetch_history(_plan(store), _Vendor(), store, tiny)
    assert len(result.days) == 1
    assert result.stopped is not None and "limit" in result.stopped


def test_a_cancel_stops_between_two_requests(tmp_path: Path) -> None:
    class _Stop(Exception):
        pass

    calls = 0

    def checkpoint() -> None:
        nonlocal calls
        calls += 1
        if calls > 3:
            raise _Stop

    store, vendor = RawTradeStore(tmp_path), _Vendor()
    with pytest.raises(_Stop):
        fetch_history(_plan(store), vendor, store, RawTradeSettings(), checkpoint=checkpoint)
    assert len(vendor.asked) == 2
