"""The reruns inside the server (REQ-LEAD-GAP-1, -9): a run takes minutes and
its caller may ask again meanwhile."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import date
from types import SimpleNamespace

import pytest

from stonks.app import reruns
from stonks.app.reruns import RerunService, TrialRerunsView

DAY = date(2026, 3, 21)


@pytest.fixture
def service():
    return RerunService(
        SimpleNamespace(settings=None, state=nullcontext, lake=nullcontext)  # type: ignore[arg-type]
    )


def test_who_asks_while_it_runs_gets_that_runs_result(service, monkeypatch):
    began, go = threading.Event(), threading.Event()
    days = []

    def slow(settings, state, through, *, now, open_lake):
        days.append(through)
        began.set()
        assert go.wait(10)
        return TrialRerunsView(ran=len(days), failed=[], moved={})

    monkeypatch.setattr(reruns, "rerun_on_trial", slow)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(service.trial_reruns, DAY)
        assert began.wait(10)
        second = pool.submit(service.trial_reruns, DAY)
        with pytest.raises(TimeoutError):
            second.result(timeout=0.2)  # it waits for the first
        go.set()
        assert first.result(10) == second.result(10)
    assert days == [DAY]
    assert service.trial_reruns(DAY).ran == 2  # later, it runs again


def test_a_run_that_fails_leaves_the_way_free(service, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("the lake is locked")

    monkeypatch.setattr(reruns, "rerun_on_trial", broken)
    with pytest.raises(RuntimeError, match="locked"):
        service.trial_reruns(DAY)
    monkeypatch.setattr(
        reruns, "rerun_on_trial", lambda *a, **k: TrialRerunsView(ran=1, failed=[], moved={})
    )
    assert service.trial_reruns(DAY).ran == 1
