"""Running one tool: its time limit, its progress, a busy store."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

import anyio

from stonks.assistant import catalog, job_wait, last_answer
from stonks.assistant.model import ToolCall
from stonks.assistant.tools import ToolBridge, ToolInfo, ToolOutcome
from stonks.assistant.turn.arguments import call_key
from stonks.assistant.turn.context import TurnContext, log
from stonks.assistant.turn.results import Results
from stonks.assistant.turn.types import WriteCheck
from stonks.assistant.turn.words import NOT_CHECKED_HINT, STORE_BUSY, TIMED_OUT, WRITE_CHECK_FAILED
from stonks.store.busy import is_lock_busy

PROGRESS_EVERY_SECONDS = 1.0
#: Words of a held database lock in a tool error: SQLite's own, DuckDB's
#: single writer, and the API's lake_busy and state_busy answers (CHAT-FAIL-21).
BUSY_MARKERS = (
    "database is locked",
    "database table is locked",
    "write-write conflict",
    "write conflict",
    "could not set lock",
    "busy with another write",
)
#: A busy store is tried once more after this wait (CHAT-FAIL-21).
BUSY_BACKOFF_SECONDS = 0.5


def _takes_progress(bridge: ToolBridge) -> bool:
    """Whether the bridge's ``call`` takes a ``progress`` callback (older
    bridges do not)."""
    try:
        return "progress" in inspect.signature(bridge.call).parameters
    except (TypeError, ValueError):
        return False


def _busy(error: str | None) -> bool:
    text = (error or "").lower()
    return any(marker in text for marker in BUSY_MARKERS)


class ToolRunner:
    """Runs a call the rules let through."""

    def __init__(
        self,
        ctx: TurnContext,
        *,
        results: Results,
        write_check: WriteCheck | None,
        give_way: Callable[[], bool],
    ) -> None:
        self.ctx = ctx
        self._results = results
        self._write_check = write_check
        self._give_way = give_way

    async def run(
        self, call: ToolCall, info: ToolInfo, arguments: dict[str, Any], *, writes: bool
    ) -> None:
        s = self.ctx.state
        if self.ctx.time.work_over:
            # what is left of the turn belongs to the answer, which names this call
            self._results.answer(
                call,
                {"ok": False, "error": last_answer.OUT_OF_TIME, "hint": NOT_CHECKED_HINT},
                status="not_run",
                reason=last_answer.OUT_OF_TIME_REASON,
                badge="changes" if writes else "reads",
                writes=writes,
            )
            s.not_started.append(call.name)
            self._results.not_checked(call, "timed_out")
            return
        if writes and self._write_check is not None:
            # the envelope's write rate: a burst refuses and freezes (fails closed)
            try:
                refusal = self._write_check(call.id, info.name)
            except Exception as exc:
                log.error("assistant.write_check_failed", error=type(exc).__name__)
                refusal = WRITE_CHECK_FAILED
            if refusal is not None:
                self._results.refuse(call, refusal, badge="changes", writes=True)
                return
        args_text = catalog.args_summary(info.name, arguments)
        index, total = self.ctx.calls.place.get(call.id, (1, 1))
        self.ctx.emit(
            "tool_meta",
            {
                "toolCallId": call.id,
                "tool": info.name,
                "label": catalog.label(info.name),
                "badge": "changes" if writes else "reads",
                "status": "running",
                "startedAt": self.ctx.wall_ms(),
                "argsSummary": args_text,
                "index": index,
                "total": total,
            },
        )
        self.ctx.status(
            "tool",
            step=s.steps,
            maxSteps=self.ctx.max_steps,
            toolLabel=catalog.label(info.name),
            label=catalog.status_label(info.name, args_text),
        )
        waits = info.name in job_wait.JOB_WAITERS
        started = self.ctx.clock()
        progress = self._progress_for(call.id)

        async def once(args: dict[str, Any]) -> ToolOutcome:
            """One call inside its time limit, tried again once on a busy store."""
            limit = self.ctx.cfg.tool_timeout_seconds
            # a read stops when the work does; a write, and a wait that stops by
            # itself, may finish inside the time kept for the answer
            left = self.ctx.time.left() if writes or waits else self.ctx.time.work_left()
            if left is not None:
                limit = max(0.5, min(limit, left))
            out = await self._attempt(info.name, args, limit, writes=writes, progress=progress)
            if out.ok or not _busy(out.error):
                return out
            await anyio.sleep(BUSY_BACKOFF_SECONDS)
            out = await self._attempt(info.name, args, limit, writes=writes, progress=progress)
            if not out.ok and _busy(out.error):
                return ToolOutcome(ok=False, error=STORE_BUSY)
            return out

        if waits:
            outcome = await job_wait.in_steps(
                once,
                arguments,
                work_left=self.ctx.time.work_left,
                give_way=self._give_way,
                clock=self.ctx.clock,
                tool_seconds=self.ctx.cfg.tool_timeout_seconds,
            )
        else:
            outcome = await once(arguments)
        if outcome.ok and job_wait.polls(info.name, outcome.content):
            # asking again for a job that still runs is no loop (CHAT-TOOL-12)
            self.ctx.calls.seen.pop(call_key(info.name, arguments), None)
        duration = int((self.ctx.clock() - started) * 1000)
        s.tool_ms += duration
        self._results.outcome(
            call,
            outcome,
            badge="changes" if writes else "reads",
            duration_ms=duration,
            writes=writes,
        )

    def _progress_for(self, tool_call_id: str) -> Callable[[dict[str, Any]], None]:
        """A tool's progress as ``stonks.tool_progress``, at most once a second."""
        last: list[float] = []

        def progress(update: dict[str, Any]) -> None:
            now = self.ctx.clock()
            if last and now - last[0] < PROGRESS_EVERY_SECONDS:
                return
            last[:] = [now]
            value: dict[str, Any] = {"toolCallId": tool_call_id}
            if update.get("message"):
                value["message"] = str(update["message"])[:120]
            if update.get("pct") is not None:
                value["pct"] = max(0, min(100, round(float(update["pct"]))))
            if update.get("jobId"):
                value["jobId"] = str(update["jobId"])
            self.ctx.emit("tool_progress", value)

        return progress

    async def _bridge_call(
        self,
        name: str,
        arguments: dict[str, Any],
        progress: Callable[[dict[str, Any]], None] | None,
    ) -> ToolOutcome:
        if progress is not None and _takes_progress(self.ctx.bridge):
            return await self.ctx.bridge.call(name, arguments, progress=progress)
        return await self.ctx.bridge.call(name, arguments)

    async def _attempt(
        self,
        name: str,
        arguments: dict[str, Any],
        limit: float,
        *,
        writes: bool,
        progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> ToolOutcome:
        try:
            if writes:
                # Stop never cuts a write in half: it finishes or fails on its own
                self.ctx.state.write_running = True
                try:
                    with anyio.CancelScope(shield=True), anyio.fail_after(limit):
                        return await self._bridge_call(name, arguments, progress)
                finally:
                    self.ctx.state.write_running = False
            with anyio.fail_after(limit):
                return await self._bridge_call(name, arguments, progress)
        except TimeoutError:
            return ToolOutcome(
                ok=False, error=TIMED_OUT.format(seconds=round(limit, 1)), content="timed_out"
            )
        except Exception as exc:  # a tool crashed: report, never raise into the turn
            if is_lock_busy(exc):  # a raw lock error is busy, not broken (CHAT-FAIL-21)
                return ToolOutcome(ok=False, error="database is locked")
            return ToolOutcome(ok=False, error=f"the tool failed ({type(exc).__name__})")
