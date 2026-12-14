"""The total time limit of a code strategy's run (REQ-STRAT-CODE-6)."""

from __future__ import annotations

import threading
import time

import pytest

from stonks.app.run_limits import RunTimedOut, code_run_limit, time_limit_message
from stonks.core.cancel import checkpoint
from stonks.sandbox.limits import deadline_passed, run_deadline, time_left
from stonks.sandbox.settings import SandboxSettings
from stonks.strategies._wrapping import runs_user_code
from stonks.strategies.examples.momentum import Momentum


class _Job:
    def __init__(self) -> None:
        self.reason: str | None = None
        self.asked = threading.Event()

    def request_abort(self, reason: str) -> None:
        self.reason = reason
        self.asked.set()


def test_the_smoke_run_limit_defaults_to_sixty_seconds():
    assert SandboxSettings().smoke_timeout_seconds == 60.0


def test_deadlines_nest_and_the_nearest_wins():
    assert time_left() is None and not deadline_passed()
    with run_deadline(100):
        with run_deadline(1000):
            assert time_left() <= 100
        with run_deadline(0):
            assert time_left() == 0.0 and deadline_passed()
        assert time_left() > 50
    assert time_left() is None


def test_a_job_past_its_limit_is_aborted_with_a_plain_reason():
    job = _Job()
    with code_run_limit("backtest", 0.05, job):
        assert job.asked.wait(10)
    assert job.reason == time_limit_message("backtest", 0.05)


def test_a_run_inside_its_limit_is_left_alone():
    job = _Job()
    with code_run_limit("backtest", 0.2, job):
        pass
    time.sleep(0.4)
    assert job.reason is None
    with pytest.raises(ValueError, match="own error"), code_run_limit("backtest", 60, job):
        raise ValueError("own error")


def test_an_error_past_the_limit_reads_as_the_limit():
    with pytest.raises(RunTimedOut, match="lab run passed its time limit"):  # noqa: SIM117
        with code_run_limit("lab run", 0.01):
            time.sleep(0.05)
            raise RuntimeError("the sandbox worker stopped")


def test_without_a_job_the_checkpoints_stop_the_run():
    with pytest.raises(RunTimedOut), code_run_limit("backtest", 0.01):
        time.sleep(0.05)
        checkpoint()


def test_the_message_says_the_limit_in_words():
    assert "1 hour and" in time_limit_message("backtest", 3600)
    assert "6 hours and" in time_limit_message("lab run", 21600)
    assert "90 " not in time_limit_message("backtest", 90)
    assert "1.5 minutes" in time_limit_message("backtest", 90)


def test_only_code_strategies_are_limited():
    code = type("Mine", (), {"__module__": "stonks_user_strategies.mine_1"})
    assert runs_user_code(code)
    assert not runs_user_code(Momentum)
    wraps = {"inner_class_path": "stonks_user_strategies.mine_1:Mine", "inner_params": {}}
    assert runs_user_code(Momentum, None, wraps)
    assert runs_user_code(Momentum, {"inner_params": wraps})
