"""The replay a page shows: one run for the cards that ask together, kept
for a minute, never when it ran out of time or failed."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from stonks.app.replay import KEEP_SECONDS, KeptReplays
from stonks.production.live.replay import ReplayReport

PASSED = ReplayReport(passed=True)


def test_a_report_is_kept_for_a_minute_per_key():
    now = [0.0]
    kept = KeptReplays(clock=lambda: now[0])
    runs: list[str] = []

    def ask(key: str) -> None:
        kept.get(key, lambda: runs.append(key) or PASSED)

    ask("a")
    ask("a")
    ask("b")
    assert runs == ["a", "b"]
    now[0] = KEEP_SECONDS
    ask("a")
    assert runs == ["a", "b", "a"]


def test_a_run_out_of_time_or_a_failure_is_tried_again():
    kept = KeptReplays()
    late = ReplayReport(passed=False, timed_out=True)
    assert kept.get("k", lambda: late) is late

    def fails() -> ReplayReport:
        raise RuntimeError("no lake")

    with pytest.raises(RuntimeError):
        kept.get("k", fails)
    assert kept.get("k", lambda: PASSED) is PASSED


def test_cards_that_ask_together_share_one_run():
    kept = KeptReplays()
    started, go = threading.Event(), threading.Event()
    runs: list[int] = []

    def slow() -> ReplayReport:
        runs.append(1)
        started.set()
        assert go.wait(10)
        return PASSED

    with ThreadPoolExecutor(3) as pool:
        first = pool.submit(kept.get, "k", slow)
        assert started.wait(10)
        others = [pool.submit(kept.get, "k", slow) for _ in range(2)]
        go.set()
        assert [f.result(10) for f in (first, *others)] == [PASSED] * 3
    assert runs == [1]
