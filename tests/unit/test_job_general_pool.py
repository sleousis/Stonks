"""The general job pool: a set number of workers, and one that is lent out
while its job only waits."""

from __future__ import annotations

import threading
import time

import pytest

from stonks.app.job_lanes import GeneralPool


class _Peak:
    """How many items ran at once, at most."""

    def __init__(self) -> None:
        self.now = self.most = 0
        self._lock = threading.Lock()

    def __enter__(self) -> None:
        with self._lock:
            self.now += 1
            self.most = max(self.most, self.now)

    def __exit__(self, *exc: object) -> None:
        with self._lock:
            self.now -= 1


def test_items_run_in_order_and_never_more_than_the_workers():
    pool, peak, started = GeneralPool(2), _Peak(), []

    def work(i: int) -> int:
        started.append(i)
        with peak:
            time.sleep(0.01)
        return i

    futures = [pool.submit(work, i) for i in range(20)]
    assert [f.result(10) for f in futures] == list(range(20))
    assert peak.most == 2
    assert sorted(started[:2]) == [0, 1]
    pool.shutdown()


def test_a_lent_worker_runs_others_and_its_job_comes_back_first():
    pool, go, order = GeneralPool(1), threading.Event(), []

    def waits() -> None:
        assert pool.give_back()
        go.wait(10)
        while not pool.take(1.0):
            pass
        order.append("waits")

    def other(name: str, until: threading.Event | None = None) -> None:
        if until is not None:
            until.set()
            time.sleep(0.2)
        order.append(name)

    first = pool.submit(waits)
    # the one that runs meanwhile lets the waiting job come back
    second = pool.submit(other, "second", go)
    third = pool.submit(other, "third")
    for f in (first, second, third):
        f.result(10)
    assert order == ["second", "waits", "third"]
    pool.shutdown()


def test_a_job_that_ends_without_its_worker_frees_nothing_twice():
    pool, peak = GeneralPool(1), _Peak()

    def ends_while_lent() -> None:
        pool.give_back()
        raise ValueError("stopped")

    def work() -> None:
        with peak:
            time.sleep(0.01)

    broken = pool.submit(ends_while_lent)
    rest = [pool.submit(work) for _ in range(6)]
    with pytest.raises(ValueError):
        broken.result(10)
    for f in rest:
        f.result(10)
    assert peak.most == 1
    pool.shutdown()


def test_a_thread_outside_the_pool_has_no_worker_to_give():
    pool = GeneralPool(1)
    assert pool.give_back() is False
    pool.shutdown()


def test_shutdown_drops_what_waits_and_takes_nothing_new():
    pool, release = GeneralPool(1), threading.Event()
    running = pool.submit(release.wait, 10)
    waiting = pool.submit(lambda: 1)
    pool.shutdown(wait=False, cancel_futures=True)
    assert waiting.cancelled()
    with pytest.raises(RuntimeError):
        pool.submit(lambda: 1)
    release.set()
    assert running.result(10) is True
    pool.shutdown(wait=True)
