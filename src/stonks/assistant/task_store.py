"""Storage of people's tasks and their runs (migration 164).

Every read and write of a person's task names its owner, so another
person's task reads as missing. A run starts through :meth:`TaskStore.claim`
only: it moves ``next_run_at`` on and writes the run in one transaction, so
one due time never runs twice.
"""

from __future__ import annotations

import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from stonks.assistant.chat_store import StateFactory

RunStatus = Literal["running", "told", "quiet", "failed", "missed", "stopped"]


class TaskLimit(RuntimeError):
    """The person already has as many tasks as allowed."""


@dataclass(frozen=True)
class TaskTerms:
    """What the person set."""

    title: str
    question: str
    condition: str | None
    schedule_json: str
    portfolio_id: str | None
    enabled: bool


@dataclass(frozen=True)
class RunRow:
    id: str
    task_id: str
    owner_id: str
    scheduled_for: datetime
    started_at: datetime
    finished_at: datetime | None
    status: RunStatus
    reason: str | None
    manual: bool
    #: None once its chat is gone.
    conversation_id: str | None
    turn_id: str | None


@dataclass(frozen=True)
class TaskRow:
    id: str
    owner_id: str
    terms: TaskTerms
    next_run_at: datetime | None
    last_evidence: str | None
    created_at: datetime


def _iso(at: datetime | None) -> str | None:
    return at.astimezone(UTC).isoformat(timespec="microseconds") if at is not None else None


def _at(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


def _task(r: Any) -> TaskRow:
    return TaskRow(
        id=r["id"],
        owner_id=r["owner_id"],
        terms=TaskTerms(
            title=r["title"],
            question=r["question"],
            condition=r["condition"],
            schedule_json=r["schedule_json"],
            portfolio_id=r["portfolio_id"],
            enabled=bool(r["enabled"]),
        ),
        next_run_at=_at(r["next_run_at"]),
        last_evidence=r["last_evidence"],
        created_at=datetime.fromisoformat(r["created_at"]),
    )


def _run(r: Any) -> RunRow:
    return RunRow(
        id=r["id"],
        task_id=r["task_id"],
        owner_id=r["owner_id"],
        scheduled_for=datetime.fromisoformat(r["scheduled_for"]),
        started_at=datetime.fromisoformat(r["started_at"]),
        finished_at=_at(r["finished_at"]),
        status=r["status"],
        reason=r["reason"],
        manual=bool(r["manual"]),
        conversation_id=r["chat_id"],
        turn_id=r["turn_id"],
    )


#: A run with its chat, or no chat once that is deleted.
_RUNS = (
    "SELECT r.*, c.id AS chat_id FROM assistant_task_runs r LEFT JOIN assistant_conversations c"
    " ON c.id = r.conversation_id AND c.deleted_at IS NULL"
)


def is_paused(state: Any, user_id: str) -> bool:
    """Whether the person paused all their tasks and briefings."""
    return bool(state.sql("SELECT 1 FROM assistant_task_pauses WHERE user_id = ?", [user_id]))


class TaskStore:
    def __init__(self, state_factory: StateFactory) -> None:
        self._state = state_factory

    # ---- the person's tasks ----------------------------------------------------------

    def tasks(self, owner_id: str) -> list[TaskRow]:
        with self._state() as state:
            rows = state.sql(
                "SELECT * FROM assistant_tasks WHERE owner_id = ? ORDER BY created_at, id",
                [owner_id],
            )
        return [_task(r) for r in rows]

    def task(self, owner_id: str, task_id: str) -> TaskRow | None:
        with self._state() as state:
            rows = state.sql(
                "SELECT * FROM assistant_tasks WHERE id = ? AND owner_id = ?", [task_id, owner_id]
            )
        return _task(rows[0]) if rows else None

    def create(
        self,
        owner_id: str,
        terms: TaskTerms,
        *,
        next_run_at: datetime | None,
        limit: int,
        now: datetime,
    ) -> str:
        task_id = f"tsk_{secrets.token_hex(8)}"
        with self._state() as state, state.transaction():
            have = state.sql(
                "SELECT COUNT(*) AS n FROM assistant_tasks WHERE owner_id = ?", [owner_id]
            )[0]["n"]
            if have >= limit:
                raise TaskLimit(owner_id)
            state.execute(
                "INSERT INTO assistant_tasks (id, owner_id, title, question, condition,"
                " schedule_json, portfolio_id, enabled, next_run_at, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    task_id,
                    owner_id,
                    terms.title,
                    terms.question,
                    terms.condition,
                    terms.schedule_json,
                    terms.portfolio_id,
                    int(terms.enabled),
                    _iso(next_run_at),
                    _iso(now),
                    _iso(now),
                ],
            )
        return task_id

    def change(
        self,
        owner_id: str,
        task_id: str,
        terms: TaskTerms,
        *,
        next_run_at: datetime | None,
        now: datetime,
    ) -> bool:
        """New terms. The next run compares with nothing: it is another question."""
        with self._state() as state:
            done = state.execute(
                "UPDATE assistant_tasks SET title = ?, question = ?, condition = ?,"
                " schedule_json = ?, portfolio_id = ?, enabled = ?, next_run_at = ?,"
                " last_evidence = NULL, updated_at = ? WHERE id = ? AND owner_id = ?",
                [
                    terms.title,
                    terms.question,
                    terms.condition,
                    terms.schedule_json,
                    terms.portfolio_id,
                    int(terms.enabled),
                    _iso(next_run_at),
                    _iso(now),
                    task_id,
                    owner_id,
                ],
            ).rowcount
        return bool(done)

    def delete(self, owner_id: str, task_id: str) -> bool:
        """The task and its history go. The chats of its runs stay."""
        with self._state() as state, state.transaction():
            done = state.execute(
                "DELETE FROM assistant_tasks WHERE id = ? AND owner_id = ?", [task_id, owner_id]
            ).rowcount
            if done:
                state.execute("DELETE FROM assistant_task_runs WHERE task_id = ?", [task_id])
        return bool(done)

    def runs(self, owner_id: str, task_id: str, limit: int) -> list[RunRow]:
        """The newest runs first."""
        with self._state() as state:
            rows = state.sql(
                f"{_RUNS} WHERE r.task_id = ? AND r.owner_id = ?"
                " ORDER BY r.started_at DESC, r.rowid DESC LIMIT ?",
                [task_id, owner_id, limit],
            )
        return [_run(r) for r in rows]

    # ---- pause all -------------------------------------------------------------------

    def paused(self, owner_id: str) -> bool:
        with self._state() as state:
            return is_paused(state, owner_id)

    def pause(self, owner_id: str, now: datetime) -> None:
        with self._state() as state:
            state.execute(
                "INSERT INTO assistant_task_pauses (user_id, paused_at) VALUES (?, ?)"
                " ON CONFLICT(user_id) DO NOTHING",
                [owner_id, _iso(now)],
            )

    def resume(self, owner_id: str, next_runs: dict[str, datetime | None]) -> None:
        """Go on from now: a time that passed while paused is not a missed run."""
        with self._state() as state, state.transaction():
            state.execute("DELETE FROM assistant_task_pauses WHERE user_id = ?", [owner_id])
            for task_id, at in next_runs.items():
                state.execute(
                    "UPDATE assistant_tasks SET next_run_at = ? WHERE id = ? AND owner_id = ?",
                    [_iso(at), task_id, owner_id],
                )

    # ---- the runs --------------------------------------------------------------------

    def due(self, now: datetime) -> list[TaskRow]:
        """Tasks whose time has come, the longest waiting first."""
        with self._state() as state:
            rows = state.sql(
                "SELECT t.* FROM assistant_tasks t JOIN users u ON u.id = t.owner_id"
                " WHERE t.enabled = 1 AND t.next_run_at IS NOT NULL AND t.next_run_at <= ?"
                " AND u.status = 'active' AND NOT EXISTS"
                " (SELECT 1 FROM assistant_task_pauses p WHERE p.user_id = t.owner_id)"
                " ORDER BY t.next_run_at, t.id",
                [_iso(now)],
            )
        return [_task(r) for r in rows]

    def open_runs(self) -> list[tuple[RunRow, TaskRow]]:
        """Every run that has not ended, with its task."""
        with self._state() as state:
            runs = [_run(r) for r in state.sql(f"{_RUNS} WHERE r.status = 'running'")]
            tasks = {
                t["id"]: _task(t)
                for r in runs
                for t in state.sql("SELECT * FROM assistant_tasks WHERE id = ?", [r.task_id])
            }
        return [(r, tasks[r.task_id]) for r in runs if r.task_id in tasks]

    def claim(
        self,
        task: TaskRow,
        *,
        next_run_at: datetime | None,
        now: datetime,
        missed: str | None = None,
    ) -> str | None:
        """Take the task's due time: its run, or None when it was taken or
        the task changed meanwhile. ``missed`` ends the run at once."""
        run_id = f"trr_{secrets.token_hex(8)}"
        with self._state() as state, state.transaction():
            taken = state.execute(
                "UPDATE assistant_tasks SET next_run_at = ? WHERE id = ? AND enabled = 1"
                " AND next_run_at = ?",
                [_iso(next_run_at), task.id, _iso(task.next_run_at)],
            ).rowcount
            if not taken:
                return None
            state.execute(
                "INSERT INTO assistant_task_runs (id, task_id, owner_id, scheduled_for,"
                " started_at, finished_at, status, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    run_id,
                    task.id,
                    task.owner_id,
                    _iso(task.next_run_at),
                    _iso(now),
                    _iso(now) if missed else None,
                    "missed" if missed else "running",
                    missed,
                ],
            )
        return run_id

    def release(self, run_id: str, task: TaskRow) -> None:
        """Undo a claim whose turn could not start yet: the task is due again
        at the same time, unless the person changed it meanwhile."""
        with self._state() as state, state.transaction():
            state.execute(
                "UPDATE assistant_tasks SET next_run_at = ? WHERE id = ? AND enabled = 1"
                " AND updated_at <= (SELECT started_at FROM assistant_task_runs WHERE id = ?)",
                [_iso(task.next_run_at), task.id, run_id],
            )
            state.execute("DELETE FROM assistant_task_runs WHERE id = ?", [run_id])

    def run_now(self, task: TaskRow, now: datetime) -> str:
        """A run the person asked for: the schedule stays as it is."""
        run_id = f"trr_{secrets.token_hex(8)}"
        with self._state() as state:
            state.execute(
                "INSERT INTO assistant_task_runs (id, task_id, owner_id, scheduled_for,"
                " started_at, status, manual) VALUES (?, ?, ?, ?, ?, 'running', 1)",
                [run_id, task.id, task.owner_id, _iso(now), _iso(now)],
            )
        return run_id

    def attach(self, run_id: str, conversation_id: str, turn_id: str) -> None:
        with self._state() as state:
            state.execute(
                "UPDATE assistant_task_runs SET conversation_id = ?, turn_id = ? WHERE id = ?",
                [conversation_id, turn_id, run_id],
            )

    def finish(
        self,
        run: RunRow | str,
        status: RunStatus,
        *,
        now: datetime,
        reason: str | None = None,
        evidence: tuple[str, str | None] | None = None,
        keep: int | None = None,
    ) -> bool:
        """End a run, once. ``evidence`` is ``(task id, digest)`` to remember
        for the next one, unless the task changed during the run: the new
        question was never answered. ``keep`` drops the task's older runs."""
        run_id = run if isinstance(run, str) else run.id
        with self._state() as state, state.transaction():
            done = state.execute(
                "UPDATE assistant_task_runs SET status = ?, reason = ?, finished_at = ?"
                " WHERE id = ? AND status = 'running'",
                [status, reason, _iso(now), run_id],
            ).rowcount
            if not done:
                return False
            if evidence is not None:
                state.execute(
                    "UPDATE assistant_tasks SET last_evidence = ? WHERE id = ? AND updated_at <="
                    " (SELECT started_at FROM assistant_task_runs WHERE id = ?)",
                    [evidence[1], evidence[0], run_id],
                )
            if keep is not None:
                state.execute(
                    "DELETE FROM assistant_task_runs WHERE status <> 'running' AND id IN"
                    " (SELECT id FROM assistant_task_runs WHERE task_id ="
                    " (SELECT task_id FROM assistant_task_runs WHERE id = ?)"
                    " ORDER BY started_at DESC, rowid DESC LIMIT -1 OFFSET ?)",
                    [run_id, keep],
                )
        return True

    def quiet_chats_before(self, run: RunRow) -> Sequence[str]:
        """Chats of the task's earlier silent runs that nobody wrote in,
        pinned or took out of the archive: only the newest one is kept."""
        with self._state() as state:
            rows = state.sql(
                "SELECT c.id FROM assistant_task_runs r JOIN assistant_conversations c"
                " ON c.id = r.conversation_id WHERE r.task_id = ? AND r.id <> ?"
                " AND r.status = 'quiet' AND c.deleted_at IS NULL AND c.pinned_at IS NULL"
                " AND c.archived_at IS NOT NULL"
                " AND (SELECT COUNT(*) FROM assistant_messages m WHERE m.conversation_id = c.id"
                " AND m.role = 'user') <= 1",
                [run.task_id, run.id],
            )
        return [str(r["id"]) for r in rows]
