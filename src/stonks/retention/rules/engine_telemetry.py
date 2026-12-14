"""Intraday engine telemetry (REQ-ADV-IMON-11): the five-minute P&L
snapshots and the status rows of engines that no longer run. A status row
also holds that engine's latency samples, so they go with it.

The end-of-day snapshots, the orders and the fills stay: those are the
trade records.
"""

from __future__ import annotations

from datetime import timedelta
from typing import ClassVar

from stonks.retention.base import RetentionContext, RetentionRule, register_rule
from stonks.retention.settings import RetentionSettings
from stonks.retention.state_rows import prune_state_rows


class _EngineRows(RetentionRule):
    store = "state"
    removed_by = "the daily retention job"
    #: The column the age is read from.
    column: ClassVar[str]

    def keep(self, settings: RetentionSettings) -> str:
        return f"{settings.engine_telemetry_days} days"

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        cutoff = ctx.iso_before(timedelta(days=ctx.settings.engine_telemetry_days))
        return {"pruned": prune_state_rows(ctx, self.tables[0], f"{self.column} < ?", cutoff)}


@register_rule
class IntradaySnapshotsRule(_EngineRows):
    id = "intraday_snapshots"
    tables = ("intraday_snapshots",)
    personal = True
    order = 33
    column = "at"


@register_rule
class EngineStatusRule(_EngineRows):
    """A running engine writes its row every few seconds, so only the row
    of an engine that stopped long ago is ever due."""

    id = "engine_status"
    tables = ("engine_status",)
    order = 34
    column = "updated_at"

    def keep(self, settings: RetentionSettings) -> str:
        return f"{settings.engine_telemetry_days} days after the engine's last sign of life"
