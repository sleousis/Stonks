"""The assistant: conversations (their turns, messages and queue go with
them), share links, attachments, skills, preferences, saved memories, tasks, frozen cases,
what the assistant created, research sessions and order drafts. The tool audit and the purge log stay (append only)."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook


class AssistantHook(AccountDataHook):
    area = "assistant"
    personal: ClassVar[tuple[tuple[str, str], ...]] = (
        ("assistant_queue", "owner_id"),
        ("assistant_turns", "owner_id"),
        ("assistant_chat_shares", "owner_id"),
        ("assistant_conversations", "owner_id"),
        ("assistant_task_runs", "owner_id"),
        ("assistant_tasks", "owner_id"),
        ("assistant_task_pauses", "user_id"),
        ("assistant_attachments", "owner_id"),
        ("assistant_skills", "owner_id"),
        ("assistant_prefs", "user_id"),
        ("assistant_memories", "owner_id"),
        ("assistant_freezes", "user_id"),
        ("assistant_cases", "user_id"),
        ("assistant_created_objects", "user_id"),
        ("research_sessions", "owner_id"),
        ("order_drafts", "owner_id"),
    )
    kept: ClassVar[tuple[tuple[str, str], ...]] = (
        ("assistant_tool_audit", "user_id"),
        ("assistant_purges", "owner_id"),
    )
