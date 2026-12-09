"""Lake housekeeping rows kept two years (Owner DATA10,
REQ-DATA-QUAL-16): quarantined bars and finished ingest run rows. Bars
themselves are never pruned."""

from __future__ import annotations

from datetime import timedelta
from typing import ClassVar

from stonks.retention.base import RetentionContext, RetentionRule, register_rule
from stonks.retention.settings import RetentionSettings


class _LakeRows(RetentionRule):
    store = "lake"
    removed_by = "the daily retention job"
    #: The timestamp column the age is read from.
    column: ClassVar[str]
    #: Extra SQL condition (a running ingest row is never pruned).
    extra: ClassVar[str] = ""

    def days(self, settings: RetentionSettings) -> int:
        raise NotImplementedError

    def keep(self, settings: RetentionSettings) -> str:
        return f"{self.days(settings)} days"

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        assert ctx.lake is not None
        table = self.tables[0]
        cutoff = ctx.naive_now() - timedelta(days=self.days(ctx.settings))
        where = f"{self.column} < ?{self.extra}"
        row = ctx.lake.con.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", [cutoff])
        due = int((row.fetchone() or (0,))[0])
        if due and not ctx.dry_run:
            ctx.lake.con.execute(f"DELETE FROM {table} WHERE {where}", [cutoff])
        return {"pruned": due}


@register_rule
class QuarantinedBarsRule(_LakeRows):
    id = "quarantined_bars"
    tables = ("quarantined_bars",)
    order = 30
    column = "quarantined_at"

    def days(self, settings: RetentionSettings) -> int:
        return settings.quarantine_days


@register_rule
class IngestRunsRule(_LakeRows):
    id = "ingest_runs"
    tables = ("ingest_runs",)
    order = 31
    column = "started_at"
    extra = " AND finished_at IS NOT NULL"

    def days(self, settings: RetentionSettings) -> int:
        return settings.ingest_run_days
