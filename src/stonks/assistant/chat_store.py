"""The agentic chat's state (migration 073): conversations as message trees,
turns, the queue, cards, the tool audit and full tool results.

Every read that takes an id from a client names the owner, so another
person's chat reads as missing. Each call opens its own state connection.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from stonks.accounts.audit import AuditLog
from stonks.accounts.credential import Credential
from stonks.accounts.models import role_of_row
from stonks.assistant.model import ChatMessage, ToolCall
from stonks.store.state import SqliteState

StateFactory = Callable[[], AbstractContextManager[SqliteState]]

TITLE_MAX = 80
#: The ``audit_log`` action the write rate limit counts (same as the first
#: assistant's, :data:`stonks.assistant.store.WRITE_AUDIT_ACTION`).
WRITE_AUDIT_ACTION = "assistant.write"


#: The suggested-order cards in a message's ``meta``. A card belongs to the
#: chat its draft was made in: only there does its status follow the order.
CARDS_KEY = "suggestedOrders"


class ConversationNotFound(LookupError):
    """No such conversation, or it belongs to someone else."""


class TurnBusy(RuntimeError):
    """The person already has a running turn (one per person)."""


def now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="milliseconds")


def epoch_ms(iso: str | None) -> int | None:
    if not iso:
        return None
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


#: The conversation list's order: pinned first, then most recent. ``id`` follows it.
_LIST_ORDER = "pinned_at IS NULL, pinned_at DESC, updated_at DESC"


def fold_title(text: str) -> str:
    """``text`` without case and accents, so "πτωση" finds "Πτώση"."""
    plain = unicodedata.normalize("NFD", text)
    return "".join(c for c in plain if not unicodedata.combining(c)).casefold()


def _j(value: Any) -> str:
    return json.dumps(value, default=str, separators=(",", ":"))


#: The most created objects of one kind a page is told about: the newest.
CREATED_OBJECTS_LIMIT = 1000


@dataclass(frozen=True)
class CreatedObjectRow:
    """An object a chat tool created and the chat it came from (CHAT-TOOL-10)."""

    kind: str
    object_id: str
    conversation_id: str
    tool_call_id: str
    title: str
    created_at: str


@dataclass(frozen=True)
class ConversationRow:
    id: str
    owner_id: str
    title: str
    title_source: str
    research_only: bool
    tool_categories: tuple[str, ...]
    active_leaf_id: int | None
    skill_id: str | None
    portfolio_id: str | None
    thinking: bool
    ask_before_change: bool
    model: str | None
    pinned_at: str | None
    archived_at: str | None
    deleted_at: str | None
    purge_after: str | None
    last_seq: int
    seen_seq: int
    source_conversation_id: str | None
    source_message_id: int | None
    queue_hold: str | None
    created_at: str
    updated_at: str
    #: The stored chat mode; None for a chat from before modes.
    mode_raw: str | None = None
    #: This chat leaves the person's saved memories out (CHAT-MEM-12).
    memory_off: bool = False
    #: Share of the context the last answer used (CHAT-MEM-5).
    context_pct: float | None = None
    #: A temporary chat (CHAT-PRIV-9): never listed, searched or exported,
    #: erased once idle past the reattach window.
    temporary: bool = False

    @property
    def mode(self) -> str:
        """What the assistant may do here: 'ask', 'auto' or 'research'. A
        chat from before modes reads its Ask before changes switch."""
        if self.mode_raw in ("ask", "auto", "research"):
            return self.mode_raw
        return "ask" if self.ask_before_change else "auto"


@dataclass(frozen=True)
class MemoryRow:
    """A note the person asked the assistant to keep (CHAT-MEM-12)."""

    id: str
    text: str
    source_conversation_id: str | None
    created_at: str
    updated_at: str


def _memory(r: Any) -> MemoryRow:
    return MemoryRow(
        id=r["id"],
        text=r["text"],
        source_conversation_id=r["source_conversation_id"],
        created_at=r["created_at"],
        updated_at=r["updated_at"],
    )


@dataclass(frozen=True)
class MessageRow:
    id: int
    conversation_id: str
    parent_id: int | None
    role: str
    content: str
    tool_calls: tuple[ToolCall, ...]
    tool_call_id: str | None
    tool_name: str | None
    turn_id: str | None
    client_message_id: str | None
    status: str
    reasoning: str | None
    reasoning_ms: int | None
    attachments: list[str]
    context_refs: list[dict[str, Any]]
    meta: dict[str, Any]
    feedback: str | None
    feedback_note: str | None
    created_at: str

    def chat(self) -> ChatMessage:
        role = "user" if self.role == "system" else self.role
        return ChatMessage(
            role=role,  # type: ignore[arg-type]
            content=self.content,
            tool_calls=self.tool_calls,
            tool_call_id=self.tool_call_id,
            name=self.tool_name,
        )


@dataclass(frozen=True)
class TurnRow:
    id: str
    conversation_id: str
    owner_id: str
    kind: str
    status: str
    outcome: str | None
    user_message_id: int | None
    parent_turn_id: str | None
    model: str
    prompt_version: str
    error_code: str | None
    error_detail: str | None
    thinking: bool
    started_at: str
    finished_at: str | None
    extra: dict[str, Any] = field(default_factory=dict[str, Any])


@dataclass(frozen=True)
class RunningSnapshot:
    """What a reattaching console needs, read in one transaction."""

    turn: TurnRow | None
    last_seq: int
    start_seq: int | None = None
    status: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None


@dataclass(frozen=True)
class QueueRow:
    id: str
    conversation_id: str
    owner_id: str
    client_message_id: str
    text: str
    attachment_ids: list[str]
    context_refs: list[dict[str, Any]]
    parent_id: int | None
    state: str
    drop_reason: str | None
    created_at: str
    editing_until: str | None = None


@dataclass(frozen=True)
class InterruptRow:
    id: str
    turn_id: str
    conversation_id: str
    kind: str
    tool_call_id: str
    payload: dict[str, Any]
    status: str
    answer: dict[str, Any] | None
    expires_at: str
    created_at: str


def _calls(raw: str | None) -> tuple[ToolCall, ...]:
    if not raw:
        return ()
    return tuple(
        ToolCall(c["id"], c["name"], dict(c.get("arguments") or {})) for c in json.loads(raw)
    )


def _calls_json(calls: Sequence[ToolCall]) -> str | None:
    if not calls:
        return None
    return _j([{"id": c.id, "name": c.name, "arguments": c.arguments} for c in calls])


def _conv(r: Any) -> ConversationRow:
    return ConversationRow(
        id=r["id"],
        owner_id=r["owner_id"],
        title=r["title"],
        title_source=r["title_source"],
        research_only=bool(r["research_only"]),
        tool_categories=tuple(json.loads(r["tool_categories_json"] or "[]")),
        active_leaf_id=r["active_leaf_id"],
        skill_id=r["skill_id"],
        portfolio_id=r["portfolio_id"],
        thinking=bool(r["thinking"]),
        ask_before_change=bool(r["ask_before_change"]),
        model=r["model"],
        pinned_at=r["pinned_at"],
        archived_at=r["archived_at"],
        deleted_at=r["deleted_at"],
        purge_after=r["purge_after"],
        last_seq=int(r["last_seq"]),
        seen_seq=int(r["seen_seq"]),
        source_conversation_id=r["source_conversation_id"],
        source_message_id=r["source_message_id"],
        queue_hold=r["queue_hold"],
        created_at=r["created_at"],
        updated_at=r["updated_at"],
        mode_raw=r["mode"] if "mode" in r.keys() else None,  # noqa: SIM118 - a sqlite3.Row
        memory_off=bool(r["memory_off"]) if "memory_off" in r.keys() else False,  # noqa: SIM118
        context_pct=r["context_pct"] if "context_pct" in r.keys() else None,  # noqa: SIM118
        temporary=bool(r["temporary"]) if "temporary" in r.keys() else False,  # noqa: SIM118
    )


def _last_custom(state: Any, conversation_id: str, run_id: str, name: str) -> dict[str, Any] | None:
    """The value of a run's last ``CUSTOM <name>`` event, or None."""
    rows = state.sql(
        "SELECT payload_json FROM assistant_events WHERE conversation_id = ? AND run_id = ?"
        " AND type = 'CUSTOM' AND payload_json LIKE ? ORDER BY seq DESC LIMIT 1",
        [conversation_id, run_id, f'%"name":"{name}"%'],
    )
    if not rows:
        return None
    value = json.loads(rows[0]["payload_json"]).get("value")
    return value if isinstance(value, dict) else None  # pyright: ignore[reportUnknownVariableType]


def _msg(r: Any) -> MessageRow:
    return MessageRow(
        id=int(r["id"]),
        conversation_id=r["conversation_id"],
        parent_id=r["parent_id"],
        role=r["role"],
        content=r["content"],
        tool_calls=_calls(r["tool_calls_json"]),
        tool_call_id=r["tool_call_id"],
        tool_name=r["tool_name"],
        turn_id=r["turn_id"],
        client_message_id=r["client_message_id"],
        status=r["status"],
        reasoning=r["reasoning"],
        reasoning_ms=r["reasoning_ms"],
        attachments=list(json.loads(r["attachments_json"] or "[]")),
        context_refs=list(json.loads(r["context_refs_json"] or "[]")),
        meta=dict(json.loads(r["meta_json"] or "{}")),
        feedback=r["feedback"],
        feedback_note=r["feedback_note"],
        created_at=r["created_at"],
    )


_TURN_COLUMNS = (
    "ttft_ms",
    "load_ms",
    "prompt_tokens",
    "completion_tokens",
    "tokens_per_second",
    "model_calls",
    "tool_ms",
    "unverified_share",
    "claims_flagged",
    "grounding_outcome",
    "model_digest",
    "skill_id",
    "skill_version",
    "prefs_version",
    "catalog_version",
    "deadline_at",
    "steps",
)


def _turn(r: Any) -> TurnRow:
    keys = r.keys()
    extra = {k: r[k] for k in _TURN_COLUMNS if k in keys}
    extra["flags"] = json.loads(r["flags_json"] or "{}") if "flags_json" in keys else {}
    extra["trace"] = json.loads(r["trace_json"] or "[]") if "trace_json" in keys else []
    return TurnRow(
        id=r["id"],
        conversation_id=r["conversation_id"],
        owner_id=r["owner_id"],
        kind=r["kind"],
        status=r["status"],
        outcome=r["outcome"],
        user_message_id=r["user_message_id"],
        parent_turn_id=r["parent_turn_id"],
        model=r["model"],
        prompt_version=r["prompt_version"],
        error_code=r["error_code"],
        error_detail=r["error_detail"],
        thinking=bool(r["thinking"]),
        started_at=r["started_at"],
        finished_at=r["finished_at"],
        extra=extra,
    )


def _queue(r: Any) -> QueueRow:
    return QueueRow(
        id=r["id"],
        conversation_id=r["conversation_id"],
        owner_id=r["owner_id"],
        client_message_id=r["client_message_id"],
        text=r["text"],
        attachment_ids=list(json.loads(r["attachment_ids_json"] or "[]")),
        context_refs=list(json.loads(r["context_refs_json"] or "[]")),
        parent_id=r["parent_id"],
        state=r["state"],
        drop_reason=r["drop_reason"],
        created_at=r["created_at"],
        editing_until=r["editing_until"],
    )


def _interrupt(r: Any) -> InterruptRow:
    return InterruptRow(
        id=r["id"],
        turn_id=r["turn_id"],
        conversation_id=r["conversation_id"],
        kind=r["kind"],
        tool_call_id=r["tool_call_id"],
        payload=json.loads(r["payload_json"]),
        status=r["status"],
        answer=json.loads(r["answer_json"]) if r["answer_json"] else None,
        expires_at=r["expires_at"],
        created_at=r["created_at"],
    )


def path_to(messages: Iterable[MessageRow], leaf_id: int | None) -> list[MessageRow]:
    """Root to ``leaf_id`` among a chat's ``messages``, oldest first."""
    by_id = {m.id: m for m in messages}
    out: list[MessageRow] = []
    current = leaf_id
    seen: set[int] = set()
    while current is not None and current in by_id and current not in seen:
        seen.add(current)
        out.append(by_id[current])
        current = by_id[current].parent_id
    out.reverse()
    return out


class ChatStore:
    def __init__(self, state_factory: StateFactory) -> None:
        self._state = state_factory

    def _open(self) -> AbstractContextManager[SqliteState]:
        return self._state()

    # ---- conversations -------------------------------------------------------------

    def create(
        self,
        owner_id: str,
        title: str = "",
        *,
        research_only: bool = False,
        skill_id: str | None = None,
        portfolio_id: str | None = None,
        thinking: bool = False,
        source: tuple[str, int] | None = None,
        temporary: bool = False,
    ) -> ConversationRow:
        cid = f"cnv_{secrets.token_hex(8)}"
        now = now_iso()
        with self._open() as state:
            state.execute(
                "INSERT INTO assistant_conversations (id, owner_id, title, research_only,"
                " skill_id, portfolio_id, thinking, source_conversation_id, source_message_id,"
                " created_at, updated_at, temporary) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    cid,
                    owner_id,
                    title.strip()[:TITLE_MAX],
                    int(research_only),
                    skill_id,
                    portfolio_id,
                    int(thinking),
                    source[0] if source else None,
                    source[1] if source else None,
                    now,
                    now,
                    int(temporary),
                ],
            )
        return self.get(owner_id, cid)

    def get(
        self, owner_id: str, conversation_id: str, *, include_deleted: bool = True
    ) -> ConversationRow:
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_conversations WHERE id = ? AND owner_id = ?",
                [conversation_id, owner_id],
            )
        if not rows or (not include_deleted and rows[0]["deleted_at"]):
            raise ConversationNotFound(f"no conversation {conversation_id!r}")
        return _conv(rows[0])

    def conversation(self, conversation_id: str) -> ConversationRow | None:
        """Any owner's conversation (server-side use only)."""
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_conversations WHERE id = ?", [conversation_id]
            )
        return _conv(rows[0]) if rows else None

    def pinned_to_skill(self, owner_id: str, skill_id: str) -> list[ConversationRow]:
        """The owner's live conversations that pin this skill (CHAT-SKILL-12)."""
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_conversations WHERE owner_id = ? AND skill_id = ?"
                " AND deleted_at IS NULL",
                [owner_id, skill_id],
            )
        return [_conv(r) for r in rows]

    def list(
        self,
        owner_id: str,
        *,
        q: str | None = None,
        archived: bool = False,
        deleted: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ConversationRow], int]:
        # a temporary chat is never listed (CHAT-PRIV-9)
        where = ["owner_id = ?", "temporary = 0"]
        args: list[Any] = [owner_id]
        where.append("deleted_at IS NOT NULL" if deleted else "deleted_at IS NULL")
        if not deleted:
            where.append("archived_at IS NOT NULL" if archived else "archived_at IS NULL")
        clause = " AND ".join(where)
        if needle := fold_title(q or "").strip():
            # SQLite's LIKE folds the case of ASCII alone, so a Greek title
            # is matched here, as the console's own filter does.
            with self._open() as state:
                rows = state.sql(
                    f"SELECT * FROM assistant_conversations WHERE {clause}"
                    f" ORDER BY {_LIST_ORDER}, id DESC",
                    args,
                )
            found = [r for r in rows if needle in fold_title(r["title"])]
            return [_conv(r) for r in found[offset : offset + limit]], len(found)
        with self._open() as state:
            total = int(
                state.sql(f"SELECT COUNT(*) FROM assistant_conversations WHERE {clause}", args)[0][
                    0
                ]
            )
            rows = state.sql(
                f"SELECT * FROM assistant_conversations WHERE {clause}"
                f" ORDER BY {_LIST_ORDER}, id DESC LIMIT ? OFFSET ?",
                [*args, limit, offset],
            )
        return [_conv(r) for r in rows], total

    def update(self, conversation_id: str, **values: Any) -> None:
        if not values:
            return
        cols = ", ".join(f"{k} = ?" for k in values)
        with self._open() as state:
            state.execute(
                f"UPDATE assistant_conversations SET {cols} WHERE id = ?",
                [*values.values(), conversation_id],
            )

    def touch(self, conversation_id: str) -> None:
        self.update(conversation_id, updated_at=now_iso())

    def set_hold(self, conversation_id: str, reason: str | None) -> None:
        self.update(conversation_id, queue_hold=reason)

    def owner_of(self, conversation_id: str) -> str | None:
        row = self.conversation(conversation_id)
        return row.owner_id if row else None

    # ---- messages ------------------------------------------------------------------

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str = "",
        *,
        parent_id: int | None,
        turn_id: str | None = None,
        client_message_id: str | None = None,
        status: str = "complete",
        tool_calls: Sequence[ToolCall] = (),
        tool_call_id: str | None = None,
        tool_name: str | None = None,
        attachments: Sequence[str] = (),
        context_refs: Sequence[dict[str, Any]] = (),
        meta: dict[str, Any] | None = None,
        set_leaf: bool = True,
    ) -> int:
        now = now_iso()
        with self._open() as state, state.transaction():
            cur = state.execute(
                "INSERT INTO assistant_messages (conversation_id, parent_id, role, content,"
                " tool_calls_json, tool_call_id, tool_name, turn_id, client_message_id, status,"
                " attachments_json, context_refs_json, meta_json, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    conversation_id,
                    parent_id,
                    role,
                    content,
                    _calls_json(tool_calls),
                    tool_call_id,
                    tool_name,
                    turn_id,
                    client_message_id,
                    status,
                    _j(list(attachments)),
                    _j(list(context_refs)),
                    _j(meta or {}),
                    now,
                ],
            )
            assert cur.lastrowid is not None
            mid = int(cur.lastrowid)
            if set_leaf:
                state.execute(
                    "UPDATE assistant_conversations SET active_leaf_id = ?, updated_at = ?"
                    " WHERE id = ?",
                    [mid, now, conversation_id],
                )
        return mid

    def update_message(
        self,
        message_id: int,
        *,
        content: str | None = None,
        status: str | None = None,
        reasoning: str | None = None,
        reasoning_ms: int | None = None,
        tool_calls: Sequence[ToolCall] | None = None,
        meta: dict[str, Any] | None = None,
        feedback: tuple[str | None, str | None] | None = None,
    ) -> None:
        sets: list[str] = []
        args: list[Any] = []
        if content is not None:
            sets.append("content = ?")
            args.append(content)
        if status is not None:
            sets.append("status = ?")
            args.append(status)
        if reasoning is not None:
            sets.append("reasoning = ?")
            args.append(reasoning)
        if reasoning_ms is not None:
            sets.append("reasoning_ms = ?")
            args.append(reasoning_ms)
        if tool_calls is not None:
            sets.append("tool_calls_json = ?")
            args.append(_calls_json(tool_calls))
        if feedback is not None:
            sets.append("feedback = ?, feedback_note = ?")
            args.extend(feedback)
        with self._open() as state, state.transaction():
            if meta:
                row = state.sql(
                    "SELECT meta_json FROM assistant_messages WHERE id = ?", [message_id]
                )
                merged = dict(json.loads(row[0]["meta_json"] or "{}")) if row else {}
                for key, value in meta.items():
                    if isinstance(value, list) and isinstance(merged.get(key), list):
                        merged[key] = [*merged[key], *value]
                    else:
                        merged[key] = value
                sets.append("meta_json = ?")
                args.append(_j(merged))
            if sets:
                state.execute(
                    f"UPDATE assistant_messages SET {', '.join(sets)} WHERE id = ?",
                    [*args, message_id],
                )

    def message(self, message_id: int) -> MessageRow | None:
        with self._open() as state:
            rows = state.sql("SELECT * FROM assistant_messages WHERE id = ?", [message_id])
        return _msg(rows[0]) if rows else None

    def message_by_client(self, conversation_id: str, client_message_id: str) -> MessageRow | None:
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_messages WHERE conversation_id = ?"
                " AND client_message_id = ?",
                [conversation_id, client_message_id],
            )
        return _msg(rows[0]) if rows else None

    def all_messages(self, conversation_id: str) -> list[MessageRow]:
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_messages WHERE conversation_id = ? ORDER BY id",
                [conversation_id],
            )
        return [_msg(r) for r in rows]

    def path(self, conversation_id: str, leaf_id: int | None) -> list[MessageRow]:
        """Root to ``leaf_id``: the messages of one branch, oldest first."""
        return [] if leaf_id is None else path_to(self.all_messages(conversation_id), leaf_id)

    def newest_leaf_under(self, conversation_id: str, message_id: int) -> int:
        """The newest message in the subtree under ``message_id`` (itself if none)."""
        msgs = self.all_messages(conversation_id)
        children: dict[int | None, list[int]] = {}
        for m in msgs:
            children.setdefault(m.parent_id, []).append(m.id)
        leaf = message_id
        while children.get(leaf):
            leaf = max(children[leaf])
        return leaf

    # ---- turns ---------------------------------------------------------------------

    def start_turn(
        self,
        conversation_id: str,
        owner_id: str,
        *,
        kind: str,
        user_message_id: int | None,
        model: str,
        prompt_version: str,
        thinking: bool,
        parent_turn_id: str | None = None,
        skill_id: str | None = None,
        skill_version: int | None = None,
        catalog_version: str | None = None,
        prefs_version: int | None = None,
    ) -> str:
        tid = f"trn_{secrets.token_hex(8)}"
        try:
            with self._open() as state:
                state.execute(
                    "INSERT INTO assistant_turns (id, conversation_id, owner_id, model,"
                    " prompt_version, status, started_at, kind, user_message_id, parent_turn_id,"
                    " thinking, skill_id, skill_version, catalog_version, prefs_version)"
                    " VALUES (?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        tid,
                        conversation_id,
                        owner_id,
                        model,
                        prompt_version,
                        now_iso(),
                        kind,
                        user_message_id,
                        parent_turn_id,
                        int(thinking),
                        skill_id,
                        skill_version,
                        catalog_version,
                        prefs_version,
                    ],
                )
        except sqlite3.IntegrityError as exc:
            raise TurnBusy(owner_id) from exc
        return tid

    def undo_start(self, turn_id: str, leaf_id: int | None) -> None:
        """A turn that could not start: its messages go, the chat is back on
        ``leaf_id`` and the row is closed. The message can be sent again
        under the same client id."""
        with self._open() as state, state.transaction():
            state.execute(
                "UPDATE assistant_conversations SET active_leaf_id = ? WHERE id ="
                " (SELECT conversation_id FROM assistant_turns WHERE id = ?)"
                " AND active_leaf_id IN (SELECT id FROM assistant_messages WHERE turn_id = ?)",
                [leaf_id, turn_id, turn_id],
            )
            state.execute("DELETE FROM assistant_messages WHERE turn_id = ?", [turn_id])
            state.execute(
                "UPDATE assistant_turns SET status = 'failed', outcome = 'refused',"
                " error_code = 'internal', user_message_id = NULL, finished_at = ?"
                " WHERE id = ? AND status = 'running'",
                [now_iso(), turn_id],
            )

    def link_user_message(self, turn_id: str, message_id: int) -> None:
        with self._open() as state:
            state.execute(
                "UPDATE assistant_turns SET user_message_id = ? WHERE id = ?",
                [message_id, turn_id],
            )

    def attachment_hashes(self, attachment_ids: Sequence[str]) -> list[str]:
        """The SHA-256 of each attachment, in order (gone ones left out)."""
        ids = [str(i) for i in attachment_ids]
        if not ids:
            return []
        marks = ", ".join("?" * len(ids))
        with self._open() as state:
            rows = state.sql(
                f"SELECT id, sha256 FROM assistant_attachments WHERE id IN ({marks})", ids
            )
        by_id = {r["id"]: r["sha256"] for r in rows}
        return [by_id[i] for i in ids if by_id.get(i)]

    def queue_depth(self) -> int:
        """Messages waiting in any chat's queue (CHAT-OBS-4)."""
        with self._open() as state:
            rows = state.sql("SELECT COUNT(*) AS n FROM assistant_queue WHERE state = 'queued'")
        return int(rows[0]["n"]) if rows else 0

    def update_turn_model(self, turn_id: str, model: str) -> None:
        """The model that really answered, when a model asked for one turn
        was not installed and the chat's own answered (CHAT-MSG-9)."""
        with self._open() as state:
            state.execute("UPDATE assistant_turns SET model = ? WHERE id = ?", [model, turn_id])

    def finish_turn(
        self,
        turn_id: str,
        *,
        status: str,
        outcome: str | None,
        error_code: str | None = None,
        error_detail: str | None = None,
        trace: list[dict[str, Any]] | None = None,
        draft_ids: Sequence[str] = (),
        steps: int = 0,
        metrics: dict[str, Any] | None = None,
        flags: dict[str, Any] | None = None,
    ) -> None:
        cols: dict[str, Any] = {
            "status": status,
            "outcome": outcome,
            "error_code": error_code,
            "error_detail": error_detail,
            "trace_json": _j(trace or []),
            "draft_ids_json": _j(list(draft_ids)),
            "steps": steps,
            "finished_at": now_iso(),
            "flags_json": _j(flags or {}),
        }
        cols.update({k: v for k, v in (metrics or {}).items() if k in _TURN_COLUMNS})
        sets = ", ".join(f"{k} = ?" for k in cols)
        with self._open() as state:
            state.execute(
                f"UPDATE assistant_turns SET {sets} WHERE id = ?", [*cols.values(), turn_id]
            )

    def turn(self, turn_id: str, owner_id: str | None = None) -> TurnRow | None:
        with self._open() as state:
            rows = state.sql("SELECT * FROM assistant_turns WHERE id = ?", [turn_id])
        if not rows or (owner_id is not None and rows[0]["owner_id"] != owner_id):
            return None
        return _turn(rows[0])

    def running_turn(self, owner_id: str) -> TurnRow | None:
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_turns WHERE owner_id = ? AND status = 'running'",
                [owner_id],
            )
        return _turn(rows[0]) if rows else None

    def running_in(self, conversation_id: str) -> TurnRow | None:
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_turns WHERE conversation_id = ? AND status = 'running'",
                [conversation_id],
            )
        return _turn(rows[0]) if rows else None

    def running_snapshot(self, conversation_id: str) -> RunningSnapshot:
        """The running turn, its start seq, last status and usage, and the
        chat's last seq, read in one snapshot: a turn that ends between
        the reads can never lose its RUN_FINISHED for a reattaching client."""
        with self._open() as state, state.snapshot():
            last = state.sql(
                "SELECT last_seq FROM assistant_conversations WHERE id = ?", [conversation_id]
            )
            rows = state.sql(
                "SELECT * FROM assistant_turns WHERE conversation_id = ? AND status = 'running'",
                [conversation_id],
            )
            turn = _turn(rows[0]) if rows else None
            start_seq: int | None = None
            status: dict[str, Any] | None = None
            usage: dict[str, Any] | None = None
            if turn is not None:
                started = state.sql(
                    "SELECT seq FROM assistant_events WHERE conversation_id = ? AND run_id = ?"
                    " AND type = 'RUN_STARTED' ORDER BY seq LIMIT 1",
                    [conversation_id, turn.id],
                )
                start_seq = int(started[0]["seq"]) if started else None
                status = _last_custom(state, conversation_id, turn.id, "stonks.status")
                usage = _last_custom(state, conversation_id, turn.id, "stonks.usage")
        return RunningSnapshot(
            turn=turn,
            last_seq=int(last[0]["last_seq"]) if last else 0,
            start_seq=start_seq,
            status=status,
            usage=usage,
        )

    def paused_for_update(self, owner_id: str | None = None) -> list[TurnRow]:
        """Turns a restart paused that did not go on yet, oldest first."""
        where, args = ("", []) if owner_id is None else (" AND owner_id = ?", [owner_id])
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_turns WHERE status = 'paused'"
                f" AND outcome = 'paused_update'{where} ORDER BY started_at, rowid",
                args,
            )
        return [_turn(r) for r in rows]

    def settle_paused(self, turn_id: str, *, status: str, outcome: str) -> bool:
        """A paused turn goes on or is dropped, once: False when it was
        settled already. Its empty "Paused for an update" answer goes, and
        its other messages lose the paused ending."""
        with self._open() as state, state.transaction():
            done = state.execute(
                "UPDATE assistant_turns SET status = ?, outcome = ? WHERE id = ?"
                " AND status = 'paused' AND outcome = 'paused_update'",
                [status, outcome, turn_id],
            ).rowcount
            if not done:
                return False
            rows = state.sql(
                "SELECT id, conversation_id, parent_id, content, tool_calls_json, meta_json"
                " FROM assistant_messages WHERE turn_id = ? AND role = 'assistant'",
                [turn_id],
            )
            for r in rows:
                meta = json.loads(r["meta_json"] or "{}")
                if meta.pop("placeholder", False) and not r["content"]:
                    state.execute(
                        "UPDATE assistant_conversations SET active_leaf_id = ?"
                        " WHERE id = ? AND active_leaf_id = ?",
                        [r["parent_id"], r["conversation_id"], r["id"]],
                    )
                    state.execute(
                        "UPDATE assistant_messages SET parent_id = ? WHERE parent_id = ?",
                        [r["parent_id"], r["id"]],
                    )
                    state.execute("DELETE FROM assistant_messages WHERE id = ?", [r["id"]])
                elif meta.get("ending") == "paused_update":
                    meta["ending"] = None if status == "paused" else status
                    state.execute(
                        "UPDATE assistant_messages SET meta_json = ? WHERE id = ?",
                        [_j(meta), r["id"]],
                    )
        return True

    def pause_again(self, turn_id: str) -> None:
        """A settled turn could not start its second half: it stays paused."""
        with self._open() as state:
            state.execute(
                "UPDATE assistant_turns SET outcome = 'paused_update' WHERE id = ?"
                " AND status = 'paused' AND outcome = 'continued'",
                [turn_id],
            )

    def turns_of(self, conversation_id: str) -> list[TurnRow]:
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_turns WHERE conversation_id = ? ORDER BY started_at, id",
                [conversation_id],
            )
        return [_turn(r) for r in rows]

    def running_turns(self) -> list[TurnRow]:
        with self._open() as state:
            rows = state.sql("SELECT * FROM assistant_turns WHERE status = 'running'")
        return [_turn(r) for r in rows]

    # ---- queue ---------------------------------------------------------------------

    def enqueue(
        self,
        conversation_id: str,
        owner_id: str,
        client_message_id: str,
        text: str,
        attachment_ids: Sequence[str],
        context_refs: Sequence[dict[str, Any]],
        parent_id: int | None,
    ) -> QueueRow:
        qid = f"aq_{secrets.token_hex(8)}"
        with self._open() as state:
            state.execute(
                "INSERT INTO assistant_queue (id, conversation_id, owner_id, client_message_id,"
                " text, attachment_ids_json, context_refs_json, parent_id, state, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?)",
                [
                    qid,
                    conversation_id,
                    owner_id,
                    client_message_id,
                    text,
                    _j(list(attachment_ids)),
                    _j(list(context_refs)),
                    parent_id,
                    now_iso(),
                ],
            )
        item = self.queue_item(qid)
        assert item is not None
        return item

    def queue_item(self, item_id: str) -> QueueRow | None:
        with self._open() as state:
            rows = state.sql("SELECT * FROM assistant_queue WHERE id = ?", [item_id])
        return _queue(rows[0]) if rows else None

    def queue_item_by_client(self, owner_id: str, client_message_id: str) -> QueueRow | None:
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_queue WHERE owner_id = ? AND client_message_id = ?",
                [owner_id, client_message_id],
            )
        return _queue(rows[0]) if rows else None

    def queued(self, conversation_id: str) -> list[QueueRow]:
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_queue WHERE conversation_id = ?"
                " AND state IN ('queued', 'starting') ORDER BY created_at, id",
                [conversation_id],
            )
        return [_queue(r) for r in rows]

    def waiting_owners(self) -> list[str]:
        """The people with a queued message and no running turn."""
        with self._open() as state:
            rows = state.sql(
                "SELECT DISTINCT q.owner_id FROM assistant_queue q WHERE q.state = 'queued'"
                " AND NOT EXISTS (SELECT 1 FROM assistant_turns t WHERE t.owner_id = q.owner_id"
                " AND t.status = 'running') ORDER BY q.owner_id"
            )
        return [str(r["owner_id"]) for r in rows]

    def next_queued_for(self, owner_id: str) -> QueueRow | None:
        """The person's oldest queued message in a chat whose queue is not held."""
        with self._open() as state:
            rows = state.sql(
                "SELECT q.* FROM assistant_queue q JOIN assistant_conversations c"
                " ON c.id = q.conversation_id WHERE q.owner_id = ? AND q.state = 'queued'"
                " AND c.queue_hold IS NULL AND c.deleted_at IS NULL"
                " AND NOT EXISTS (SELECT 1 FROM assistant_queue h"
                " WHERE h.conversation_id = q.conversation_id AND h.state = 'queued'"
                " AND h.editing_until IS NOT NULL AND h.editing_until > ?)"
                " ORDER BY q.created_at, q.id LIMIT 1",
                [owner_id, now_iso(datetime.now(UTC))],
            )
        return _queue(rows[0]) if rows else None

    def set_queue_state(
        self,
        item_id: str,
        state_value: str,
        *,
        reason: str | None = None,
        only_from: str | None = None,
    ) -> bool:
        with self._open() as state:
            if only_from is None:
                cur = state.execute(
                    "UPDATE assistant_queue SET state = ?, drop_reason = ? WHERE id = ?",
                    [state_value, reason, item_id],
                )
            else:
                cur = state.execute(
                    "UPDATE assistant_queue SET state = ?, drop_reason = ? WHERE id = ?"
                    " AND state = ?",
                    [state_value, reason, item_id, only_from],
                )
        return cur.rowcount == 1

    def set_queue_edit_hold(self, item_id: str, until: str | None) -> bool:
        """Hold a queued row while it is edited (CHAT-QUEUE-2), or let it go."""
        with self._open() as state:
            cur = state.execute(
                "UPDATE assistant_queue SET editing_until = ? WHERE id = ? AND state = 'queued'",
                [until, item_id],
            )
        return cur.rowcount == 1

    def edit_queue_item(
        self, item_id: str, *, text: str | None, attachment_ids: Sequence[str] | None
    ) -> bool:
        sets, args = [], []
        if text is not None:
            sets.append("text = ?")
            args.append(text)
        if attachment_ids is not None:
            sets.append("attachment_ids_json = ?")
            args.append(_j(list(attachment_ids)))
        if not sets:
            return True
        sets.append("editing_until = NULL")
        with self._open() as state:
            cur = state.execute(
                f"UPDATE assistant_queue SET {', '.join(sets)} WHERE id = ? AND state = 'queued'",
                [*args, item_id],
            )
        return cur.rowcount == 1

    def take_queue(self, conversation_id: str, *, as_state: str = "returned") -> list[QueueRow]:
        """Remove every waiting message of a chat at once, in order:
        ``returned`` to the composer, or ``done`` when they joined a turn."""
        if as_state not in ("returned", "done"):
            raise ValueError(f"cannot take the queue as {as_state!r}")
        with self._open() as state, state.transaction():
            rows = state.sql(
                "SELECT * FROM assistant_queue WHERE conversation_id = ? AND state = 'queued'"
                " ORDER BY created_at, id",
                [conversation_id],
            )
            state.execute(
                "UPDATE assistant_queue SET state = ? WHERE conversation_id = ?"
                " AND state = 'queued'",
                [as_state, conversation_id],
            )
        return [_queue(r) for r in rows]

    def drop_queue_of(self, owner_id: str, reason: str) -> list[str]:
        """Drop every waiting message of a person; the conversations touched."""
        with self._open() as state, state.transaction():
            rows = state.sql(
                "SELECT DISTINCT conversation_id FROM assistant_queue WHERE owner_id = ?"
                " AND state IN ('queued', 'starting')",
                [owner_id],
            )
            state.execute(
                "UPDATE assistant_queue SET state = 'dropped', drop_reason = ? WHERE owner_id = ?"
                " AND state IN ('queued', 'starting')",
                [reason, owner_id],
            )
        return [r[0] for r in rows]

    def reset_starting(self) -> list[str]:
        """Queue rows a crash left starting go back to queued; their chats."""
        with self._open() as state, state.transaction():
            rows = state.sql(
                "SELECT DISTINCT conversation_id FROM assistant_queue WHERE state = 'starting'"
            )
            state.execute("UPDATE assistant_queue SET state = 'queued' WHERE state = 'starting'")
        return [r[0] for r in rows]

    # ---- cards (confirm and questions) ------------------------------------------------

    def add_interrupt(
        self,
        turn_id: str,
        conversation_id: str,
        kind: str,
        tool_call_id: str,
        payload: dict[str, Any],
        *,
        wait_seconds: float,
        action_id: str | None = None,
    ) -> InterruptRow:
        iid = f"int_{secrets.token_hex(8)}"
        now = datetime.now(UTC)
        with self._open() as state:
            state.execute(
                "INSERT INTO assistant_interrupts (id, turn_id, conversation_id, kind,"
                " tool_call_id, action_id, payload_json, status, expires_at, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)",
                [
                    iid,
                    turn_id,
                    conversation_id,
                    kind,
                    tool_call_id,
                    action_id,
                    _j(payload),
                    now_iso(now + timedelta(seconds=wait_seconds)),
                    now_iso(now),
                ],
            )
        row = self.interrupt(iid)
        assert row is not None
        return row

    def interrupt(self, interrupt_id: str) -> InterruptRow | None:
        with self._open() as state:
            rows = state.sql("SELECT * FROM assistant_interrupts WHERE id = ?", [interrupt_id])
        return _interrupt(rows[0]) if rows else None

    def pending_drafts(self, conversation_id: str) -> int:
        """Suggested orders from this chat still waiting in Approvals (CHAT-LIST-8)."""
        with self._open() as state:
            rows = state.sql(
                "SELECT COUNT(*) FROM order_drafts WHERE conversation_id = ?"
                " AND status IN ('pending', 'needs_recheck')",
                [conversation_id],
            )
        return int(rows[0][0]) if rows else 0

    def open_interrupts(self, conversation_id: str) -> list[InterruptRow]:
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_interrupts WHERE conversation_id = ? AND status = 'open'"
                " ORDER BY created_at",
                [conversation_id],
            )
        return [_interrupt(r) for r in rows]

    def answer_interrupt(
        self, interrupt_id: str, status: str, answer: dict[str, Any] | None
    ) -> bool:
        """Claim an open card; False when another device answered first."""
        with self._open() as state:
            cur = state.execute(
                "UPDATE assistant_interrupts SET status = ?, answer_json = ?, answered_at = ?"
                " WHERE id = ? AND status = 'open'",
                [status, _j(answer) if answer is not None else None, now_iso(), interrupt_id],
            )
        return cur.rowcount == 1

    # ---- per-chat tool allows ("Yes, and don't ask again") ----------------------------

    def allow_tool(self, conversation_id: str, tool: str) -> None:
        """Run ``tool`` without a confirm card for the rest of this chat."""
        with self._open() as state:
            state.execute(
                "INSERT OR IGNORE INTO assistant_tool_allows (conversation_id, tool, created_at)"
                " VALUES (?, ?, ?)",
                [conversation_id, tool, now_iso()],
            )

    def allowed_tools(self, conversation_id: str) -> frozenset[str]:
        with self._open() as state:
            rows = state.sql(
                "SELECT tool FROM assistant_tool_allows WHERE conversation_id = ?",
                [conversation_id],
            )
        return frozenset(str(r["tool"]) for r in rows)

    # ---- tool audit and full results --------------------------------------------------

    def reserve_write(
        self,
        user_id: str,
        conversation_id: str,
        tool_call_id: str,
        tool: str,
        check: Callable[[SqliteState], str | None],
        *,
        now: datetime | None = None,
    ) -> str | None:
        """Count one assistant write against the person's write rate, or
        refuse it. ``check`` (:func:`stonks.assistant.guard.write_limiter`)
        and the ``audit_log`` row it counts share one ``BEGIN IMMEDIATE``
        transaction, so two turns at once cannot both pass the limit. The
        audit row outlives the chat: deleting a chat never resets the rate.
        A refusal (and any freeze the check wrote) is committed too."""
        with self._open() as state, state.transaction():
            refusal = check(state)
            if refusal is not None:
                return refusal
            AuditLog(state).record(
                f"user:{user_id}",
                WRITE_AUDIT_ACTION,
                "assistant_tool_call",
                tool_call_id,
                details={"tool": tool, "conversation_id": conversation_id},
                credential=Credential("assistant"),
                at=now,
            )
        return None

    def audit(
        self,
        *,
        user_id: str,
        conversation_id: str | None,
        turn_id: str | None,
        tool_call_id: str | None,
        tool: str,
        arguments_sha256: str,
        status: str,
        duration_ms: int,
        write: bool,
        across_users: bool = False,
        change_summary: str | None = None,
        injection_flag: bool = False,
    ) -> None:
        with self._open() as state:
            state.execute(
                "INSERT INTO assistant_tool_audit (user_id, conversation_id, turn_id,"
                " tool_call_id, tool, arguments_sha256, status, duration_ms, write,"
                " across_users, change_summary, created_at, injection_flag)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    user_id,
                    conversation_id,
                    turn_id,
                    tool_call_id,
                    tool,
                    arguments_sha256,
                    status,
                    duration_ms,
                    int(write),
                    int(across_users),
                    change_summary,
                    now_iso(),
                    int(injection_flag),
                ],
            )

    def record_created(
        self, *, user_id: str, conversation_id: str, tool_call_id: str, kind: str, object_id: str
    ) -> None:
        """Remember that a chat created this object. The first chat keeps it."""
        with self._open() as state:
            state.execute(
                "INSERT OR IGNORE INTO assistant_created_objects (kind, object_id, user_id,"
                " conversation_id, tool_call_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                [kind, object_id, user_id, conversation_id, tool_call_id, now_iso()],
            )

    def created_objects(
        self, user_id: str, kind: str, *, limit: int = CREATED_OBJECTS_LIMIT
    ) -> list[CreatedObjectRow]:
        """The person's newest objects of one kind that a chat created, with
        the chat's title. A chat in Recently deleted, or someone else's, is left out."""
        with self._open() as state:
            rows = state.sql(
                "SELECT o.kind, o.object_id, o.conversation_id, o.tool_call_id,"
                " o.created_at, c.title FROM assistant_created_objects o"
                " JOIN assistant_conversations c ON c.id = o.conversation_id"
                " WHERE o.user_id = ? AND o.kind = ? AND c.owner_id = o.user_id"
                " AND c.deleted_at IS NULL ORDER BY o.created_at DESC, o.object_id LIMIT ?",
                [user_id, kind, limit],
            )
        return [
            CreatedObjectRow(
                kind=r["kind"],
                object_id=r["object_id"],
                conversation_id=r["conversation_id"],
                tool_call_id=r["tool_call_id"],
                title=r["title"] or "",
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def ended_jobs(self, *, limit: int = 50) -> list[CreatedObjectRow]:
        """Jobs a chat started that ended and are not reported in it yet,
        oldest first (CHAT-FAIL-37). A chat with a turn running waits for the
        turn to end, and a chat in Recently deleted waits for a restore."""
        with self._open() as state:
            rows = state.sql(
                "SELECT o.kind, o.object_id, o.conversation_id, o.tool_call_id,"
                " o.created_at, c.title FROM assistant_created_objects o"
                " JOIN jobs j ON j.id = o.object_id"
                " JOIN assistant_conversations c ON c.id = o.conversation_id"
                " WHERE o.kind = 'job' AND o.reported_at IS NULL"
                " AND j.finished_at IS NOT NULL AND j.owner_id = o.user_id"
                " AND c.owner_id = o.user_id AND c.deleted_at IS NULL"
                " AND NOT EXISTS (SELECT 1 FROM assistant_turns t"
                " WHERE t.conversation_id = c.id AND t.status IN ('running', 'paused'))"
                " ORDER BY j.finished_at, o.object_id LIMIT ?",
                [limit],
            )
        return [
            CreatedObjectRow(
                kind=r["kind"],
                object_id=r["object_id"],
                conversation_id=r["conversation_id"],
                tool_call_id=r["tool_call_id"],
                title=r["title"] or "",
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def report_job(self, job_id: str, message_id: int | None, notice: dict[str, Any]) -> bool:
        """Mark the job's end as dealt with and keep ``notice`` on
        ``message_id`` (None: nothing to add), in one step. False when it was
        reported before, so a job never gets two lines."""
        with self._open() as state, state.transaction():
            claimed = state.execute(
                "UPDATE assistant_created_objects SET reported_at = ?"
                " WHERE kind = 'job' AND object_id = ? AND reported_at IS NULL",
                [now_iso(), job_id],
            ).rowcount
            if not claimed:
                return False
            if message_id is None:
                return True
            row = state.sql("SELECT meta_json FROM assistant_messages WHERE id = ?", [message_id])
            if row:
                meta = dict(json.loads(row[0]["meta_json"] or "{}"))
                kept = meta.get("notices")
                meta["notices"] = [*(kept if isinstance(kept, list) else []), notice]
                state.execute(
                    "UPDATE assistant_messages SET meta_json = ? WHERE id = ?",
                    [_j(meta), message_id],
                )
        return True

    def audit_rows(
        self, *, turn_ids: Iterable[str] | None = None, user_id: str | None = None
    ) -> list[dict[str, Any]]:
        where, args = [], []
        if turn_ids is not None:
            ids = list(turn_ids)
            if not ids:
                return []
            where.append(f"turn_id IN ({', '.join('?' * len(ids))})")
            args.extend(ids)
        if user_id is not None:
            where.append("user_id = ?")
            args.append(user_id)
        clause = " AND ".join(where) or "1 = 1"
        with self._open() as state:
            rows = state.sql(f"SELECT * FROM assistant_tool_audit WHERE {clause} ORDER BY id", args)
        return [dict(zip(r.keys(), tuple(r), strict=True)) for r in rows]

    def save_tool_result(
        self, tool_call_id: str, conversation_id: str, full: Any, shown_chars: int
    ) -> None:
        text = _j(full)
        with self._open() as state:
            state.execute(
                "INSERT OR REPLACE INTO assistant_tool_results (tool_call_id, conversation_id,"
                " full_json, shown_chars, total_chars, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                [tool_call_id, conversation_id, text, shown_chars, len(text), now_iso()],
            )

    def tool_result(self, tool_call_id: str) -> tuple[str, Any, int, int] | None:
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_tool_results WHERE tool_call_id = ?", [tool_call_id]
            )
        if not rows:
            return None
        r = rows[0]
        return (
            r["conversation_id"],
            json.loads(r["full_json"]),
            int(r["shown_chars"]),
            int(r["total_chars"]),
        )

    def tool_message(self, conversation_id: str, tool_call_id: str) -> MessageRow | None:
        """The tool row that answered ``tool_call_id`` (the newest, should a
        branch have answered it twice) in one conversation."""
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_messages WHERE conversation_id = ? AND role = 'tool'"
                " AND tool_call_id = ? ORDER BY id DESC LIMIT 1",
                [conversation_id, tool_call_id],
            )
        return _msg(rows[0]) if rows else None

    def claim_undo(self, message_id: int) -> bool:
        """Mark a tool row undone, once: False when it already was (CHAT-TOOL-9)."""
        with self._open() as state:
            cur = state.execute(
                "UPDATE assistant_messages SET meta_json ="
                " json_set(COALESCE(meta_json, '{}'), '$.undone', 1)"
                " WHERE id = ? AND json_extract(COALESCE(meta_json, '{}'), '$.undone') IS NULL",
                [message_id],
            )
            return cur.rowcount == 1

    def release_undo(self, message_id: int) -> None:
        """The inverse failed: the row can be undone again."""
        with self._open() as state:
            state.execute(
                "UPDATE assistant_messages SET meta_json = json_remove(meta_json, '$.undone')"
                " WHERE id = ?",
                [message_id],
            )

    # ---- feedback, seen, search ----------------------------------------------------------

    def set_feedback(self, message_id: int, rating: str | None, note: str | None) -> None:
        with self._open() as state:
            state.execute(
                "UPDATE assistant_messages SET feedback = ?, feedback_note = ? WHERE id = ?",
                [rating, note, message_id],
            )

    def mark_seen(self, conversation_id: str, seq: int) -> None:
        """The person saw the chat up to ``seq``, now (CHAT-FAIL-25)."""
        with self._open() as state:
            state.execute(
                "UPDATE assistant_conversations SET seen_seq = MAX(seen_seq, MIN(?, last_seq)),"
                " seen_at = ? WHERE id = ?",
                [seq, now_iso(), conversation_id],
            )

    def seen_at(self, conversation_id: str) -> str | None:
        """When the person last saw the chat, None when never (CHAT-FAIL-25)."""
        with self._open() as state:
            rows = state.sql(
                "SELECT seen_at FROM assistant_conversations WHERE id = ?", [conversation_id]
            )
        return str(rows[0]["seen_at"]) if rows and rows[0]["seen_at"] else None

    def search(
        self, owner_id: str, query: str, *, before_id: int | None, limit: int
    ) -> list[dict[str, Any]]:
        """Full-text hits in the person's live chats, newest first. Each word
        is matched as a quoted prefix, so search text never reads as FTS syntax."""
        words = [w.replace('"', '""') for w in query.split() if w.strip()][:8]
        if not words:
            return []
        match = " ".join(f'"{w}"*' for w in words)
        args: list[Any] = [match, owner_id]
        extra = ""
        if before_id is not None:
            extra = " AND m.id < ?"
            args.append(before_id)
        with self._open() as state:
            rows = state.sql(
                "SELECT m.id, m.conversation_id, c.title,"
                " snippet(assistant_messages_fts, 0, char(2), char(3), '...', 12) AS snip"
                " FROM assistant_messages_fts f JOIN assistant_messages m ON m.id = f.rowid"
                " JOIN assistant_conversations c ON c.id = m.conversation_id"
                " WHERE assistant_messages_fts MATCH ? AND c.owner_id = ?"
                " AND c.deleted_at IS NULL AND c.temporary = 0 AND m.role IN ('user', 'assistant')"
                f"{extra} ORDER BY m.id DESC LIMIT ?",
                [*args, limit],
            )
        return [dict(zip(r.keys(), tuple(r), strict=True)) for r in rows]

    def prompt_history(
        self,
        owner_id: str,
        *,
        query: str = "",
        conversation_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """The person's own sent prompts, newest first, with a repeat of the
        one just before merged (Up in the composer, the history search)."""
        args: list[Any] = [owner_id]
        extra = ""
        if conversation_id is not None:
            extra += " AND m.conversation_id = ?"
            args.append(conversation_id)
        if query.strip():
            needle = query.strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
            extra += " AND m.content LIKE ? ESCAPE '!'"
            args.append(f"%{needle}%")
        with self._open() as state:
            rows = state.sql(
                "SELECT m.content, m.conversation_id, c.title, m.created_at"
                " FROM assistant_messages m JOIN assistant_conversations c"
                " ON c.id = m.conversation_id WHERE c.owner_id = ? AND c.deleted_at IS NULL"
                " AND c.temporary = 0 AND m.role = 'user' AND TRIM(m.content) != ''"
                f"{extra} ORDER BY m.created_at DESC, m.id DESC LIMIT ?",
                [*args, limit * 2],
            )
        out: list[dict[str, Any]] = []
        for r in rows:
            text = str(r["content"])
            if out and out[-1]["text"] == text:
                continue
            out.append(
                {
                    "text": text,
                    "conversation_id": str(r["conversation_id"]),
                    "title": str(r["title"] or ""),
                    "sent_at": str(r["created_at"]),
                }
            )
            if len(out) == limit:
                break
        return out

    def drafts_of_turns(self, turn_ids: Sequence[str]) -> list[dict[str, Any]]:
        if not turn_ids:
            return []
        marks = ", ".join("?" * len(turn_ids))
        with self._open() as state:
            rows = state.sql(
                f"SELECT id, ticker, side, status, turn_id FROM order_drafts WHERE turn_id IN ({marks})",
                list(turn_ids),
            )
        return [dict(zip(r.keys(), tuple(r), strict=True)) for r in rows]

    def user_active(self, user_id: str) -> bool:
        with self._open() as state:
            rows = state.sql("SELECT status FROM users WHERE id = ?", [user_id])
        return bool(rows) and rows[0]["status"] == "active"

    def credential_active(self, credential_id: str | None) -> bool:
        """Whether the session or API token a turn came in on is still valid
        (CHAT-SAFE-24). Only a stored revocation counts: a principal with no
        credential (the shell, a test) or one not stored here stays valid."""
        if not credential_id:
            return True
        with self._open() as state:
            for table, key in (("sessions", "id_hash"), ("api_tokens", "id")):
                exists = state.sql(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [table]
                )
                if not exists:
                    continue
                rows = state.sql(
                    f"SELECT revoked_at FROM {table} WHERE {key} = ?",
                    [credential_id],
                )
                if rows and rows[0]["revoked_at"] is not None:
                    return False
        return True

    def user_role(self, user_id: str) -> str | None:
        """The person's role as stored now (None: no such user)."""
        with self._open() as state:
            rows = state.sql("SELECT role, is_deputy FROM users WHERE id = ?", [user_id])
        return role_of_row(rows[0]).value if rows else None

    # ---- summaries -----------------------------------------------------------------------

    def save_summary(
        self,
        conversation_id: str,
        leaf_id: int,
        last_message_id: int,
        text: str,
        *,
        first_message_id: int | None = None,
    ) -> None:
        """Keep a summary of a branch: its start up to ``last_message_id``,
        or with ``first_message_id`` the stretch from there to the last."""
        with self._open() as state:
            state.execute(
                "INSERT OR REPLACE INTO assistant_summaries (conversation_id, leaf_id,"
                " last_message_id, text, created_at, first_message_id)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                [conversation_id, leaf_id, last_message_id, text, now_iso(), first_message_id],
            )

    def summary_range_for(
        self, conversation_id: str, path_ids: Sequence[int]
    ) -> tuple[int | None, int, str] | None:
        """The newest summary that fits this path: ``(first, last, text)``.
        ``first`` is None for a summary of the path's start; else both ends
        must be on the path."""
        if not path_ids:
            return None
        on_path = set(path_ids)
        with self._open() as state:
            rows = state.sql(
                "SELECT first_message_id, last_message_id, text FROM assistant_summaries"
                " WHERE conversation_id = ? ORDER BY created_at DESC, last_message_id DESC",
                [conversation_id],
            )
        for r in rows:
            first = r["first_message_id"]
            last = int(r["last_message_id"])
            if last in on_path and (first is None or int(first) in on_path):
                return (int(first) if first is not None else None), last, str(r["text"])
        return None

    def summary_for(self, conversation_id: str, path_ids: Sequence[int]) -> tuple[int, str] | None:
        """The newest summary whose last message is on this path:
        ``(last_message_id, text)``."""
        if not path_ids:
            return None
        on_path = set(path_ids)
        with self._open() as state:
            rows = state.sql(
                "SELECT last_message_id, text FROM assistant_summaries WHERE conversation_id = ?"
                " ORDER BY last_message_id DESC",
                [conversation_id],
            )
        for r in rows:
            if int(r["last_message_id"]) in on_path:
                return int(r["last_message_id"]), str(r["text"])
        return None

    # ---- prefs ---------------------------------------------------------------------------

    def prefs(self, user_id: str) -> dict[str, Any]:
        with self._open() as state:
            rows = state.sql("SELECT * FROM assistant_prefs WHERE user_id = ?", [user_id])
        if not rows:
            return {
                "instructions": "",
                "instructions_version": 0,
                "first_visit_done": False,
                "single_key_shortcuts": True,
                "notify_on_ready": False,
                "retention_days": None,
                "time_zone": None,
            }
        r = rows[0]
        return {
            "instructions": r["instructions"],
            "instructions_version": int(r["instructions_version"]),
            "first_visit_done": bool(r["first_visit_done"]),
            "single_key_shortcuts": bool(r["single_key_shortcuts"]),
            "notify_on_ready": bool(r["notify_on_ready"]),
            "retention_days": r["retention_days"],
            "time_zone": r["time_zone"],
        }

    def save_prefs(self, user_id: str, values: dict[str, Any]) -> None:
        current = {**self.prefs(user_id), **values}
        with self._open() as state:
            state.execute(
                "INSERT OR REPLACE INTO assistant_prefs (user_id, instructions,"
                " instructions_version, first_visit_done, single_key_shortcuts, notify_on_ready,"
                " retention_days, time_zone, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    user_id,
                    current["instructions"],
                    current["instructions_version"],
                    int(current["first_visit_done"]),
                    int(current["single_key_shortcuts"]),
                    int(current["notify_on_ready"]),
                    current["retention_days"],
                    current["time_zone"],
                    now_iso(),
                ],
            )

    def cards(self, message_id: int) -> list[dict[str, Any]]:
        """The suggested-order cards kept on a message."""
        with self._open() as state:
            row = state.sql("SELECT meta_json FROM assistant_messages WHERE id = ?", [message_id])
        if not row:
            return []
        cards = json.loads(row[0]["meta_json"] or "{}").get(CARDS_KEY)
        return [c for c in cards if isinstance(c, dict)] if isinstance(cards, list) else []

    def add_card(
        self, message_id: int, card: dict[str, Any], *, replaced: tuple[str, str, str]
    ) -> None:
        """Keep a re-checked draft's new card on the message, after the old
        one, which keeps its status and names its replacement (CHAT-GENUI-10)."""
        old_id, old_status, new_id = replaced
        with self._open() as state, state.transaction():
            row = state.sql("SELECT meta_json FROM assistant_messages WHERE id = ?", [message_id])
            if not row:
                return
            meta = dict(json.loads(row[0]["meta_json"] or "{}"))
            cards = meta.get(CARDS_KEY)
            kept = [c for c in cards if isinstance(c, dict)] if isinstance(cards, list) else []
            kept = [
                {**c, "status": old_status, "replacedBy": new_id}
                if c.get("draftId") == old_id
                else c
                for c in kept
                if c.get("draftId") != card.get("draftId")
            ]
            meta[CARDS_KEY] = [*kept, card]
            state.execute(
                "UPDATE assistant_messages SET meta_json = ? WHERE id = ?", [_j(meta), message_id]
            )

    # ---- memories (CHAT-MEM-12) ----------------------------------------------------------

    def memories(self, owner_id: str) -> list[MemoryRow]:
        """The person's saved memories, oldest first."""
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_memories WHERE owner_id = ? ORDER BY created_at, id",
                [owner_id],
            )
        return [_memory(r) for r in rows]

    def add_memory(
        self, owner_id: str, text: str, *, conversation_id: str | None = None
    ) -> MemoryRow:
        mid = f"mem_{secrets.token_hex(8)}"
        now = now_iso()
        with self._open() as state:
            state.execute(
                "INSERT INTO assistant_memories (id, owner_id, text, source_conversation_id,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                [mid, owner_id, text, conversation_id, now, now],
            )
        return MemoryRow(mid, text, conversation_id, now, now)

    def update_memory(self, owner_id: str, memory_id: str, text: str) -> MemoryRow | None:
        """None when the memory is not this person's."""
        with self._open() as state:
            cur = state.execute(
                "UPDATE assistant_memories SET text = ?, updated_at = ? WHERE id = ? AND owner_id = ?",
                [text, now_iso(), memory_id, owner_id],
            )
            if not cur.rowcount:
                return None
            rows = state.sql("SELECT * FROM assistant_memories WHERE id = ?", [memory_id])
        return _memory(rows[0])

    def delete_memory(self, owner_id: str, memory_id: str) -> bool:
        with self._open() as state:
            cur = state.execute(
                "DELETE FROM assistant_memories WHERE id = ? AND owner_id = ?",
                [memory_id, owner_id],
            )
        return bool(cur.rowcount)

    def set_card_status(
        self,
        message_id: int,
        draft_id: str,
        status: str,
        *,
        replaced_by_version: int | None = None,
    ) -> None:
        """The new status of one suggested-order card kept on a message, and
        the version that replaced it (CHAT-QUEUE-13)."""
        extra: dict[str, Any] = {"status": status}
        if replaced_by_version is not None:
            extra["replacedByVersion"] = replaced_by_version
        with self._open() as state, state.transaction():
            row = state.sql("SELECT meta_json FROM assistant_messages WHERE id = ?", [message_id])
            if not row:
                return
            meta = dict(json.loads(row[0]["meta_json"] or "{}"))
            cards = meta.get(CARDS_KEY)
            if not isinstance(cards, list):
                return
            meta[CARDS_KEY] = [{**c, **extra} if c.get("draftId") == draft_id else c for c in cards]
            state.execute(
                "UPDATE assistant_messages SET meta_json = ? WHERE id = ?", [_j(meta), message_id]
            )
