"""Working orders: asking for a deletion cancels the orders Stonks placed on the
person's simulated portfolios and the tickets still waiting, before any
data goes (REQ-ACCT-REG-9, REQ-QUAL-OPEN-15).

A broker portfolio with open orders blocks the deletion instead
(REQ-QUAL-OPEN-16, :meth:`~stonks.accounts.erasure.AccountErasure.blockers`):
cancelling at a broker needs the broker, and the person sees it there.
"""

from __future__ import annotations

from stonks.accounts.hooks.base import AccountDataHook, EraseContext, ExportContext, Rows

#: Order states that still work (``stonks.execution.reconcile``).
WORKING = ("pending", "partially_filled")
#: Ticket states that can still turn into an order.
WAITING_TICKETS = ("awaiting_approval", "approved")
REASON = "cancelled: the account was deleted"


class WorkingOrdersHook(AccountDataHook):
    area = "working_orders"
    order = 20

    def stop(self, ctx: EraseContext) -> None:
        marks = ", ".join("?" for _ in WORKING)
        waiting = ", ".join("?" for _ in WAITING_TICKETS)
        for row in ctx.portfolios():
            pid = row["id"]
            if row["kind"] == "simulated":
                ctx.update(
                    "orders",
                    "status = 'cancelled', state = 'cancelled', status_reason = ?, updated_at = ?",
                    f"portfolio_id = ? AND status IN ({marks})",
                    [REASON, ctx.now, pid, *WORKING],
                )
            self._stop_parents(ctx, pid)
            ctx.update(
                "order_tickets",
                "status = 'cancelled', status_reason = ?, updated_at = ?",
                f"portfolio_id = ? AND status IN ({waiting})",
                [REASON, ctx.now, pid, *WAITING_TICKETS],
            )

    @staticmethod
    def _stop_parents(ctx: EraseContext, portfolio_id: str) -> None:
        """Parent orders Stonks works in slices: the slices still planned
        are never sent."""
        from stonks.core.clock import SYSTEM_CLOCK
        from stonks.production.algo_slices import OPEN_PARENT_STATES, cancel_parent

        marks = ", ".join("?" for _ in OPEN_PARENT_STATES)
        rows = ctx.state.sql(
            f"SELECT client_id FROM algo_parents WHERE portfolio_id = ? AND state IN ({marks})",
            [portfolio_id, *OPEN_PARENT_STATES],
        )
        for row in rows:
            cancel_parent(ctx.state, None, row["client_id"], reason=REASON, clock=SYSTEM_CLOCK)

    def export(self, ctx: ExportContext) -> dict[str, Rows]:
        # Orders and tickets are portfolio rows: the portfolios hook
        # exports them.
        return {}
