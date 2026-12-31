"""Deleted items kept for Undo (REQ-UX-SAFE-9): gone once their time is over."""

from __future__ import annotations

from stonks.retention.base import RetentionContext, RetentionRule, register_rule
from stonks.retention.settings import RetentionSettings
from stonks.retention.state_rows import prune_state_rows


@register_rule
class UndoDeletesRule(RetentionRule):
    id = "undo_deletes"
    store = "state"
    tables = ("undo_deletes",)
    personal = True
    removed_by = "the next delete, else the retention job"
    order = 36

    def keep(self, settings: RetentionSettings) -> str:
        return "15 minutes after the delete, so Undo can put the item back"

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        cutoff = ctx.now.isoformat(timespec="seconds")
        return {"pruned": prune_state_rows(ctx, "undo_deletes", "expires_at <= ?", cutoff)}
