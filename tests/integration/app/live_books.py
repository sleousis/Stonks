"""A portfolio at a chosen live stage with one follow, for API and MCP tests."""

from __future__ import annotations

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.store.state import SqliteState


def live_book(
    settings,
    user_id: str,
    *,
    stages: tuple[str, ...],
    mode: str = "auto",
    strategy_id: str = "bah_active",
) -> str:
    from stonks.production.live.stages import change_stage

    with SqliteState(settings.state.path) as state:
        pid = (
            PortfolioRepository(state)
            .create(Scope(user_id=user_id, role=Role.TRADER), name=f"Live {mode}", kind="broker")
            .id
        )
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'x', 'x')",
            [f"sub_{pid}", user_id, strategy_id, pid, mode],
        )
        for stage in ("gateway_readonly", *stages):
            change_stage(state, pid, stage, actor="t", reason="setup",
                         gate_report={"target": stage, "passed": True})  # fmt: skip
    return pid


def live_system_broker(settings) -> None:
    """The system broker is a live IBKR account that serves the default book."""
    from stonks.execution.brokers.ibkr.settings import IbkrGatewayConfig

    settings.brokers.kind = "ibkr"
    settings.brokers.ibkr.allow_live = True
    settings.brokers.ibkr.gateways = {
        "main": IbkrGatewayConfig(host="ib-gateway", port=1, mode="live", portfolios=["pf_default"])
    }
