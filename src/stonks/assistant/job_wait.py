"""Waiting for a background job inside a chat turn (CHAT-FAIL-34).

A tool call may take ``tool_timeout_seconds``, a job may take minutes. So
one ``wait_for_job`` runs as several short waits, each well inside that
limit, until the job ends, the asked time passes or the turn must write its
answer. Asking again for a job that still runs is polling, not a loop.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from stonks.assistant.tools import ToolOutcome

#: Tools that wait on a job, and the argument naming it.
JOB_WAITERS: dict[str, str] = {"wait_for_job": "job_id"}
#: Tools that tell how a job is doing: calling them again while it runs is polling.
JOB_READERS: frozenset[str] = frozenset({*JOB_WAITERS, "get_job"})
#: A job's kind, such as ``lab_run``.
_KIND = re.compile(r"[a-z][a-z0-9_]{0,39}")
#: The statuses of a job that has not ended.
RUNNING_STATUSES = frozenset({"queued", "running"})
#: One step of a wait. Between steps the turn can give way or stop waiting.
STEP_SECONDS = 10.0
#: The wait when the model names none, as the tool's own default.
DEFAULT_SECONDS = 120.0


def job_of(content: Any) -> Mapping[str, Any] | None:
    """The job a tool result is about: a wait's ``job``, or a job itself.
    Its kind goes into a note to the model, so only a plain name counts."""
    if not isinstance(content, Mapping):
        return None
    job: Any = content.get("job", content)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if not isinstance(job, Mapping) or "progress" not in job:
        return None
    named = all(isinstance(job.get(key), str) for key in ("id", "kind", "status"))  # pyright: ignore[reportUnknownMemberType]
    return job if named and _KIND.fullmatch(job["kind"]) else None  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


def still_running(content: Any) -> bool:
    """Whether a job tool's result says the job has not ended."""
    if isinstance(content, Mapping) and content.get("timed_out") is True:  # pyright: ignore[reportUnknownMemberType]
        return True
    job = job_of(content)
    return job is not None and job["status"] in RUNNING_STATUSES


def polls(tool: str, content: Any) -> bool:
    """A look at a job that still runs: asking again is no loop."""
    return tool in JOB_READERS and still_running(content)


def hint(tool: str, content: Any) -> str | None:
    """What the model may do about a job that still runs, or None."""
    if not polls(tool, content):
        return None
    job = job_of(content) or {}
    share = job.get("progress")
    done = f" ({round(float(share) * 100)}% done)" if isinstance(share, (int, float)) else ""
    return (
        f"The job has not finished yet{done}. It goes on by itself. Call wait_for_job again,"
        " or say it is not finished and that its result will be on the Jobs page."
    )


async def in_steps(
    wait: Callable[[dict[str, Any]], Awaitable[ToolOutcome]],
    arguments: dict[str, Any],
    *,
    work_left: Callable[[], float | None],
    give_way: Callable[[], bool],
    clock: Callable[[], float],
    tool_seconds: float,
) -> ToolOutcome:
    """Run one wait as short ones. ``wait`` makes a single tool call. The
    result is the last step's: the finished job, or the job still running."""
    step = min(STEP_SECONDS, tool_seconds / 2)  # room to fetch the result inside the limit
    ends = clock() + float(arguments.get("timeout_seconds") or DEFAULT_SECONDS)
    while True:
        left = ends - clock()
        work = work_left()
        if work is not None:
            left = min(left, work)
        last = left <= step
        outcome = await wait({**arguments, "timeout_seconds": max(0.1, min(step, left))})
        if last or not outcome.ok or not still_running(outcome.content) or give_way():
            return outcome
