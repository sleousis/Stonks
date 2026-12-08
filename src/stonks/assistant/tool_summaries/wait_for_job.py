"""Waiting for a job: "Succeeded" or "Still running"."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

VERB = "Waiting for job"


def summarize_args(args: Mapping[str, Any]) -> str:
    return str(args.get("job_id") or "")


def summarize_result(result: Any) -> str:
    if not isinstance(result, dict):
        return ""
    if result.get("timed_out"):  # pyright: ignore[reportUnknownMemberType]
        return "Still running"
    job = result.get("job") or {}  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    status = str(job.get("status") or "") if isinstance(job, dict) else ""  # pyright: ignore[reportUnknownMemberType]
    return status.replace("_", " ").capitalize()
