"""Assistant chats (REQ-QUAL-PRIV-10). The server's daily
``assistant_purge`` job deletes them, because only the server knows whether
an answer is being written right now. This rule puts them in the retention
table and reports what that job has left to do."""

from __future__ import annotations

from typing import Any

from stonks.retention.base import RetentionContext, RetentionRule, register_rule
from stonks.retention.settings import RetentionSettings


def _words(days: int, after: str) -> str:
    return f"{days} days after {after}" if days else f"no limit after {after}"


@register_rule
class AssistantChatsRule(RetentionRule):
    id = "assistant_chats"
    store = "state"
    tables = (
        "assistant_conversations",
        "assistant_messages",
        "assistant_attachments",
        "assistant_cases",
    )
    personal = True
    removed_by = "the daily assistant_purge job on the server"
    order = 35

    def keep(self, settings: RetentionSettings) -> str:
        from stonks.assistant.settings import AssistantConfig

        return self._keep(AssistantConfig())

    def keep_in(self, settings: Any) -> str:
        return self._keep(settings.assistant)

    @staticmethod
    def _keep(cfg: Any) -> str:
        return (
            f"{_words(cfg.retention_days, 'the last message')} (a person may choose their own,"
            f" a pinned chat stays), {cfg.deleted_retention_days} days in Recently deleted"
        )

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        from stonks.assistant.chat_retention import due_cases, due_chats, due_files
        from stonks.assistant.settings import AssistantConfig

        assert ctx.state is not None
        cfg = ctx.assistant if ctx.assistant is not None else AssistantConfig()
        due = (
            len(due_chats(ctx.state, cfg, ctx.now))
            + len(due_files(ctx.state, cfg, ctx.now))
            + due_cases(ctx.state, cfg, ctx.now)
        )
        return {"due": due, "pruned": 0}
