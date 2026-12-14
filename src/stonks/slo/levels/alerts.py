"""Alerts reach their channel in time."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from stonks.slo.base import ServiceLevel, SloContext, Tally


def _iso(when: datetime) -> str:
    return when.astimezone(UTC).isoformat(timespec="seconds")


class AlertDelivery(ServiceLevel):
    """Deliveries handed to push, Telegram or email within
    ``[slo] alert_minutes``. Left out: those held by a person's quiet hours
    and those with nowhere to go (``skipped``)."""

    key = "alert_delivery"
    name = "Alerts sent in time"
    unit = "alerts"
    order = 40
    #: A quiet install sends few alerts: one late one is not a spent budget.
    min_budget = 1.0

    def objective(self, ctx: SloContext) -> float:
        return ctx.config.alert_objective

    def promise(self, ctx: SloContext) -> str:
        return f"Alerts go out within {ctx.config.alert_minutes:g} minutes."

    def measure(self, ctx: SloContext, start: datetime, end: datetime) -> Tally:
        limit = timedelta(minutes=ctx.config.alert_minutes)
        row = ctx.state.sql(
            "SELECT COUNT(*) AS total, COALESCE(SUM(status = 'sent' AND"
            " unixepoch(sent_at) - unixepoch(created_at) <= ?), 0) AS good"
            " FROM notification_deliveries WHERE created_at >= ? AND created_at < ?"
            " AND deferred = 0 AND status != 'skipped'"
            # Not judged before it could be late.
            " AND (status = 'sent' OR created_at < ?)",
            [limit.total_seconds(), _iso(start), _iso(end), _iso(ctx.now - limit)],
        )[0]
        return Tally(float(row["good"]), float(row["total"]))
