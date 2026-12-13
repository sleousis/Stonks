"""Which chats, files and reported answers are past their time
(REQ-QUAL-PRIV-10, docs/retention.md).

- A chat in Recently deleted: ``deleted_retention_days`` (7).
- Any other chat: ``retention_days`` (180) after its last message, or the
  days the person chose for themselves. A pinned chat is kept. 0 days means
  keep.
- A file that was uploaded but never sent, or whose chat is gone:
  ``deleted_retention_days``.
- An answer a person reported: ``retention_days``, unless an admin turned
  it into an eval case, which holds no personal data.

The daily ``assistant_purge`` job deletes what these queries name. The
retention table and its check read the same queries, so they never differ.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from stonks.assistant.settings import AssistantConfig


def _cut(now: datetime, days: int) -> str:
    return (now.astimezone(UTC) - timedelta(days=days)).isoformat(timespec="seconds")


def due_chats(state: Any, cfg: AssistantConfig, now: datetime) -> list[tuple[str, str]]:
    """``(chat id, owner id)`` of every chat past its time."""
    due = [
        (str(r["id"]), str(r["owner_id"]))
        for r in state.sql(
            "SELECT id, owner_id FROM assistant_conversations"
            " WHERE deleted_at IS NOT NULL AND deleted_at <= ?",
            [_cut(now, cfg.deleted_retention_days)],
        )
    ]
    for r in state.sql(
        "SELECT c.id, c.owner_id, c.updated_at, p.retention_days FROM"
        " assistant_conversations c LEFT JOIN assistant_prefs p ON p.user_id = c.owner_id"
        " WHERE c.deleted_at IS NULL AND c.pinned_at IS NULL"
    ):
        days = r["retention_days"] if r["retention_days"] is not None else cfg.retention_days
        if days and r["updated_at"] <= _cut(now, days):
            due.append((str(r["id"]), str(r["owner_id"])))
    return due


def chat_files(state: Any, conversation_id: str) -> list[str]:
    """The files that go with a chat: its own, and those its messages carry
    that no other chat's message uses."""
    rows = state.sql(
        "SELECT a.id FROM assistant_attachments a WHERE a.conversation_id = ?"
        " OR (EXISTS (SELECT 1 FROM assistant_messages m, json_each(m.attachments_json) j"
        " WHERE m.conversation_id = ? AND j.value = a.id)"
        " AND NOT EXISTS (SELECT 1 FROM assistant_messages m, json_each(m.attachments_json) j"
        " WHERE m.conversation_id <> ? AND j.value = a.id))",
        [conversation_id, conversation_id, conversation_id],
    )
    return [str(r["id"]) for r in rows]


def due_files(state: Any, cfg: AssistantConfig, now: datetime) -> list[tuple[str, str]]:
    """``(file id, owner id)`` of files no chat, message or queued message uses."""
    rows = state.sql(
        "SELECT a.id, a.owner_id FROM assistant_attachments a WHERE a.created_at <= ?"
        " AND NOT EXISTS (SELECT 1 FROM assistant_conversations c WHERE c.id = a.conversation_id)"
        " AND NOT EXISTS (SELECT 1 FROM assistant_messages m, json_each(m.attachments_json) j"
        " WHERE j.value = a.id)"
        " AND NOT EXISTS (SELECT 1 FROM assistant_queue q, json_each(q.attachment_ids_json) j"
        " WHERE q.state IN ('queued', 'starting') AND j.value = a.id)",
        [_cut(now, cfg.deleted_retention_days)],
    )
    return [(str(r["id"]), str(r["owner_id"])) for r in rows]


_CASES = "FROM assistant_cases WHERE status <> 'promoted' AND created_at <= ?"


def due_cases(state: Any, cfg: AssistantConfig, now: datetime) -> int:
    if not cfg.retention_days:
        return 0
    row = state.sql(f"SELECT COUNT(*) AS n {_CASES}", [_cut(now, cfg.retention_days)])[0]
    return int(row["n"])


def purge_cases(state: Any, cfg: AssistantConfig, now: datetime) -> int:
    if not cfg.retention_days:
        return 0
    return int(state.execute(f"DELETE {_CASES}", [_cut(now, cfg.retention_days)]).rowcount)
