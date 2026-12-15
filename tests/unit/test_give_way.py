"""Long reads rest while the trading run is under way (REQ-BOOKS-PERF-4)."""

from __future__ import annotations

import threading

from stonks.core import give_way as gw


class _Time:
    def __init__(self) -> None:
        self.now, self.slept = 0.0, 0.0

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept += seconds
        self.now += seconds


def _beside_a_run(work) -> None:
    """Run ``work`` while another thread is first."""
    inside, done = threading.Event(), threading.Event()

    def first() -> None:
        with gw.comes_first():
            inside.set()
            done.wait(10)

    thread = threading.Thread(target=first)
    thread.start()
    assert inside.wait(10)
    try:
        work()
    finally:
        done.set()
        thread.join(10)


def _read(t: _Time, steps: int, step: float) -> None:
    for _ in range(steps):
        gw.give_way(clock=t.clock, sleep=t.sleep)
        t.now += step


def test_a_read_alone_never_rests():
    t = _Time()
    _read(t, 100, 0.001)
    assert t.slept == 0.0


def test_a_read_beside_a_run_works_a_small_share_of_the_time():
    t = _Time()
    _beside_a_run(lambda: _read(t, 100, 0.001))
    work = 100 * 0.001
    assert t.slept > 0 and work / (work + t.slept) < 0.10
    _read(after := _Time(), 100, 0.001)
    assert after.slept == 0.0  # the run ended


def test_the_run_never_waits_for_itself():
    t = _Time()
    with gw.comes_first(), gw.comes_first():
        _read(t, 100, 0.001)
    assert t.slept == 0.0


def test_a_slow_run_holds_a_read_up_for_a_bounded_time_only():
    t = _Time()
    _beside_a_run(lambda: _read(t, 5000, 0.002))
    assert t.slept <= gw.MAX_REST_SECONDS + gw.REST_SECONDS


def test_a_failed_run_leaves_nothing_first():
    try:
        with gw.comes_first():
            raise RuntimeError("tick failed")
    except RuntimeError:
        pass
    assert gw._first == {}
