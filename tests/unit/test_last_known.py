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


# ---- peek and fresh_for: what the health report reads (P49) -------------------


def test_peek_starts_no_read_and_reports_nothing_known():
    cache: LastKnown[int] = LastKnown("demo", wait_seconds=1.0)
    reading = cache.peek()
    assert reading.value is None and reading.refreshing is False and reading.error is None
    assert not [t for t in threading.enumerate() if t.name == "stonks-refresh-demo"]


def test_peek_flags_a_read_running_past_the_wait():
    now = [100.0]
    cache: LastKnown[int] = LastKnown("demo", wait_seconds=2.0, clock=lambda: now[0])
    cache.get(lambda: 1)
    release = threading.Event()
    cache_get = threading.Thread(target=cache.get, args=(lambda: release.wait(WAIT) and 2,))
    cache_get.start()
    cache_get.join(WAIT)
    now[0] = 101.0  # the read has run 1 s: still within the wait
    assert cache.peek().refreshing is False
    now[0] = 130.0  # 30 s: past the wait, callers get old counts
    reading = cache.peek()
    assert reading.refreshing is True
    assert reading.value == 1 and reading.age_seconds == pytest.approx(30.0)
    assert reading.running_seconds == pytest.approx(30.0)
    release.set()
    assert cache.wait_idle(WAIT)
    assert cache.peek().refreshing is False


def test_peek_keeps_the_last_failure_until_a_read_succeeds():
    cache: LastKnown[int] = LastKnown("demo", wait_seconds=1.0)
    cache.get(lambda: 4)

    def broken() -> int:
        raise RuntimeError("locked")

    cache.get(broken)
    assert cache.peek().error == "locked" and cache.peek().value == 4
    cache.get(lambda: 5)
    assert cache.peek().error is None


def test_fresh_for_serves_a_recent_value_without_a_read():
    now = [0.0]
    cache: LastKnown[int] = LastKnown("demo", wait_seconds=1.0, clock=lambda: now[0])
    calls: list[int] = []

    def read() -> int:
        calls.append(1)
        return len(calls)

    assert cache.get(read, fresh_for=60.0).value == 1
    now[0] = 30.0
    assert cache.get(read, fresh_for=60.0).value == 1
    assert len(calls) == 1
    now[0] = 61.0
    assert cache.get(read, fresh_for=60.0).value == 2


# ---- review fixes: a failure is never lost (P49) -------------------------------


def test_a_joiner_gets_its_own_reads_failure_when_a_new_read_starts_meanwhile(monkeypatch):
    """Between a failed read ending and its waiter re-taking the lock,
    another caller may start the next read: the waiter must still get the
    failure of the read it waited for, not an empty answer."""
    import stonks.app.last_known as mod

    cache: LastKnown[int] = LastKnown("demo", wait_seconds=1.0)
    release = threading.Event()
    real_event = threading.Event
    hooked = [False]

    class _HookedEvent(real_event):  # type: ignore[misc, valid-type]
        def wait(self, timeout: float | None = None) -> bool:
            done = super().wait(timeout)
            if done and not hooked[0]:
                hooked[0] = True
                # a second caller starts the next read before we re-lock
                cache.get(lambda: release.wait(WAIT) and 2)
            return done

    from types import SimpleNamespace

    # only this module's Event is hooked, never the threading module's own
    monkeypatch.setattr(
        mod,
        "threading",
        SimpleNamespace(Lock=threading.Lock, Thread=threading.Thread, Event=_HookedEvent),
    )

    def broken() -> int:
        raise RuntimeError("database is locked")

    try:
        with pytest.raises(RuntimeError, match="database is locked"):
            cache.get(broken)
    finally:
        release.set()
        monkeypatch.undo()
    assert cache.wait_idle(WAIT)


def test_a_failed_read_is_logged_even_with_nothing_known(monkeypatch):
    import structlog
    from structlog.testing import capture_logs

    from stonks.app import last_known

    cache: LastKnown[int] = LastKnown("demo", wait_seconds=1.0)

    def broken() -> int:
        raise RuntimeError("no tables")

    with capture_logs() as logs, pytest.raises(RuntimeError):
        # The module logger may already be bound to the processors of an
        # earlier test in this worker (structlog caches on first use), and
        # then writes past capture_logs; a fresh one reads the capture.
        monkeypatch.setattr(last_known, "_log", structlog.get_logger(last_known.__name__))
        cache.get(broken)
    assert any(e["event"] == "last_known.read_failed" for e in logs)


def test_start_begins_a_read_without_waiting_and_peek_serves_it():
    cache: LastKnown[int] = LastKnown("demo", wait_seconds=5.0)
    release = threading.Event()
    calls: list[int] = []

    def read() -> int:
        calls.append(1)
        release.wait(WAIT)
        return 7

    started = time.monotonic()
    assert cache.start(read) is True
    assert time.monotonic() - started < 1.0
    assert cache.start(read) is False or len(calls) <= 1  # joins the running read
    assert cache.peek().value is None
    release.set()
    assert cache.wait_idle(WAIT)
    assert cache.peek().value == 7
    assert len(calls) == 1


def test_start_skips_a_fresh_value():
    cache: LastKnown[int] = LastKnown("demo", wait_seconds=1.0)
    cache.get(lambda: 1)
    assert cache.start(lambda: 2, fresh_for=60) is False
    assert cache.start(lambda: 3, fresh_for=0) is True
    assert cache.wait_idle(WAIT)
    assert cache.peek().value == 3
