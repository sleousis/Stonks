"""The drain names when each running job should end (REQ-OPS-CD-59)."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from stonks.app.drain_participants.jobs import JobsParticipant
from stonks.autodeploy.contract import DrainStatus

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


class _Runner:
    def __init__(self, jobs: list[Any]) -> None:
        self.jobs = jobs

    def running_local(self) -> list[tuple[Any, str, bool]]:
        return [(job, "wait", True) for job in self.jobs]


class _State:
    def sql(self, *_: Any) -> list[Any]:
        return []


@contextmanager
def _state():
    yield _State()


def _job(job_id: str, **extra: Any) -> SimpleNamespace:
    base = {
        "id": job_id,
        "kind": "lab_run",
        "owner_id": "u1",
        "started_at": NOW - timedelta(minutes=10),
        "eta_seconds": None,
        "updated_at": None,
    }
    base.update(extra)
    return SimpleNamespace(**base)


def _drain() -> DrainStatus:
    return DrainStatus(
        id="drn_1",
        state="draining",
        origin="deploy",
        reason="deploy abc1234",
        started_at=NOW,
        deadline_at=NOW + timedelta(minutes=10),
        expires_at=NOW + timedelta(minutes=15),
    )


def test_a_running_job_with_an_eta_names_its_expected_end():
    moved = NOW - timedelta(seconds=30)
    part = JobsParticipant(
        _Runner([_job("job_aaaaaa", eta_seconds=600.0, updated_at=moved)]), _state
    )
    [item] = part.items(_drain())
    assert item.eta == moved + timedelta(seconds=600)


def test_a_job_with_no_eta_has_no_expected_end():
    part = JobsParticipant(_Runner([_job("job_bbbbbb")]), _state)
    [item] = part.items(_drain())
    assert item.eta is None
