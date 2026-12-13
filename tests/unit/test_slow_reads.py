"""Many slow reads behind one bound, and one run shared by everyone who asks
at the same time (REQ-QUAL-RES-2, REQ-QUAL-RES-3)."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from stonks.app.errors import NotFoundError
from stonks.app.last_known import (
    SLOW_READ_MAX_AGE_SECONDS,
    AsyncSingleFlight,
    SingleFlight,
    SlowReads,
    StillReading,
)

WAIT = 10.0


def _refresh_threads() -> int:
    return sum(t.name.startswith("stonks-refresh-") for t in threading.enumerate())


class _Stall:
    """A read that waits until it is let go."""

    def __init__(self, value: object = "new") -> None:
        self.release = threading.Event()
        self.started = threading.Event()
        self.calls = 0
        self.value = value

    def __call__(self) -> object:
        self.calls += 1
        self.started.set()
        assert self.release.wait(WAIT)
        return self.value


# ---- SlowReads ------------------------------------------------------------------


def test_a_quick_read_is_fresh():
    reads = SlowReads(lambda: WAIT)
    reading = reads.read("coverage", None, lambda: 5)
    assert reading.value == 5 and not reading.refreshing and reading.error is None


def test_a_slow_read_serves_the_last_value_with_its_age():
    now = [100.0]
    wait = [WAIT]
    reads = SlowReads(lambda: wait[0], clock=lambda: now[0])
    reads.read("coverage", "a", lambda: "old")
    now[0] += 42
    wait[0] = 0.05
    stall = _Stall()
    reading = reads.read("coverage", "a", stall)
    assert (reading.value, reading.age_seconds, reading.refreshing) == ("old", 42.0, True)
    stall.release.set()
    assert reads.wait_idle(WAIT)


def test_a_slow_first_read_is_busy_with_retry_after():
    reads = SlowReads(lambda: 0.05)
    stall = _Stall()
    with pytest.raises(StillReading) as caught:
        reads.read("coverage", None, stall, what="the price coverage")
    assert caught.value.http_status == 503 and caught.value.code == "still_reading"
    assert int(caught.value.headers["Retry-After"]) > 0
    assert str(caught.value).startswith("the price coverage is still being read")
    stall.release.set()
    assert reads.wait_idle(WAIT)


def test_one_key_never_sees_anothers_value():
    reads = SlowReads(lambda: 0.05)
    reads.read("margin", "ann", lambda: "ann's")
    stall = _Stall()
    with pytest.raises(StillReading):
        reads.read("margin", "bob", stall)
    stall.release.set()
    assert reads.wait_idle(WAIT)


def test_a_refusal_is_an_answer_and_is_never_hidden_by_an_older_value():
    reads = SlowReads(lambda: WAIT)
    reads.read("margin", None, lambda: "old")

    def gone() -> str:
        raise NotFoundError("no portfolio")

    with pytest.raises(NotFoundError):
        reads.read("margin", None, gone)


def test_a_value_from_hours_ago_is_not_served():
    now = [0.0]
    reads = SlowReads(lambda: WAIT, clock=lambda: now[0])
    reads.read("risk", None, lambda: "old")

    def broken() -> str:
        raise RuntimeError("database is locked")

    now[0] = SLOW_READ_MAX_AGE_SECONDS - 1
    reading = reads.read("risk", None, broken)
    assert reading.value == "old" and reading.error == "database is locked"
    now[0] = SLOW_READ_MAX_AGE_SECONDS + 1
    with pytest.raises(StillReading):
        reads.read("risk", None, broken)


def test_callers_of_a_stalled_read_add_no_threads():
    reads = SlowReads(lambda: 0.05)
    before = _refresh_threads()
    stall = _Stall()
    for _ in range(20):
        with pytest.raises(StillReading):
            reads.read("coverage", None, stall)
    assert stall.calls == 1
    assert _refresh_threads() == before + 1
    stall.release.set()
    assert reads.wait_idle(WAIT)


def test_many_stalled_keys_stop_at_the_run_limit():
    reads = SlowReads(lambda: 0.02, max_runs=3)
    stalls = [_Stall() for _ in range(6)]
    for n, stall in enumerate(stalls):
        with pytest.raises(StillReading):
            reads.read("coverage", n, stall)
    assert [s.calls for s in stalls] == [1, 1, 1, 0, 0, 0]
    for stall in stalls:
        stall.release.set()
    assert reads.wait_idle(WAIT)


def test_old_keys_are_dropped():
    reads = SlowReads(lambda: WAIT, max_keys=2)
    for n in range(5):
        reads.read("coverage", n, lambda n=n: n)
        assert reads.wait_idle(WAIT)
    assert len(reads._names["coverage"]) <= 2


# ---- SingleFlight ---------------------------------------------------------------


def test_callers_of_the_same_key_share_one_run():
    flights: SingleFlight[object] = SingleFlight(wait_seconds=WAIT)
    stall = _Stall("answer")
    got: list[object] = []
    callers = [
        threading.Thread(target=lambda: got.append(flights.run("k", stall))) for _ in range(5)
    ]
    for c in callers:
        c.start()
    assert stall.started.wait(WAIT)
    stall.release.set()
    for c in callers:
        c.join(WAIT)
    assert got == ["answer"] * 5
    # callers that came after the first run ended start their own
    assert stall.calls < 5


def test_a_waiting_caller_gives_up_in_time():
    flights: SingleFlight[object] = SingleFlight(wait_seconds=0.05)
    stall = _Stall()
    leader = threading.Thread(target=lambda: flights.run("k", stall))
    leader.start()
    assert stall.started.wait(WAIT)
    started = time.monotonic()
    with pytest.raises(StillReading):
        flights.run("k", lambda: "never called")
    assert time.monotonic() - started < WAIT / 2
    stall.release.set()
    leader.join(WAIT)


def test_a_cancelled_run_is_taken_over_by_the_next_caller():
    class Cancelled(BaseException):
        pass

    flights: SingleFlight[str] = SingleFlight(wait_seconds=WAIT)
    started, release = threading.Event(), threading.Event()

    def cancelled() -> str:
        started.set()
        assert release.wait(WAIT)
        raise Cancelled

    def lead() -> None:
        with pytest.raises(Cancelled):
            flights.run("k", cancelled)

    leader = threading.Thread(target=lead)
    leader.start()
    assert started.wait(WAIT)
    got: list[str] = []
    waiter = threading.Thread(target=lambda: got.append(flights.run("k", lambda: "mine")))
    waiter.start()
    release.set()
    leader.join(WAIT)
    waiter.join(WAIT)
    assert got == ["mine"]


def test_coroutines_share_one_run_and_a_caller_that_leaves_does_not_stop_it():
    async def scenario() -> tuple[int, list[str]]:
        flights = AsyncSingleFlight()
        calls = 0
        go = asyncio.Event()

        async def read() -> str:
            nonlocal calls
            calls += 1
            await go.wait()
            return "info"

        leaving = asyncio.create_task(flights.run("k", read))
        staying = [asyncio.create_task(flights.run("k", read)) for _ in range(3)]
        await asyncio.sleep(0)
        leaving.cancel()
        await asyncio.sleep(0)
        go.set()
        return calls, list(await asyncio.gather(*staying))

    calls, got = asyncio.run(scenario())
    assert calls == 1 and got == ["info"] * 3
