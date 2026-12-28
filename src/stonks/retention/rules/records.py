"""Records kept at least ten years and never pruned by Stonks (Owner
ACCT11, OPS10): the audit log, and trade and tax records. The rule checks
they are all still there and reports the oldest one's age in days."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import ClassVar

from stonks.retention.base import RetentionContext, RetentionRule, register_rule
from stonks.retention.settings import RetentionSettings


def _oldest_days(ctx: RetentionContext, table: str, column: str) -> tuple[int, int]:
    """``(rows, age in days of the oldest)`` of ``table``; ``(0, 0)`` when
    the table does not exist."""
    assert ctx.state is not None
    known = ctx.state.sql(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?", [table]
    )
    if not known:
        return 0, 0
    row = ctx.state.sql(f"SELECT COUNT(*) AS n, MIN({column}) AS oldest FROM {table}")[0]
    oldest = row["oldest"]
    if not oldest:
        return int(row["n"]), 0
    stamp = datetime.fromisoformat(str(oldest).replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return int(row["n"]), max(0, (ctx.now - stamp).days)


class _KeptRecords(RetentionRule):
    store = "state"
    personal = True
    removed_by = "nothing: kept for the whole period and never pruned by Stonks"
    #: ``(table, timestamp column)`` per table.
    columns: ClassVar[tuple[tuple[str, str], ...]]

    def keep(self, settings: RetentionSettings) -> str:
        return f"at least {settings.records_years} years"

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        rows = oldest = 0
        for table, column in self.columns:
            n, days = _oldest_days(ctx, table, column)
            rows += n
            oldest = max(oldest, days)
        return {"rows": rows, "pruned": 0, "oldest_days": oldest}


@register_rule
class AuditLogRule(_KeptRecords):
    """REQ-ACCT-AUD-8, REQ-OPS-OBS-11: the audit log is append-only (a
    trigger refuses deletes), survives an account's erasure under the
    pseudonymous user id, and is in every backup of the state file."""

    id = "audit_log"
    tables = ("audit_log",)
    order = 10
    columns = (("audit_log", "created_at"),)


@register_rule
class TradeRecordsRule(_KeptRecords):
    """Orders, fills, cash flows, tax lot picks and the corporate action
    ledger: what a tax return or a broker dispute needs."""

    id = "trade_and_tax_records"
    tables = (
        "orders",
        "fills",
        "portfolio_cash_flows",
        "tax_lot_picks",
        "corporate_action_ledger",
        "corporate_action_revisions",
        "tax_year_data",
        "tax_files",
    )
    order = 11
    columns = (
        ("orders", "created_at"),
        ("fills", "filled_at"),
        ("portfolio_cash_flows", "created_at"),
        ("tax_lot_picks", "created_at"),
        ("corporate_action_ledger", "applied_at"),
        ("corporate_action_revisions", "replaced_at"),
        ("tax_year_data", "known_at"),
        ("tax_files", "made_at"),
    )
