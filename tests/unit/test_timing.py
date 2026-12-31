"""``stonks.core.timing``: the seconds a run spends in each of its parts
(REQ-LEAD-SPEED-6)."""

from __future__ import annotations

import threading

import pytest

from stonks.core import timing
from stonks.core.timing import TimeSplit, begin, measure, merge, timed


class _Ticks:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def go(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def ticks(monkeypatch: pytest.MonkeyPatch) -> _Ticks:
    clock = _Ticks()
    monkeypatch.setattr(timing, "_now", clock)
    return clock


def test_each_part_counts_its_own_seconds(ticks: _Ticks) -> None:
    with measure() as run:
        with timed("reading"):
            ticks.go(2)
        with timed("filling"):
            ticks.go(1)
        with timed("reading"):
            ticks.go(3)
        ticks.go(0.5)
    split = run.split()
    assert split == TimeSplit(reading=5, filling=1, other=0.5)
    assert split.total == 6.5


def test_a_part_inside_another_is_counted_once(ticks: _Ticks) -> None:
    with measure() as run, timed("orders"):
        ticks.go(1)
        with timed("scoring"):
            ticks.go(4)
            with timed("reading"):
                ticks.go(10)
            ticks.go(1)
        ticks.go(2)
    assert run.split() == TimeSplit(reading=10, scoring=5, orders=3)


def test_the_slowest_part_is_named(ticks: _Ticks) -> None:
    assert TimeSplit(reading=1, scoring=5, orders=2).slowest == "scoring"
    assert TimeSplit(other=5, scoring=1).slowest == "other"
    assert TimeSplit().slowest is None


def test_a_measured_run_inside_another_adds_to_it_once(ticks: _Ticks) -> None:
    with measure() as outer:
        ticks.go(1)
        with timed("reporting"):
            ticks.go(1)
            with measure() as inner, timed("reading"):
                ticks.go(7)
            ticks.go(1)
    assert inner.split() == TimeSplit(reading=7)
    assert outer.split() == TimeSplit(reading=7, reporting=2, other=1)


def test_a_worker_s_split_is_added_and_waiting_for_it_is_not(ticks: _Ticks) -> None:
    with measure() as run:
        ticks.go(1)
        with timing.waiting():
            ticks.go(50)
        merge(TimeSplit(scoring=40, reading=3))
        merge(TimeSplit(scoring=41))
    assert run.split() == TimeSplit(scoring=81, reading=3, other=1)


def test_begin_and_end_time_a_stretch_without_a_block(ticks: _Ticks) -> None:
    with measure() as run, timed("orders"):
        scoring = begin("scoring")
        ticks.go(4)
        scoring.end()
        ticks.go(1)
    assert run.split() == TimeSplit(scoring=4, orders=1)


def test_an_error_between_begin_and_end_leaves_the_clock_right(ticks: _Ticks) -> None:
    with measure() as run:
        with pytest.raises(RuntimeError), timed("orders"):
            begin("scoring")
            ticks.go(4)
            raise RuntimeError("boom")
        ticks.go(2)
    assert run.split() == TimeSplit(scoring=4, other=2)


def test_nothing_is_timed_outside_a_measured_run(ticks: _Ticks) -> None:
    with timed("reading"):
        ticks.go(2)
    begin("scoring").end()
    merge(TimeSplit(reading=1))
    with measure() as run:
        ticks.go(1)
    assert run.split() == TimeSplit(other=1)


def test_a_timed_function_keeps_its_name_and_result(ticks: _Ticks) -> None:
    @timed("filling")
    def fill(n: int) -> int:
        """Fill."""
        ticks.go(n)
        return n + 1

    with measure() as run:
        assert fill(3) == 4
        assert fill(2) == 3
    assert (fill.__name__, fill.__doc__) == ("fill", "Fill.")
    assert run.split() == TimeSplit(filling=5)


def test_another_thread_never_writes_to_the_run_s_clock(ticks: _Ticks) -> None:
    import contextvars

    with measure() as run:
        context = contextvars.copy_context()

        def work() -> None:
            with timed("reading"):
                ticks.go(9)

        thread = threading.Thread(target=context.run, args=(work,))
        thread.start()
        thread.join()
    assert run.split() == TimeSplit(other=9)


def test_a_split_survives_a_round_trip_and_adds_up() -> None:
    split = TimeSplit(reading=1.23456, scoring=2, other=0.5)
    assert TimeSplit.from_dict(split.to_dict()) == TimeSplit(reading=1.235, scoring=2, other=0.5)
    assert TimeSplit.from_dict({"reading": "x", "unknown": 4}) is None
    assert TimeSplit.from_dict(None) is None
    assert TimeSplit(reading=1) + TimeSplit(reading=2, orders=1) == TimeSplit(reading=3, orders=1)


def test_a_split_reads_as_one_line_with_the_slowest_part_first() -> None:
    split = TimeSplit(reading=1.2, scoring=7.1, orders=0.3, filling=0.0001, other=0.01)
    assert split.sentence() == "8.6 s, scoring 7.1 s, reading 1.2 s, orders 300 ms, other 10 ms"
