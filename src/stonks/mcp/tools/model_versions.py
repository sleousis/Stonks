"""Model versions (roadmap 22.6): reads, the swap check, and the guarded
writes. ``retrain_models``, ``swap_model_version`` and
``reject_model_version`` need ``confirm=true``; without it they return a
preview and send nothing mutating."""

# No ``from __future__ import annotations`` (see common.py).

from datetime import date
from typing import Annotated, Any

from pydantic import Field

from stonks.mcp.guards import applied, preview
from stonks.mcp.tools.common import (
    JOB,
    READ,
    STATUS_CHANGE,
    Confirm,
    Limit,
    Offset,
    Reason,
    StrategyId,
    ToolContext,
    drop_none,
    iso,
    items,
    seg,
    step_up_refusal,
)

Version = Annotated[int, Field(ge=1, description="the model version number")]
SwapOverride = Annotated[
    bool,
    Field(
        description="swap without a passing swap check; needs a reason of at least 20 characters"
    ),
]

#: Explanations for the governed version routes' refusals.
SWAP_HINTS: dict[int, str] = {
    409: "Refused: the version is not a candidate or the check fails",
    422: "The change needs a reason (and an override reason of at least 20 characters)",
}


def register(t: ToolContext) -> None:
    server = t.server

    @server.tool(annotations=READ)
    async def list_model_versions(
        strategy_id: StrategyId, limit: Limit = 100, offset: Offset = 0
    ) -> dict[str, Any]:
        """A strategy's model versions, oldest first: the one in use, candidates
        running as test books beside it, and archived, rejected or failed fits."""
        return await t.get(
            f"/api/strategies/{seg(strategy_id)}/versions", {"limit": limit, "offset": offset}
        )

    @server.tool(annotations=READ)
    async def get_model_version_history(strategy_id: StrategyId) -> dict[str, Any]:
        """A strategy's append-only version log (baseline, candidate, swap,
        reject, supersede, fail), with actor, reason and swap check result."""
        return items(
            await t.get(
                f"/api/strategies/{seg(strategy_id)}/versions/history",
                {"limit": 500},
            )
        )

    @server.tool(annotations=READ)
    async def list_model_candidates(limit: Limit = 100, offset: Offset = 0) -> dict[str, Any]:
        """Every candidate model version running as a test book, across strategies."""
        return await t.get("/api/model-versions/candidates", {"limit": limit, "offset": offset})

    @server.tool(annotations=READ)
    async def check_model_swap(strategy_id: StrategyId, version: Version) -> dict[str, Any]:
        """The swap check of a candidate against the version in use: test
        book days, drawdown and return against the model in use over the same
        days, each with value, limit and pass or fail. Read it before
        swap_model_version: an override skips exactly these checks."""
        return await t.get(f"/api/strategies/{seg(strategy_id)}/versions/{int(version)}/check")

    @server.tool(annotations=READ)
    async def get_model_calibration(strategy_id: StrategyId, version: Version) -> dict[str, Any]:
        """Calibration since the swap of a classifier version's probability forecasts:
        Brier score against the base rate, skill, expected calibration error
        and the reliability table. Empty for a model with no forecasts."""
        return await t.get(
            f"/api/strategies/{seg(strategy_id)}/versions/{int(version)}/calibration"
        )

    @server.tool(annotations=JOB)
    async def retrain_models(
        confirm: Confirm = False,
        strategy_ids: Annotated[
            list[str] | None,
            Field(description="refit only these (default: every strategy that learns from data)"),
        ] = None,
        as_of: Annotated[
            date | None, Field(description="YYYY-MM-DD, last day of the training window")
        ] = None,
        force: Annotated[bool, Field(description="refit even when a recent fit exists")] = False,
        tickers: Annotated[
            list[str] | None,
            Field(description="tickers to fit on when a strategy records no lab universe"),
        ] = None,
    ) -> dict[str, Any]:
        """Queue a retrain. Each fit becomes a candidate version that runs as
        a test book; nothing trades until a swap. When a pending
        job already covers the request, that job is returned. Without
        confirm=true returns a preview and queues nothing."""
        body = drop_none(
            {
                "strategy_ids": strategy_ids,
                "as_of": iso(as_of),
                "force": force or None,
                "tickers": tickers,
            }
        )
        if not confirm:
            return preview(
                request=body,
                effect="adds candidate versions; the models in use keep trading",
            )
        job = await t.post("/api/model-versions/retrain", body)
        return applied(job=job)

    @server.tool(annotations=STATUS_CHANGE)
    async def swap_model_version(
        strategy_id: StrategyId,
        version: Version,
        confirm: Confirm = False,
        reason: Reason = None,
        override: SwapOverride = False,
    ) -> dict[str, Any]:
        """Put a candidate version in use, so the next trading run trades it.
        Needs a passing swap check, or override=true with a reason of at least 20
        characters, and the change is audited. Without confirm=true returns
        the swap check as a preview and changes nothing. The swap itself
        needs a fresh second factor (STRAT3), which an MCP token never has:
        with confirm=true this tool refuses and points at the web app."""
        base = f"/api/strategies/{seg(strategy_id)}/versions/{int(version)}"
        check = await t.get(f"{base}/check")
        if confirm:
            raise step_up_refusal("Swapping in a model version")
        warnings = [] if check.get("passed") or override else ["the swap check fails"]
        return preview(
            swap_check=check,
            reason=reason,
            override=override,
            warnings=warnings,
            next_step="swap in the web app (it needs a fresh second factor)",
        )

    @server.tool(annotations=STATUS_CHANGE)
    async def reject_model_version(
        strategy_id: StrategyId, version: Version, confirm: Confirm = False, reason: Reason = None
    ) -> dict[str, Any]:
        """Drop a candidate version: its test book stops and it can never
        swap in. Needs a reason. Without confirm=true returns a preview and
        changes nothing."""
        base = f"/api/strategies/{seg(strategy_id)}/versions"
        if not confirm:
            versions = await t.get(base, {"limit": 500})
            match = next(
                (v for v in versions.get("items", []) if v.get("version") == int(version)), None
            )
            return preview(version=match, reason=reason)
        rejected = await t.post(
            f"{base}/{int(version)}/reject", drop_none({"reason": reason}), hints=SWAP_HINTS
        )
        return applied(version=rejected)
