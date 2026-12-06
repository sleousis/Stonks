"""Remind owners who have not said what to do with a retired strategy's
positions (REQ-STRAT-XA-2): once, :data:`REMIND_AFTER_DAYS` days after the
question. A ``tick``-stage hook, skipped in a dry run."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from stonks.accounts.retirement import send_reminders
from stonks.production.hooks import PostTickHook, TickHookContext, register_hook


@register_hook
class RetirementRemindersHook(PostTickHook):
    name = "retirement_reminders"
    stage = "tick"
    order = 65

    def run(self, ctx: TickHookContext) -> Mapping[str, Any] | None:
        if ctx.dry_run or not _has_choices(ctx.state):
            return None
        reminded = send_reminders(ctx.state, ctx.as_of)
        return {"retirement_reminders": reminded} if reminded else None


def _has_choices(state: Any) -> bool:
    """A pre-accounts install has no ``retirement_choices`` table yet (the
    golden single-owner run): nothing to remind there."""
    rows = state.sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'retirement_choices'"
    )
    return bool(rows)
