"""A job's state is a closed set listed as an enum in the API contract,
with start, end, progress and queue position fields (REQ-API-JOBS-10,
REQ-API-JOBS-7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import get_args

from stonks.app.jobs import TERMINAL_STATUSES, Job, JobStatus

CONTRACT = Path(__file__).resolve().parents[2] / "web" / "openapi.json"


def _job_schema() -> dict:
    return json.loads(CONTRACT.read_text(encoding="utf-8"))["components"]["schemas"]["Job"]


def test_the_contract_lists_the_job_states_as_a_closed_enum():
    status = _job_schema()["properties"]["status"]
    assert status["type"] == "string"
    assert status["enum"] == list(get_args(JobStatus))
    assert set(status["enum"]) == {
        "queued",
        "running",
        "succeeded",
        "failed",
        "cancelled",
        "interrupted",
    }


def test_the_terminal_states_are_part_of_the_closed_set():
    assert set(get_args(JobStatus)) > TERMINAL_STATUSES
    assert set(get_args(JobStatus)) - TERMINAL_STATUSES == {"queued", "running"}


def test_the_contract_carries_start_end_progress_and_queue_position():
    props = _job_schema()["properties"]
    for field in ("created_at", "started_at", "finished_at", "progress", "queue_position"):
        assert field in props, field
    assert set(props) == set(Job.model_fields)
