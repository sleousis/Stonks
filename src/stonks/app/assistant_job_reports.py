"""The chat that started a job shows its result by itself (CHAT-FAIL-36).

A chat tool that starts a job records the job with its chat
(``assistant_created_objects``). When the job ends, the chat gets one line
under its last answer: what ran, the verdict and a link. No model is
involved, so the line always comes, also after a restart, for a job that ran
on a lab worker, and when the job failed.

:meth:`JobReports.follow` looks every few seconds for jobs that ended and
were not reported. One loop covers every way a job can end, in this process
or another one. The line is stored on the message, so it is there after a
reload, and sent on the chat's event stream, so an open chat shows it at
once. It adds nothing when:

- the person cancelled the job,
- the assistant already read the finished job in that chat.

The line carries codes and counts, and the console writes the words, in the
reader's language. The verdict is the one of the finish notice
(:func:`stonks.app.lab_jobs.job_outcome`). The next question tells the model
which jobs ended (:func:`ended_jobs_note`), without figures: it has to read
the result first.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

import anyio
import anyio.to_thread

from stonks.app.jobs import Job, JobStore
from stonks.app.lab_jobs import job_outcome
from stonks.assistant.chat_store import ChatStore, CreatedObjectRow, MessageRow, path_to
from stonks.assistant.events import ChatEvent
from stonks.assistant.job_wait import JOB_READERS
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.assistant.runtime.eventlog import EventLog

__all__ = ["JOB_FINISHED", "JobReports", "ended_jobs_note", "job_notice"]

_log = get_logger("stonks.app.assistant_job_reports")

#: The notice kind the console draws (``NoticeKind`` in assistant-events.ts).
JOB_FINISHED = "job_finished"
#: How often ended jobs are looked for.
FOLLOW_SECONDS = 2.0
#: The wait after a pass that failed (a held or missing state file).
RETRY_SECONDS = 30.0
#: The name of the thread :meth:`JobReports.follow` reads on.
THREAD_NAME = "job-reports"
#: A plain error sentence longer than this is cut.
MAX_ERROR = 300
#: The model hears about at most this many ended jobs.
MAX_NOTED = 5
_ENDED = frozenset({"succeeded", "failed", "cancelled", "interrupted"})


def _subject(job: Job) -> str | None:
    """The strategy class a job ran ("Momentum"), when its request names one."""
    ref = job.params.get("strategy")
    path = ref.get("class_path") if isinstance(ref, dict) else None
    return path.rsplit(":", 1)[-1] if isinstance(path, str) and path else None


def job_notice(job: Job) -> dict[str, Any]:
    """The chat line for an ended ``job``: flat values, no words."""
    data: dict[str, Any] = {"jobId": job.id, "jobKind": job.kind, "status": job.status}
    subject = _subject(job)
    if subject is not None:
        data["subject"] = subject
    if job.status == "succeeded":
        outcome = job_outcome(job)
        data |= {"outcome": outcome.code, "count": outcome.count, "total": outcome.total}
    elif job.error:
        text = job.error.strip()
        data["error"] = text if len(text) <= MAX_ERROR else f"{text[: MAX_ERROR - 3].rstrip()}..."
    return {"kind": JOB_FINISHED, "data": data}


def _already_told(messages: Sequence[MessageRow], job_id: str) -> bool:
    """Whether a tool of this chat already returned the ended job."""
    for m in messages:
        if m.role != "tool" or m.tool_name not in JOB_READERS or job_id not in (m.content or ""):
            continue
        try:
            payload = json.loads(m.content)
        except ValueError:  # a shortened result: a second line does no harm
            continue
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            continue
        inner = result.get("job")
        job = inner if isinstance(inner, dict) else result
        if job.get("id") == job_id and job.get("status") in _ENDED:
            return True
    return False


def _place(
    messages: Sequence[MessageRow], path: Sequence[MessageRow], tool_call_id: str
) -> int | None:
    """The message the line goes under: the last answer of the open branch
    when the job was started on it, else the last answer of the turn that
    started it."""
    call = next((m for m in messages if m.role == "tool" and m.tool_call_id == tool_call_id), None)
    if call is None:
        return None
    if any(m.id == call.id for m in path) and path[-1].role == "assistant":
        return path[-1].id
    turn = [
        m.id
        for m in messages
        if m.role == "assistant" and m.turn_id is not None and m.turn_id == call.turn_id
    ]
    return turn[-1] if turn else None


class JobReports:
    """Adds the line of each ended job to its chat, once."""

    def __init__(self, store: ChatStore, events: EventLog, jobs: JobStore) -> None:
        self._store = store
        self._events = events
        self._jobs = jobs

    async def follow(self) -> None:
        """Report ended jobs until cancelled. The search runs on one thread of
        its own, so a held state file never stops the app's loop and the
        passes never take a worker from the requests."""
        loop = asyncio.get_running_loop()
        own = ThreadPoolExecutor(max_workers=1, thread_name_prefix=THREAD_NAME)

        def on_own_thread(fn: Callable[..., Any], *args: Any) -> Awaitable[Any]:
            return loop.run_in_executor(own, fn, *args)

        try:
            while True:
                pause = FOLLOW_SECONDS
                try:
                    await self.report_ended(on_own_thread)
                except Exception as exc:  # a later pass tries again
                    _log.warning("assistant.job_reports_failed", error=type(exc).__name__)
                    pause = RETRY_SECONDS
                await anyio.sleep(pause)
        finally:
            own.shutdown(wait=False, cancel_futures=True)

    async def report_ended(
        self, in_thread: Callable[..., Awaitable[Any]] = anyio.to_thread.run_sync
    ) -> int:
        """Report every job that ended since the last pass; how many chats
        got a line. ``in_thread`` runs the state file reads off the loop."""
        added = 0
        for row in await in_thread(self._store.ended_jobs):
            try:
                found = await in_thread(self._report, row)
                if found is not None:
                    # the event log belongs to the loop's thread
                    self._events.append(row.conversation_id, ChatEvent("notice", found))
                    added += 1
            except Exception as exc:  # one bad row never holds back the others
                _log.warning(
                    "assistant.job_report_failed", job_id=row.object_id, error=type(exc).__name__
                )
        return added

    def _report(self, row: CreatedObjectRow) -> dict[str, Any] | None:
        """Store the line for one job; the event to send, or None."""
        job = self._jobs.get(row.object_id)
        conv = self._store.conversation(row.conversation_id)
        if conv is None:
            return None
        messages = self._store.all_messages(conv.id)
        notice = job_notice(job)
        place = None
        if job.status != "cancelled" and not _already_told(messages, job.id):
            place = _place(messages, path_to(messages, conv.active_leaf_id), row.tool_call_id)
        if not self._store.report_job(job.id, place, notice) or place is None:
            return None
        return {**notice, "messageId": place}


def ended_jobs_note(
    store: ChatStore, conversation_id: str, message_id: int | None
) -> tuple[str, ...]:
    """A line for the model on the jobs the chat was told about, newest
    last, so it never says they still run. It gives no figures."""
    path = path_to(store.all_messages(conversation_id), message_id)
    ended = [
        n["data"]
        for m in path
        for n in m.meta.get("notices") or ()
        if isinstance(n, dict) and n.get("kind") == JOB_FINISHED and isinstance(n.get("data"), dict)
    ][-MAX_NOTED:]
    if not ended:
        return ()
    listed = ", ".join(f"{d.get('jobKind')} {d.get('jobId')} ({d.get('status')})" for d in ended)
    return (
        f"Jobs this chat started that have ended: {listed}. The person sees a line for each. "
        "Read a job with wait_for_job before you say anything about its result.",
    )
