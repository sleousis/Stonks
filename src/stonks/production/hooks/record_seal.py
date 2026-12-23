"""Seal each declared record after the trading run (REQ-LEAD-SEAL-2, -5).

A ``tick``-stage hook, so it runs after the books committed and can never
hold a trade back. Per record it seals every new session up to the run's
day and adds a correction for each sealed session whose ledger changed (a
late fill, a corrected value), then writes each report whose sessions the
record has reached (REQ-LEAD-PROOF-2). A record that fails is logged and the
next one still runs; the next trading run catches up. Skipped in a dry run.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from stonks.logging import get_logger
from stonks.production.hooks import PostTickHook, TickHookContext, register_hook
from stonks.records import list_records, records_enabled, seal_due
from stonks.records.reports import DEFAULT_MIN_SESSIONS, write_due_reports

_log = get_logger("stonks.production.hooks.record_seal")


@register_hook
class RecordSealHook(PostTickHook):
    name = "record_seal"
    stage = "tick"
    order = 80

    def run(self, ctx: TickHookContext) -> Mapping[str, Any] | None:
        if ctx.dry_run or not records_enabled(ctx.state):
            return None
        sealed = corrected = reports = 0
        golive = getattr(ctx.settings, "golive", None)
        min_sessions = getattr(golive, "min_days", DEFAULT_MIN_SESSIONS)
        failed: list[str] = []
        for record in list_records(ctx.state):
            try:
                entries = seal_due(ctx.state, record.id, ctx.as_of)
                reports += len(write_due_reports(ctx.state, record, min_sessions=min_sessions))
            except Exception as exc:  # one record never stops the others
                _log.error("record.seal_failed", record_id=record.id, error=str(exc))
                failed.append(record.id)
                continue
            sealed += sum(1 for e in entries if e.kind == "session")
            corrected += sum(1 for e in entries if e.kind == "correction")
        if not (sealed or corrected or reports or failed):
            return None
        out: dict[str, Any] = {"records_sealed": sealed, "records_corrected": corrected}
        if reports:
            out["record_reports"] = reports
        if failed:
            out["records_failed"] = failed
        return out
