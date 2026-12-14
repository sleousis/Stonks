"""One process per task, each with a time limit (P49, REQ-STRAT-MODEL-17)."""

from __future__ import annotations

import os
import time

import pytest

from stonks.lab.isolated import TaskFailure, run_isolated


def _double(offset: int, task: object) -> int:
    if task == "hang":
        while True:
            time.sleep(0.05)
    if task == "raise":
        raise ValueError("no luck")
    if task == "die":
        os._exit(3)
    return int(task) * 2 + offset  # type: ignore[call-overload]


def _setup(payload: int) -> int:
    return payload + 1


def test_a_task_past_its_limit_is_killed_and_the_others_finish():
    done: list[int] = []
    began = time.monotonic()
    out = run_isolated(
        _double,
        [1, "hang", "raise", "die", 2],
        setup=_setup,
        payload=9,
        timeout=1.5,
        max_workers=3,
        on_done=done.append,
    )
    assert time.monotonic() - began < 120
    assert out[0] == 12 and out[4] == 14
    assert out[1] == TaskFailure("timeout", "timed out after 1.5 s")
    assert out[2] == TaskFailure("error", "ValueError: no luck")
    assert isinstance(out[3], TaskFailure) and out[3].kind == "crashed"
    assert "exit code 3" in out[3].message
    assert sorted(done) == [0, 1, 2, 3, 4]


def test_a_cancel_stops_a_running_task():
    calls = 0

    def cancel() -> None:
        nonlocal calls
        calls += 1
        if calls > 3:
            raise KeyboardInterrupt

    began = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        run_isolated(_double, ["hang"], payload=0, timeout=600, checkpoint=cancel)
    assert time.monotonic() - began < 60


def test_no_tasks_is_no_work():
    assert run_isolated(_double, [], payload=0, timeout=1) == []
