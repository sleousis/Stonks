"""A job start: the job id it returns."""

from __future__ import annotations

from typing import Any

VERB = "Starting a backtest for"


def summarize_result(result: Any) -> str:
    if isinstance(result, dict):
        job_id = result.get("id") or result.get("job_id")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if job_id:
            return f"Job {job_id} started"
    return "Started"
