"""P49 for the market breadth card: the read is time-bounded, served from
its last known value with its age, refreshed by one thread at a time, and
made stale by a prices ingest. A stalled lake read never piles up threads."""

from __future__ import annotations

import threading
import time
from datetime import date

import pandas as pd
import pytest

from stonks.app.market_breadth import BREADTH_FAILED, BreadthReader, BreadthResult
from stonks.breadth import BreadthSettings, market_breadth

WAIT = 10.0


def _result(label: str = "the S&P 500", seconds: float = 0.5) -> BreadthResult:
    empty = pd.DataFrame(columns=["ticker", "date", "close"])
    return BreadthResult(
        universe=label,
        breadth=market_breadth(empty, None, settings=BreadthSettings()),
        seconds=seconds,
    )


def _reader(compute, **kw) -> BreadthReader:
    kw.setdefault("wait_seconds", 0.05)
    kw.setdefault("fresh_seconds", 900.0)
    kw.setdefault("first_run_seconds", 20.0)
    return BreadthReader(compute, **kw)


def _refresh_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name.startswith("stonks-refresh-breadth")]


def test_a_fast_compute_is_served_ready():
    reader = _reader(lambda as_of: _result(), wait_seconds=1.0)
    view = reader.get(None)
    assert view.status == "ready"
    assert view.universe == "the S&P 500"
    assert view.breadth is not None
    assert view.refreshing is False and view.error is None
    assert view.age_seconds is not None and view.age_seconds < 1.0
    assert view.expected_seconds == pytest.approx(0.5)


def test_a_stalled_compute_answers_at_once_and_starts_one_thread():
    release = threading.Event()
    calls: list[date | None] = []

    def stalled(as_of: date | None) -> BreadthResult:
        calls.append(as_of)
        release.wait(WAIT)
        return _result()

    reader = _reader(stalled)
    before = len(_refresh_threads())
    try:
        for _ in range(20):
            started = time.monotonic()
            view = reader.get(None)
            assert time.monotonic() - started < 1.0
            assert view.status == "computing"
            assert view.breadth is None
            # nothing timed yet: the card says what a first run takes
            assert view.expected_seconds == 20.0
            assert view.running_seconds is not None
        assert len(calls) == 1
        assert len(_refresh_threads()) - before == 1
    finally:
        release.set()
    assert reader.wait_idle(WAIT)
    assert reader.get(None).status == "ready"


def test_a_stale_value_is_served_with_its_age_while_one_refresh_runs():
    gate = threading.Event()
    gate.set()
    calls: list[int] = []

    def compute(as_of: date | None) -> BreadthResult:
        calls.append(1)
        gate.wait(WAIT)
        return _result(seconds=float(len(calls)))

    reader = _reader(compute)
    reader.get(None)
    assert reader.wait_idle(WAIT)
    # fresh: served without a new read
    assert reader.get(None).status == "ready" and len(calls) == 1
    gate.clear()
    reader.refresh()  # a prices ingest finished
    try:
        for _ in range(5):
            view = reader.get(None)
            assert view.status == "ready" and view.breadth is not None
            assert view.age_seconds is not None
        assert len(calls) == 2
    finally:
        gate.set()
    assert reader.wait_idle(WAIT)
    view = reader.get(None)
    assert view.refreshing is False and view.expected_seconds == pytest.approx(2.0)


def test_refresh_after_ingest_makes_the_value_stale_when_one_already_ran():
    calls: list[int] = []

    def compute(as_of: date | None) -> BreadthResult:
        calls.append(1)
        return _result()

    reader = _reader(compute, wait_seconds=1.0)
    reader.get(None)
    assert reader.refresh() is True
    assert reader.wait_idle(WAIT)
    assert len(calls) == 2
    reader.get(None)  # the precomputed value is fresh: no new read
    assert len(calls) == 2


def test_a_failed_first_compute_says_so_and_the_next_call_retries():
    attempts: list[int] = []

    def compute(as_of: date | None) -> BreadthResult:
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("the lake is locked")
        return _result()

    reader = _reader(compute, wait_seconds=1.0)
    view = reader.get(None)
    assert view.status == "failed" and view.breadth is None
    # The raw error stays in the log: it can name files (REQ-DATA-SURF-14).
    assert view.error == BREADTH_FAILED
    assert reader.get(None).status == "ready"


def test_each_day_has_its_own_value_and_the_days_kept_are_bounded():
    seen: list[date | None] = []

    def compute(as_of: date | None) -> BreadthResult:
        seen.append(as_of)
        return _result(label=str(as_of))

    reader = _reader(compute, wait_seconds=1.0, max_days=3)
    days = [date(2026, 1, d) for d in range(1, 8)]
    for day in days:
        assert reader.get(day).universe == str(day)
    assert reader.get(None).universe == "None"
    assert reader.kept_days() <= 3


def test_an_ingest_during_a_measurement_makes_its_value_stale():
    gate = threading.Event()
    calls: list[int] = []

    def compute(as_of: date | None) -> BreadthResult:
        calls.append(1)
        gate.wait(WAIT)
        return _result()

    reader = _reader(compute)
    reader.get(None)  # starts the first measurement, which waits
    reader.refresh()  # one runs already: it is not doubled
    gate.set()
    assert reader.wait_idle(WAIT)
    # the value predates the ingest's end: the next view measures again
    reader.get(None)
    assert reader.wait_idle(WAIT)
    assert len(calls) == 2
    reader.get(None)
    assert len(calls) == 2
