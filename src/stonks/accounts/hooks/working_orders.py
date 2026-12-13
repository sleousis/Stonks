"""Working orders: deletion cancels the orders Stonks placed on the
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

    def erase(self, ctx: EraseContext) -> None:
        marks = ", ".join("?" for _ in WORKING)
        waiting = ", ".join("?" for _ in WAITING_TICKETS)
        for row in ctx.portfolios():
            pid = row["id"]
            if row["kind"] == "simulated":
                ctx.update(
                    "orders",
                    "status = 'cancelled', status_reason = ?, updated_at = ?",
                    f"portfolio_id = ? AND status IN ({marks})",
                    [REASON, ctx.now, pid, *WORKING],
                )
            ctx.update(
                "order_tickets",
                "status = 'cancelled', status_reason = ?, updated_at = ?",
                f"portfolio_id = ? AND status IN ({waiting})",
                [REASON, ctx.now, pid, *WAITING_TICKETS],
            )

    def export(self, ctx: ExportContext) -> dict[str, Rows]:
        # Orders and tickets are portfolio rows: the portfolios hook
        # exports them.
        return {}
