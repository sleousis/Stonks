from __future__ import annotations

import time
from collections.abc import AsyncIterable
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlencode

import anyio
from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel

from stonks.api.deps import (
    SHOWN_ONCE,
    CursorPageDep,
    OptionalPrincipalDep,
    PrincipalDep,
    ServicesDep,
    needs,
)
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.jobs import Job, JobProgress, JobStatus, ProgressStep, WaitReason
from stonks.app.pagination import CursorPage
from stonks.app.serialize import UtcDatetime
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute, prefix="/api/jobs", tags=["jobs"], responses=PROBLEM_RESPONSES
)
#: The event stream authorizes itself (bearer *or* a job-scoped stream token).
events_router = APIRouter(
    route_class=SafeJSONRoute, prefix="/api/jobs", tags=["jobs"], responses=PROBLEM_RESPONSES
)


class JobEvent(BaseModel):
    """One ``data:`` payload of the job event stream."""

    job_id: str
    status: JobStatus
    progress: float
    message: str | None = None
    error: str | None = None
    #: Set on the final ``end`` event when the stream stops before the job
    #: finished: ``timeout`` (``api.sse_max_stream_seconds`` elapsed) or
    #: ``untracked`` (no worker will update this job any more; poll
    #: ``GET /api/jobs/{id}`` or restart the server to recover it).
    reason: Literal["timeout", "untracked"] | None = None
    #: The whole progress tree (``null`` on ``beat`` events and for jobs
    #: that never reported).
    progress_tree: JobProgress | None = None
    #: The running steps, task first.
    steps: list[ProgressStep] = []
    eta_seconds: float | None = None
    #: Last change of the progress tree.
    updated_at: datetime | None = None
    #: Last heartbeat of the process running the job. A ``beat`` event
    #: carries only this (and ``server_time``): the job is alive, nothing moved.
    alive_at: datetime | None = None
    #: The server's clock when the event was sent.
    server_time: datetime | None = None
    cancellable: bool = False
    cancel_requested: bool = False
    #: Set while the job is stalled (see ``Job.stalled_since``), on every
    #: event including ``beat``.
    stalled_since: datetime | None = None
    #: The step a stalled job is in, in words.
    stalled_step: str | None = None
    #: A queued job's place in its queue (1 starts next), see ``Job``.
    queue_position: int | None = None
    #: Why a queued job waits (REQ-LAB-PAR-7), see ``Job.wait_reason``.
    wait_reason: WaitReason | None = None


@router.get("", response_model=CursorPage[Job], operation_id="listJobs")
def list_jobs(
    services: ServicesDep,
    principal: OptionalPrincipalDep,
    page: CursorPageDep,
    status: JobStatus | None = None,
    kind: str | None = None,
) -> CursorPage[Job]:
    """Your jobs, newest first, without their results: ``has_result`` says
    whether ``GET /api/jobs/{job_id}`` has one. Admins see every job. Page
    with ``limit`` and ``offset``, or with ``cursor`` (stable while new jobs
    arrive)."""
    return services.jobs.list(
        principal,
        status=status,
        kind=kind,
        limit=page.limit,
        offset=page.offset,
        cursor=page.cursor,
    )


@router.get("/{job_id}", response_model=Job, operation_id="getJob")
def get_job(job_id: str, services: ServicesDep, principal: OptionalPrincipalDep) -> Job:
    """One of your jobs (another user's job is a 404; admins see all)."""
    return services.jobs.get(job_id, principal)


@router.post(
    "/{job_id}/cancel",
    response_model=Job,
    operation_id="cancelJob",
    dependencies=needs(Permission.LAB_RUN),
)
def cancel_job(job_id: str, services: ServicesDep, principal: PrincipalDep) -> Job:
    """Cancel a queued job, or ask a running lab run to stop at its next
    trial (it ends ``cancelled``). Other running jobs cannot be interrupted
    (409). Ticks, ingests and backups need an admin. Another user's job
    is a 404 (admins may cancel any job)."""
    return services.jobs.cancel(job_id, principal)


class StreamToken(BaseModel):
    token: str
    expires_at: UtcDatetime
    #: The events URL with the token attached, ready for ``new EventSource``.
    events_url: str


@router.post(
    "/{job_id}/stream-token",
    response_model=StreamToken,
    operation_id="createStreamToken",
    dependencies=[*needs(Permission.READ), SHOWN_ONCE],
)
def create_stream_token(job_id: str, services: ServicesDep, principal: PrincipalDep) -> StreamToken:
    """A short-lived token (``api.stream_token_ttl_seconds``) that lets a
    client which cannot send the bearer header (browser ``EventSource``)
    read this job's event stream, and nothing else. It is tied to your
    user and stops working if your account is disabled."""
    issued = services.jobs.stream_token(job_id, principal)
    return StreamToken(
        token=issued.token,
        expires_at=issued.expires_at,
        events_url=f"/api/jobs/{job_id}/events?{urlencode({'token': issued.token})}",
    )


def _existing_job(job_id: str, request: Request, services: ServicesDep) -> Job:
    # Resolved before the stream starts so an unknown id is a normal 404
    # instead of an error in the middle of a 200 event stream. A bearer
    # caller must own the job (or be an admin); a stream token was only
    # issued to someone who could see it.
    return services.jobs.get(job_id, getattr(request.state, "principal", None))


@events_router.get(
    "/{job_id}/events",
    response_class=EventSourceResponse,
    operation_id="streamJobEvents",
)
async def stream_job_events(
    request: Request,
    services: ServicesDep,
    job: Annotated[Job, Depends(_existing_job)],
) -> AsyncIterable[ServerSentEvent]:
    """Server-sent events with the job's status/progress until it finishes.

    Events: ``status`` on every change (with the progress tree), ``beat``
    when only the heartbeat moved (``alive_at``, no tree), then ``done``
    when the job reaches a terminal status, or ``end`` (with ``reason``)
    when the stream gives up first: after ``api.sse_max_stream_seconds``,
    or when no worker in this process tracks the job any more. The stream
    also ends when the client disconnects; the store is polled off the
    event loop.

    A client that reconnects with ``Last-Event-ID`` (REQ-API-JOBS-5) gets
    ids that carry on after that one, and its first event is always the
    job's state now (``done`` when it finished meanwhile): every event
    holds the whole state, so nothing between the two streams is missed.
    """
    poll = float(request.app.state.sse_poll_seconds)
    max_seconds = services.context.settings.api.sse_max_stream_seconds
    deadline = time.monotonic() + max_seconds
    last: tuple | None = None
    seq = _last_event_id(request)
    untracked_polls = 0
    current = job
    while True:
        snapshot = _snapshot(current)
        if snapshot != last:
            beat_only = last is not None and snapshot[:-1] == last[:-1] and not current.is_terminal
            last = snapshot
            seq += 1
            if beat_only:
                yield ServerSentEvent(data=_beat(current), event="beat", id=str(seq))
            else:
                kind: Literal["status", "done"] = "done" if current.is_terminal else "status"
                yield ServerSentEvent(data=_event(current), event=kind, id=str(seq))
        if current.is_terminal or await request.is_disconnected():
            return
        # Two consecutive polls, so a job between row insert and hand-off
        # to a worker is not mistaken for an orphan.
        untracked_polls = 0 if services.jobs.is_tracked(current.id) else untracked_polls + 1
        reason: Literal["timeout", "untracked"] | None = None
        if untracked_polls >= 2:
            reason = "untracked"
        elif time.monotonic() >= deadline:
            reason = "timeout"
        if reason is not None:
            yield ServerSentEvent(data=_event(current, reason), event="end", id=str(seq + 1))
            return
        await anyio.sleep(poll)
        current = await run_in_threadpool(services.jobs.get, current.id)


#: Larger ids are not a resume point any client could hold.
_MAX_EVENT_ID = 2**53


def _last_event_id(request: Request) -> int:
    """The id the client saw last, or 0 when it sent none (or nonsense)."""
    raw = request.headers.get("last-event-id", "").strip()
    if not (raw.isascii() and raw.isdigit()):
        return 0
    value = int(raw)
    return value if value < _MAX_EVENT_ID else 0


def _snapshot(job: Job) -> tuple[object, ...]:
    """What makes an event: the status, the old bar and message, the
    cancel flag, the tree's last change and, last, the heartbeat."""
    return (
        job.status,
        job.progress,
        job.message,
        job.cancel_requested,
        job.updated_at,
        job.queue_position,
        job.wait_reason,
        job.alive_at,
    )


def _event(job: Job, reason: Literal["timeout", "untracked"] | None = None) -> JobEvent:
    return JobEvent(
        job_id=job.id,
        status=job.status,
        progress=job.progress,
        message=job.message,
        error=job.error,
        reason=reason,
        progress_tree=job.progress_tree,
        steps=job.steps,
        eta_seconds=job.eta_seconds,
        updated_at=job.updated_at,
        alive_at=job.alive_at,
        server_time=job.server_time,
        cancellable=job.cancellable,
        cancel_requested=job.cancel_requested,
        stalled_since=job.stalled_since,
        stalled_step=job.stalled_step,
        queue_position=job.queue_position,
        wait_reason=job.wait_reason,
    )


def _beat(job: Job) -> JobEvent:
    """The light event of a heartbeat: alive, nothing moved."""
    return JobEvent(
        job_id=job.id,
        status=job.status,
        progress=job.progress,
        message=job.message,
        alive_at=job.alive_at,
        updated_at=job.updated_at,
        server_time=job.server_time,
        cancellable=job.cancellable,
        cancel_requested=job.cancel_requested,
        stalled_since=job.stalled_since,
        stalled_step=job.stalled_step,
    )


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (
    Mount(router),
    Mount(events_router, "stream"),
)
