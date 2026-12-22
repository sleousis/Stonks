"""A restart never falls inside a trading job (REQ-OPS-CD-50), even while
the other scheduler lane runs a job of its own at the same time."""

from __future__ import annotations

from types import SimpleNamespace

from stonks.app.schedule import ScheduleService
from stonks.scheduling.scheduler import Scheduler


def _service(running: dict[str, str], actions: dict[str, str]) -> ScheduleService:
    scheduler = Scheduler.__new__(Scheduler)
    scheduler._running = running  # what each lane runs now
    scheduler.specs = [SimpleNamespace(name=n, action=a) for n, a in actions.items()]
    svc = ScheduleService.__new__(ScheduleService)
    svc.handle = SimpleNamespace(scheduler=scheduler)  # type: ignore[assignment]
    return svc


_ACTIONS = {"live_submit": "live_submit", "connections_sync": "connections_sync", "tick": "tick"}


def test_a_trading_job_is_found_while_the_other_lane_is_busy():
    svc = _service({"trading": "live_submit", "general": "connections_sync"}, _ACTIONS)
    assert svc.trading_run_now() == "live_submit"


def test_a_trading_job_alone_is_found():
    assert _service({"trading": "tick"}, _ACTIONS).trading_run_now() == "tick"


def test_no_trading_job_when_only_maintenance_runs():
    assert _service({"general": "connections_sync"}, _ACTIONS).trading_run_now() is None
    assert _service({}, _ACTIONS).trading_run_now() is None


def test_the_scheduler_lists_each_running_job():
    scheduler = Scheduler.__new__(Scheduler)
    scheduler._running = {"trading": "tick", "general": "backup", "other": ""}
    assert scheduler.running_jobs == ["backup", "tick"]
    assert scheduler.running == "backup, tick"
