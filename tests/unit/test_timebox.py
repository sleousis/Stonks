"""The time bound around work a blocking call can hold (REQ-UNIV-SALRT-8)."""

from __future__ import annotations

import time

import pytest

from stonks.core.timebox import TimeLimitExceeded, time_limit
from stonks.store.lake import DuckDBLake

#: A query that runs for minutes unless something stops it.
SLOW = "SELECT count(*) FROM range(100000000) a, range(100000) b WHERE (a.range * b.range) % 7 = 3"


def test_work_inside_its_time_passes():
    calls: list[int] = []
    with time_limit(30, lambda: calls.append(1)):
        value = 1
    assert value == 1 and calls == []


def test_a_slow_query_is_cut_off_and_the_lake_still_answers(tmp_path):
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        began = time.monotonic()
        with (
            pytest.raises(TimeLimitExceeded, match=r"within 0\.2 seconds"),
            time_limit(0.2, lake.interrupt),
        ):
            lake.con.execute(SLOW).fetchall()
        assert time.monotonic() - began < 20
        assert lake.con.execute("SELECT 42").fetchall() == [(42,)]


def test_late_python_work_is_refused_too():
    """Nothing to interrupt: the block ends late and must not count."""
    with pytest.raises(TimeLimitExceeded), time_limit(0.05, lambda: None):
        time.sleep(0.3)


def test_an_error_before_the_time_is_up_passes_unchanged():
    with pytest.raises(KeyError), time_limit(30, lambda: None):
        raise KeyError("x")


def test_a_late_block_is_refused_even_when_the_watchdog_never_woke(monkeypatch):
    """A busy machine can run the watchdog thread after the block ended."""
    from stonks.core import timebox

    monkeypatch.setattr(timebox.threading.Event, "wait", lambda self, timeout=None: True)
    with pytest.raises(TimeLimitExceeded), time_limit(0.01, lambda: None):
        time.sleep(0.05)
