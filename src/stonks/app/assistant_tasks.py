"""People's own repeated tasks for the assistant (CHAT-TASK, docs/assistant.md).

A person saves a question, a schedule and an optional condition. When the
time comes the question runs as a normal chat turn with nobody there
(:mod:`stonks.app.assistant_chat_unattended`): read tools only, in a chat of
its own, on the local model. Tasks never place, draft or approve an order.

:meth:`AssistantTaskService.follow` looks every few seconds and works from
the stored rows alone, so a restart loses nothing: a run an update paused is
followed to its second half, and one a crash cut off is reported as failed.
One scheduled run is worked at a time, behind the person's own messages.

What the person hears, through the notification router and so through their
own channels (the feed, Web Push, email, Telegram):

- an answer: one fixed sentence that opens the chat,
- a run that failed,
- once a day, that runs were missed (the app was off, the model did not
  answer).

Nothing when their condition is not met or when the run read the same data
as last time (:func:`stonks.assistant.tasks.evidence`), and nothing for a run
they stopped or started by hand. A notice names no task, ticker or figure
(CHAT-PHONE-14).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Annotated, Any
from urllib.parse import quote

import anyio
from anyio import to_thread
from pydantic import Field, StringConstraints

from stonks.accounts.users import UserRepository
from stonks.app.assistant import AssistantService
from stonks.app.assistant_chat import MESSAGE_QUOTA, AssistantChatService, fallback_title
from stonks.app.assistant_chat_unattended import UnattendedEnd, UnattendedTurn
from stonks.app.assistant_views import Camel, CamelIn, ChatError
from stonks.app.context import AppContext
from stonks.app.serialize import UtcDatetime
from stonks.assistant import tasks
from stonks.assistant.chat_store import MessageRow, now_iso
from stonks.assistant.task_store import (
    RunRow,
    RunStatus,
    TaskLimit,
    TaskRow,
    TaskStore,
    TaskTerms,
)
from stonks.assistant.tasks import Schedule, TaskSettings
from stonks.auth import Permission, Principal, require
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.quotas.service import quotas_for

_log = get_logger("stonks.app.assistant_tasks")

FOLLOW_SECONDS = 5.0
RETRY_SECONDS = 30.0
#: Longest wait for the model server's sign of life, and how long a silent
#: one is left alone.
PING_SECONDS = 15.0
MODEL_RETRY_SECONDS = 60.0
#: A run with no chat this long after its start never got one.
START_GRACE = timedelta(minutes=2)
#: Endings that leave an answer worth reading.
ANSWERED = frozenset({"answered", "deadline", "max_steps", "loop_detected", "length"})

#: The only words a task's notices carry (CHAT-TASK-5).
TOLD = ("One of your tasks has an answer", "Open it to read it.")
FAILED = ("One of your tasks could not finish", "Open your tasks to see why.")
MISSED = ("Some of your tasks did not run", "Open your tasks to see why.")

InThread = Callable[..., Awaitable[Any]]


class TaskWrite(CamelIn):
    """A task as the person sets it. A change sends the whole task again."""

    #: Empty: the first words of the question.
    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = ""
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    #: "Only tell me when ...", in the person's own words. Null: tell whenever
    #: something changed.
    condition: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = (
        None
    )
    schedule: Schedule
    #: The portfolio the question is about. Null: any of theirs.
    portfolio_id: str | None = Field(default=None, max_length=64)
    enabled: bool = True


class TaskRunView(Camel):
    id: str
    scheduled_for: UtcDatetime
    started_at: UtcDatetime
    finished_at: UtcDatetime | None
    #: told, quiet, failed, missed, stopped or running.
    status: RunStatus
    #: Why a quiet run was quiet (``condition``, ``same``) or a run failed
    #: or was missed (``app_off``, ``busy``, ``model_down``, ``off``,
    #: ``too_long``, ``no_answer``, ``interrupted``, ``portfolio_gone``).
    reason: str | None
    #: The person started it by hand.
    manual: bool
    #: The chat with the answer, null once it is deleted.
    conversation_id: str | None


class TaskView(Camel):
    id: str
    title: str
    question: str
    condition: str | None
    schedule: Schedule
    portfolio_id: str | None
    enabled: bool
    #: Null while the task is off or all tasks are paused.
    next_run_at: UtcDatetime | None
    last_run: TaskRunView | None


class TasksView(Camel):
    #: Tasks run on this install: they are on and there is a model.
    available: bool
    #: The person paused all their tasks and briefings.
    paused: bool
    limit: int
    #: Exchanges a task can follow, by market code.
    calendars: list[str]
    items: list[TaskView]


class TasksPause(CamelIn):
    paused: bool


class TaskRunsView(Camel):
    items: list[TaskRunView]


class TaskStarted(Camel):
    conversation_id: str


def _run_view(run: RunRow) -> TaskRunView:
    return TaskRunView(
        id=run.id,
        scheduled_for=run.scheduled_for,
        started_at=run.started_at,
        finished_at=run.finished_at,
        status=run.status,
        reason=run.reason,
        manual=run.manual,
        conversation_id=run.conversation_id,
    )


def _missing() -> ChatError:
    return ChatError("No such task.", code="not_found", status=404)


class AssistantTaskService:
    def __init__(
        self,
        context: AppContext,
        assistant: AssistantService,
        chat: AssistantChatService,
        *,
        clock: Clock = SYSTEM_CLOCK,
        publish: Callable[[Event], Any] | None = None,
    ) -> None:
        self._ctx = context
        self._assistant = assistant
        self._chat = chat
        self._clock = clock
        self._publish = publish
        self.store = TaskStore(context.state)
        #: Why a due task still waits, by task id: the reason if it is missed.
        self._waits: dict[str, str] = {}
        self._model_silent_until = 0.0

    @property
    def config(self) -> TaskSettings:
        return self._ctx.settings.assistant.tasks

    @property
    def available(self) -> bool:
        return self.config.enabled and self._assistant.config.enabled

    # ---- the person's tasks ----------------------------------------------------------

    def view(self, principal: Principal) -> TasksView:
        require(principal, Permission.READ)
        owner = principal.user_id
        paused = self.store.paused(owner)
        return TasksView(
            available=self.available,
            paused=paused,
            limit=self.config.max_per_person,
            calendars=sorted(tasks.CALENDARS),
            items=[self._task_view(t, paused) for t in self.store.tasks(owner)],
        )

    def _task_view(self, task: TaskRow, paused: bool) -> TaskView:
        last = self.store.runs(task.owner_id, task.id, 1)
        return TaskView(
            id=task.id,
            title=task.terms.title,
            question=task.terms.question,
            condition=task.terms.condition,
            schedule=tasks.read_schedule(task.terms.schedule_json),
            portfolio_id=task.terms.portfolio_id,
            enabled=task.terms.enabled,
            next_run_at=None if paused else task.next_run_at,
            last_run=_run_view(last[0]) if last else None,
        )

    def _one(self, principal: Principal, task_id: str) -> TaskRow:
        task = self.store.task(principal.user_id, task_id)
        if task is None:
            raise _missing()
        return task

    def _terms(self, principal: Principal, body: TaskWrite) -> tuple[TaskTerms, datetime | None]:
        # a task on a portfolio closed since can still be turned off: it reads nothing
        if (
            body.enabled
            and body.portfolio_id is not None
            and not self._owns(principal.user_id, body.portfolio_id)
        ):
            raise ChatError("No such portfolio.", code="not_found", status=404)
        terms = TaskTerms(
            title=body.title or fallback_title(body.question),
            question=body.question,
            condition=body.condition or None,
            schedule_json=body.schedule.model_dump_json(),
            portfolio_id=body.portfolio_id,
            enabled=body.enabled,
        )
        return terms, tasks.next_run(body.schedule, self._clock.now()) if body.enabled else None

    def _owns(self, owner_id: str, portfolio_id: str) -> bool:
        with self._ctx.state() as state:
            return bool(
                state.sql(
                    "SELECT 1 FROM portfolios WHERE id = ? AND owner_id = ?"
                    " AND status != 'archived'",
                    [portfolio_id, owner_id],
                )
            )

    def create(self, principal: Principal, body: TaskWrite) -> TaskView:
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        terms, next_run_at = self._terms(principal, body)
        limit = self.config.max_per_person
        try:
            task_id = self.store.create(
                principal.user_id,
                terms,
                next_run_at=next_run_at,
                limit=limit,
                now=self._clock.now(),
            )
        except TaskLimit:
            raise ChatError(
                f"You have {limit} tasks, the most one person can have. Delete one first.",
                code="quota",
                status=409,
            ) from None
        return self._shown(principal, task_id)

    def change(self, principal: Principal, task_id: str, body: TaskWrite) -> TaskView:
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        terms, next_run_at = self._terms(principal, body)
        if not self.store.change(
            principal.user_id, task_id, terms, next_run_at=next_run_at, now=self._clock.now()
        ):
            raise _missing()
        return self._shown(principal, task_id)

    def _shown(self, principal: Principal, task_id: str) -> TaskView:
        return self._task_view(self._one(principal, task_id), self.store.paused(principal.user_id))

    async def delete(self, principal: Principal, task_id: str) -> None:
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        running = [r for r, t in self.store.open_runs() if t.id == task_id]
        if not self.store.delete(principal.user_id, task_id):
            raise _missing()
        for run in running:
            await self._stop(run)

    def runs(self, principal: Principal, task_id: str) -> TaskRunsView:
        require(principal, Permission.READ)
        self._one(principal, task_id)
        rows = self.store.runs(principal.user_id, task_id, self.config.keep_runs)
        return TaskRunsView(items=[_run_view(r) for r in rows])

    def set_paused(self, principal: Principal, body: TasksPause) -> TasksView:
        """Hold every task and briefing of the person, or go on from now."""
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        owner, now = principal.user_id, self._clock.now()
        if body.paused:
            self.store.pause(owner, now)
        elif self.store.paused(owner):
            next_runs = {
                t.id: tasks.next_run(tasks.read_schedule(t.terms.schedule_json), now)
                for t in self.store.tasks(owner)
                if t.terms.enabled
            }
            self.store.resume(owner, next_runs)
        return self.view(principal)

    async def run_now(self, principal: Principal, task_id: str) -> TaskStarted:
        """Run the task once now, as a message of the person's: it counts as
        one, the schedule stays as it is, and it sends no notice."""
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        task = self._one(principal, task_id)
        if not self.available:
            raise ChatError("Tasks are off on this install.", code="not_configured", status=503)
        if not self._chat.can_start_unattended(principal.user_id):
            raise ChatError(
                "Another answer is still running. Stop it or wait for it.",
                code="busy",
                status=409,
            )
        portfolio_id = task.terms.portfolio_id
        if portfolio_id and not self._owns(principal.user_id, portfolio_id):
            raise ChatError(
                "Its portfolio is closed. Change the task and pick another one.",
                code="conflict",
                status=409,
            )
        quotas_for(self._ctx).charge(principal.user_id, MESSAGE_QUOTA)
        run_id = self.store.run_now(task, self._clock.now())
        turn = self._start(run_id, task, manual=True)
        if turn is None:
            raise ChatError("The task could not start. Try again.", code="busy", status=409)
        return TaskStarted(conversation_id=turn.conversation_id)

    # ---- the runs --------------------------------------------------------------------

    async def follow(self) -> None:
        """Start due tasks and end finished runs until cancelled. The state
        file is read on one thread of its own, never on the app's loop."""
        loop = asyncio.get_running_loop()
        own = ThreadPoolExecutor(max_workers=1, thread_name_prefix="assistant-tasks")

        def on_own_thread(fn: Callable[..., Any], *args: Any) -> Awaitable[Any]:
            return loop.run_in_executor(own, fn, *args)

        try:
            while True:
                pause = FOLLOW_SECONDS
                try:
                    await self.step(on_own_thread)
                except Exception as exc:  # a later pass tries again
                    _log.warning("assistant.tasks_failed", error=type(exc).__name__)
                    pause = RETRY_SECONDS
                await anyio.sleep(pause)
        finally:
            own.shutdown(wait=False, cancel_futures=True)

    async def step(self, in_thread: InThread = to_thread.run_sync) -> None:
        """One pass: end what finished, miss what is too late, start one."""
        running = 0
        for run, task in await in_thread(self.store.open_runs):
            try:
                ended = await self._settle(run, task, in_thread)
            except Exception as exc:  # one bad run never holds back the others
                _log.warning(
                    "assistant.task_settle_failed", run_id=run.id, error=type(exc).__name__
                )
                ended = False
            running += not ended and not run.manual
        waiting: list[TaskRow] = []
        for task in await in_thread(self.store.due, self._clock.now()):
            if not await in_thread(self._miss, task):
                waiting.append(task)
        self._waits = {t.id: self._waits.get(t.id, "busy") for t in waiting}
        if not waiting or running or self._chat.runtime.draining:
            return
        if not self.available:
            self._waits = {t.id: "off" for t in waiting}
            return
        if not await self._model_up():
            self._waits = {t.id: "model_down" for t in waiting}
            return
        for task in waiting:
            if not await in_thread(self._chat.can_start_unattended, task.owner_id):
                self._waits[task.id] = "busy"
                continue
            run_id = await in_thread(self._claim, task, None)
            if run_id is not None:
                self._waits.pop(task.id, None)
                self._start(run_id, task)
                return

    def _claim(self, task: TaskRow, missed: str | None) -> str | None:
        now = self._clock.now()
        after = max(now, task.next_run_at or now)
        following = tasks.next_run(tasks.read_schedule(task.terms.schedule_json), after)
        return self.store.claim(task, next_run_at=following, now=now, missed=missed)

    def _miss(self, task: TaskRow) -> bool:
        """End a run whose time is too long gone, and say so once a day."""
        now = self._clock.now()
        if task.next_run_at is None or now - task.next_run_at <= timedelta(
            minutes=self.config.late_minutes
        ):
            return False
        # nothing here saw it wait: the app did not run at its time
        reason = self._waits.get(task.id, "app_off")
        if self._claim(task, reason) is not None:
            _log.info("assistant.task_missed", task_id=task.id, reason=reason)
            self._tell(task.owner_id, MISSED, f"assistant-task-missed:{now.date().isoformat()}")
        return True

    async def _model_up(self) -> bool:
        if time.monotonic() < self._model_silent_until:
            return False
        try:
            with anyio.fail_after(PING_SECONDS):
                await self._assistant.model_factory(self._assistant.config).ping()
        except Exception as exc:  # any failure: no task can be answered now
            _log.warning("assistant.task_model_down", error=type(exc).__name__)
            self._model_silent_until = time.monotonic() + MODEL_RETRY_SECONDS
            return False
        return True

    def _start(self, run_id: str, task: TaskRow, manual: bool = False) -> UnattendedTurn | None:
        """Start the turn of a claimed run, on the loop's thread."""
        terms = task.terms
        if terms.portfolio_id and not self._owns(task.owner_id, terms.portfolio_id):
            self._fail(run_id, task, "portfolio_gone", manual)
            return None
        try:
            with self._ctx.state() as state:
                user = UserRepository(state).get(task.owner_id)
            turn = self._chat.start_unattended(
                user,
                terms.title,
                tasks.prompt(terms.question, terms.condition),
                notes=tasks.notes(terms.condition),
                portfolio_id=terms.portfolio_id,
                use_loaded=self.config.use_loaded_model,
            )
        except ChatError:  # the person's own message or an update came first
            if manual:
                self._fail(run_id, task, "busy", manual)
            else:
                self.store.release(run_id, task)
                self._waits[task.id] = "busy"
            return None
        except Exception as exc:
            _log.warning("assistant.task_start_failed", task_id=task.id, error=type(exc).__name__)
            self._fail(run_id, task, "interrupted", manual)
            return None
        self.store.attach(run_id, turn.conversation_id, turn.turn_id)
        return turn

    async def _settle(self, run: RunRow, task: TaskRow, in_thread: InThread) -> bool:
        """End the run when its turn ended. False while it goes on."""
        age = self._clock.now() - run.started_at
        if run.turn_id is None:
            if age < START_GRACE:
                return False
            await in_thread(self._fail, run, task, "interrupted")
            return True
        if run.conversation_id is None:  # the person deleted its chat
            await in_thread(self._finish, run, "stopped", None)
            return True
        end = await in_thread(
            self._chat.unattended_end, UnattendedTurn(run.conversation_id, run.turn_id)
        )
        if end is not None:
            await in_thread(self._close, run, task, end)
            return True
        if age <= timedelta(minutes=self.config.run_minutes):
            return False
        await in_thread(self._fail, run, task, "too_long")
        await self._stop(run)
        return True

    async def _stop(self, run: RunRow) -> None:
        """Stop the run's turn, also its second half after an update."""
        if run.conversation_id is None or run.turn_id is None:
            return
        running = self._chat.store.running_in(run.conversation_id)
        if running is not None:
            await self._chat.runtime.stop(running.id)
        else:
            self._chat.store.settle_paused(run.turn_id, status="stopped", outcome="stopped")

    def _close(self, run: RunRow, task: TaskRow, end: UnattendedEnd) -> None:
        """What an ended turn means for the person."""
        if end.ending == "stopped":  # they stopped it: they know
            self._finish(run, "stopped", None)
            return
        if end.message is None or end.ending not in ANSWERED:
            self._fail(run, task, "interrupted" if end.ending == "interrupted" else "no_answer")
            return
        tell, text = True, end.message.content
        if task.terms.condition:
            tell, text = tasks.verdict(text)
            if text and text != end.message.content:  # only the verdict: it is the answer
                self._chat.store.update_message(end.message.id, content=text)
        read = [
            (m.tool_name or "", m.content)
            for m in self._chat.store.all_messages(end.conversation_id)
            if m.role == "tool"
        ]
        digest = tasks.evidence(read, run.started_at)
        if run.manual:
            self._finish(run, "told", None, (task.id, digest))
        elif not tell:
            self._quiet(run, end.conversation_id, "condition", (task.id, None))
        elif digest is not None and digest == task.last_evidence:
            self._quiet(run, end.conversation_id, "same", (task.id, digest))
        elif self._finish(run, "told", None, (task.id, digest)):
            self._tell(task.owner_id, TOLD, f"assistant-task:{run.id}", end.message)

    def _quiet(
        self, run: RunRow, conversation_id: str, reason: str, evidence: tuple[str, str | None]
    ) -> None:
        """Nothing to tell: the chat goes to the archive, and the task's
        earlier silent chats go to the bin."""
        if not self._finish(run, "quiet", reason, evidence):
            return
        chats = self._chat.store
        chats.update(conversation_id, archived_at=now_iso())
        purge = self._clock.now() + timedelta(days=self._chat.config.deleted_retention_days)
        for old in self.store.quiet_chats_before(run):
            chats.update(old, deleted_at=now_iso(), purge_after=now_iso(purge))

    def _finish(
        self,
        run: RunRow | str,
        status: RunStatus,
        reason: str | None,
        evidence: tuple[str, str | None] | None = None,
    ) -> bool:
        return self.store.finish(
            run,
            status,
            now=self._clock.now(),
            reason=reason,
            evidence=evidence,
            keep=self.config.keep_runs,
        )

    def _fail(self, run: RunRow | str, task: TaskRow, reason: str, manual: bool = False) -> None:
        run_id = run if isinstance(run, str) else run.id
        if not self._finish(run, "failed", reason):
            return
        _log.warning("assistant.task_failed", task_id=task.id, run_id=run_id, reason=reason)
        if manual or (not isinstance(run, str) and run.manual):
            return  # the person is looking at it
        self._tell(task.owner_id, FAILED, f"assistant-task:{run_id}")

    def _tell(
        self, owner_id: str, words: tuple[str, str], key: str, answer: MessageRow | None = None
    ) -> None:
        """One notice through the person's own channels, which opens the
        ``answer`` or else the tasks page. A notice that cannot
        go out never harms the run: its end is on the tasks page."""
        event = Event(
            category="briefing",
            title=words[0],
            body=words[1],
            audience=Audience.users(owner_id),
            dedupe_key=key,
            deep_link=f"/assistant/{quote(answer.conversation_id, safe='')}?m={answer.id}"
            if answer is not None
            else "/assistant/tasks",
        )
        try:
            if self._publish is not None:
                self._publish(event)
                return
            from stonks.notify.router import configured_router

            with self._ctx.state() as state:
                configured_router(state).publish(event)
        except Exception as exc:
            _log.warning("assistant.task_notice_failed", error=type(exc).__name__)
