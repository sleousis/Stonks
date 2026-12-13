"""A started job or lab run as a live card."""

from __future__ import annotations

from typing import Any

KIND = "run_card"
TOOLS = ("run_lab", "run_sweep", "run_backtest", "run_draft_backtest", "run_draft_lab", "get_job")

from stonks.assistant.widgets._base import Shaped  # noqa: E402

_STATUS = {
    "pending": "queued",
    "queued": "queued",
    "running": "running",
    "succeeded": "succeeded",
    "done": "succeeded",
    "failed": "failed",
    "cancelled": "cancelled",
    "interrupted": "interrupted",
}


def shape(tool: str, arguments: dict[str, Any], result: Any, rows: int) -> Shaped | None:
    if not isinstance(result, dict):
        return None
    inner: Any = result.get("job")  # pyright: ignore[reportUnknownMemberType]
    job: dict[str, Any] = inner if isinstance(inner, dict) else result  # pyright: ignore[reportUnknownVariableType]
    job_id = job.get("job_id") or job.get("id")
    if not job_id:
        return None
    status = _STATUS.get(str(job.get("status", "queued")), "queued")
    strategy = str(arguments.get("strategy") or job.get("strategy") or job.get("kind") or tool)
    return Shaped(
        data={
            "jobId": job_id,
            "runId": job.get("run_id"),
            "strategy": strategy,
            "status": status,
            "trialsDone": job.get("trials_done"),
            "trialsBudget": job.get("trials_budget"),
        },
        markdown=f"{strategy}: job {job_id} is {status}.",
        open_in={"path": "/jobs", "query": {"id": str(job_id)}},
        caption={"label": "backtest"},
    )
