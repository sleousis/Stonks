"""Options strategies that run each day: a person who leaves has none left
running, on paper or with real money. The runs, their days and the
backtests behind them stay as records, like the orders they led to."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext, ExportContext, Rows

REASON = "stopped: the account was deleted"

_OWN_RUNS = (
    "SELECT id FROM option_strategy_runs"
    " WHERE portfolio_id IN (SELECT id FROM portfolios WHERE owner_id = ?)"
)


class OptionsHook(AccountDataHook):
    area = "options"
    order = 15
    kept: ClassVar[tuple[tuple[str, str], ...]] = (("option_backtests", "owner_id"),)
    handles: ClassVar[tuple[str, ...]] = ("option_strategy_days",)

    def stop(self, ctx: EraseContext) -> None:
        ctx.update(
            "option_strategy_runs",
            "status = 'stopped', stopped_at = ?, stopped_by = ?, stop_reason = ?",
            f"status = 'running' AND id IN ({_OWN_RUNS})",
            [ctx.now, ctx.actor, REASON, ctx.user_id],
        )

    def export(self, ctx: ExportContext) -> dict[str, Rows]:
        # The runs, their orders and the document notes are portfolio rows:
        # the portfolios hook exports them.
        out = super().export(ctx)
        if ctx.has("option_strategy_runs"):
            out["option_strategy_days"] = ctx.rows(
                "option_strategy_days", f"run_id IN ({_OWN_RUNS})", [ctx.user_id]
            )
        return out
