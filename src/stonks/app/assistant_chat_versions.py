"""What an edit, a regenerate or a branch leaves behind (CHAT-QUEUE-12,
CHAT-QUEUE-13).

A new version of a turn never runs a write from the old one again. The
changes the earlier versions made stay listed there with their real status,
the model is told they still stand, and the new answer says how many. A
suggested order the replaced part drafted is withdrawn only when the person
confirmed it, and its card then reads "Replaced by version N", so one request
never has two pending drafts.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from stonks.assistant import catalog
from stonks.assistant.chat_store import ChatStore, ConversationRow, MessageRow
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.progress import counted

#: Draft statuses a replaced version can still withdraw.
OPEN_DRAFT = ("pending", "needs_recheck")
#: Turn kinds that can make a later version of a message.
VERSION_KINDS = ("message", "edit", "regenerate")


def replaced_path(
    store: ChatStore, conv: ConversationRow, from_message_id: int
) -> list[MessageRow]:
    """The messages from ``from_message_id`` to the end of the shown path (or
    of its newest branch when it is not shown)."""
    path = store.path(conv.id, conv.active_leaf_id)
    ids = [m.id for m in path]
    if from_message_id not in ids:
        path = store.path(conv.id, store.newest_leaf_under(conv.id, from_message_id))
        ids = [m.id for m in path]
    if from_message_id not in ids:
        return []
    return path[ids.index(from_message_id) :]


def open_drafts_after(
    store: ChatStore, conv: ConversationRow, from_message_id: int
) -> list[dict[str, Any]]:
    """Suggested orders still open in the part a new version replaces."""
    after = replaced_path(store, conv, from_message_id)
    turn_ids = sorted({m.turn_id for m in after if m.turn_id})
    return [d for d in store.drafts_of_turns(turn_ids) if d["status"] in OPEN_DRAFT]


def next_version(
    store: ChatStore, conversation_id: str, *, parent_id: int | None, role: str
) -> int:
    """The number the next version under ``parent_id`` gets (1-based)."""
    siblings = [
        m
        for m in store.all_messages(conversation_id)
        if m.parent_id == parent_id and m.role == role
    ]
    return len(siblings) + 1


def _earlier_roots(
    messages: list[MessageRow], me: MessageRow, kind: str, turn_id: str
) -> list[int]:
    if kind == "regenerate":
        return [
            m.id
            for m in messages
            if m.parent_id == me.id and m.role == "assistant" and m.turn_id != turn_id
        ]
    return [
        m.id for m in messages if m.parent_id == me.parent_id and m.role == "user" and m.id < me.id
    ]


def earlier_turns(
    store: ChatStore, conversation_id: str, user_message_id: int | None, kind: str, turn_id: str
) -> list[str]:
    """The turns of every earlier version this turn's version replaces."""
    if user_message_id is None or kind not in VERSION_KINDS:
        return []
    messages = store.all_messages(conversation_id)
    me = next((m for m in messages if m.id == user_message_id), None)
    if me is None:
        return []
    children: dict[int | None, list[MessageRow]] = {}
    for m in messages:
        children.setdefault(m.parent_id, []).append(m)
    by_id = {m.id: m for m in messages}
    todo = _earlier_roots(messages, me, kind, turn_id)
    turns: set[str] = set()
    while todo:
        mid = todo.pop()
        row = by_id[mid]
        if row.turn_id and row.turn_id != turn_id:
            turns.add(row.turn_id)
        todo.extend(c.id for c in children.get(mid, []))
    return sorted(turns)


def standing_changes(store: ChatStore, turn_ids: Iterable[str]) -> list[str]:
    """Changes earlier versions made that still stand: finished writes other
    than drafting, and suggested orders that were approved."""
    ids = list(turn_ids)
    if not ids:
        return []
    out = [
        str(r["change_summary"] or catalog.label(r["tool"]))
        for r in store.audit_rows(turn_ids=ids)
        if r["write"] and r["status"] == "done" and r["tool"] != "draft_order"
    ]
    out.extend(
        f"Approved order: {d['side']} {d['ticker']}"
        for d in store.drafts_of_turns(ids)
        if d["status"] == "placed"
    )
    return out


def standing_note(changes: list[str]) -> str:
    """The system note that keeps the model from doing them again."""
    listed = "; ".join(changes[:20])
    return (
        "An earlier version of this conversation already made"
        f" {counted(len(changes), 'change')}. Every one still stands: {listed}."
        " Do not repeat any of them unless the person asks."
    )


def withdraw_replaced(
    state: Any,
    owner_id: str,
    draft_ids: Iterable[str],
    *,
    actor: str,
    version: int,
    turn_id: str | None,
    now: datetime | None = None,
) -> list[str]:
    """Withdraw the confirmed drafts a new version replaces. A draft that was
    decided meanwhile is left as it is. Returns the ids withdrawn."""
    at = (now or SYSTEM_CLOCK.now()).isoformat()
    done: list[str] = []
    for draft_id in draft_ids:
        cur = state.execute(
            "UPDATE order_drafts SET status = 'withdrawn', decided_at = ?, decided_by = ?,"
            " decision_note = ?, replaced_by_turn_id = ? WHERE id = ? AND owner_id = ?"
            f" AND status IN ({', '.join('?' * len(OPEN_DRAFT))})",
            [at, actor, f"Replaced by version {version}", turn_id, draft_id, owner_id, *OPEN_DRAFT],
        )
        if cur.rowcount:
            done.append(draft_id)
    return done
