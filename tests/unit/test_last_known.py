"""P49: a possibly slow read is time-bounded, served from its last known
value with its age, and refreshed by one thread at a time."""

from __future__ import annotations

import threading
import time

import pytest

from stonks.app.last_known import LastKnown

WAIT = 10.0


def test_a_fast_read_is_served_fresh():
    cache: LastKnown[int] = LastKnown("demo", wait_seconds=1.0)
    reading = cache.get(lambda: 7)
    assert reading.value == 7
    assert reading.refreshing is False
    assert reading.age_seconds is not None and reading.age_seconds < 1.0
    assert cache.get(lambda: 8).value == 8  # every call tries a fresh read


def test_a_slow_read_serves_the_last_known_value_within_the_wait():
    cache: LastKnown[int] = LastKnown("demo", wait_seconds=0.05)
    assert cache.get(lambda: 1).value == 1
    release = threading.Event()

    def slow() -> int:
        release.wait(WAIT)
        return 2

    started = time.monotonic()
    reading = cache.get(slow)
    assert time.monotonic() - started < 2.0
    assert reading.value == 1 and reading.refreshing is True
    release.set()
    assert cache.wait_idle(WAIT)
    assert cache.get(lambda: 3).value == 3


def test_no_value_yet_returns_none_while_refreshing():
    cache: LastKnown[int] = LastKnown("demo", wait_seconds=0.05)
    release = threading.Event()
    reading = cache.get(lambda: release.wait(WAIT) and 5)
    assert reading.value is None and reading.refreshing is True and reading.age_seconds is None
    release.set()
    assert cache.wait_idle(WAIT)


def test_one_refresh_at_a_time_however_many_callers():
    cache: LastKnown[int] = LastKnown("demo", wait_seconds=0.01)
    release = threading.Event()
    calls: list[int] = []

    def slow() -> int:
        calls.append(1)
        release.wait(WAIT)
        return 9

    for _ in range(20):
        cache.get(slow)
    assert len(calls) == 1
    names = [t.name for t in threading.enumerate() if t.name.startswith("stonks-refresh-demo")]
    assert len(names) == 1
    release.set()
    assert cache.wait_idle(WAIT)
    assert cache.get(lambda: 10).value == 10


def test_a_failing_read_raises_when_nothing_is_known():
    cache: LastKnown[int] = LastKnown("demo", wait_seconds=1.0)

    def broken() -> int:
        raise RuntimeError("no tables")

    with pytest.raises(RuntimeError, match="no tables"):
        cache.get(broken)


def test_a_failing_read_keeps_the_last_known_value():
    cache: LastKnown[int] = LastKnown("demo", wait_seconds=1.0)
    cache.get(lambda: 4)

    def broken() -> int:
        raise RuntimeError("locked")

    reading = cache.get(broken)
    assert reading.value == 4 and reading.refreshing is False
    assert reading.error == "locked"
