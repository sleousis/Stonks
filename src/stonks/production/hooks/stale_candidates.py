"""Alert the admins about a model candidate nobody swapped in or rejected
(REQ-STRAT-MODEL-18, ``stonks.lifecycle.stale``). A ``tick``-stage hook,
skipped in a dry run. The age comes from ``[lifecycle]
stale_candidate_days`` through ``TickSettings``; a context without them
uses the default."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from stonks.lifecycle.settings import ModelLifecycleSettings
from stonks.lifecycle.stale import send_stale_candidate_alerts
from stonks.production.hooks import PostTickHook, TickHookContext, register_hook
from stonks.registry.versions import book_id


@register_hook
class StaleCandidatesHook(PostTickHook):
    name = "stale_candidates"
    stage = "tick"
    order = 67

    def run(self, ctx: TickHookContext) -> Mapping[str, Any] | None:
        if ctx.dry_run:
            return None
        days = getattr(ctx.settings, "stale_candidate_days", None)
        if not isinstance(days, int):
            days = ModelLifecycleSettings().stale_candidate_days
        stale = send_stale_candidate_alerts(ctx.state, as_of=ctx.as_of, days=days)
        if not stale:
            return None
        return {"stale_candidates": [book_id(c.strategy_id, c.version) for c in stale]}
