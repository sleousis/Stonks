"""Screener tools (roadmap 20.8): run a screen on price and fundamental
metrics, keep your own saved screens, and store a screen as a universe for
the lab. Storing a universe and deleting a saved screen need
``confirm=true``; without it the tool returns a preview."""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

from stonks.mcp.guards import applied, preview
from stonks.mcp.tools.common import (
    EDIT,
    READ,
    WRITE,
    ChangeReason,
    Confirm,
    IsoDate,
    Limit,
    Offset,
    ToolContext,
    drop_none,
    iso,
    items,
    seg,
)

#: Removes one of your saved screens.
SCREEN_DELETE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)
#: Stores a new universe definition and queues its refresh.
SCREEN_UNIVERSE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)

Spec = Annotated[
    dict[str, Any] | None,
    Field(
        description="the screen: rule filters (asset_classes, security_types such as "
        '["common_stock", "adr"] for stocks without funds and ETFs, sectors, '
        "exclude_sectors, exchanges, min_price, min_adv), universe_id to start from a stored universe, "
        'filters [{"metric": "pe_ratio", "min": 0, "max": 15}], sort_by, descending, '
        "limit and columns. Metric ids come from list_screen_metrics"
    ),
]
ScreenId = Annotated[str | None, Field(max_length=64, description="one of your saved screens")]
ScreenName = Annotated[str, Field(min_length=1, max_length=80, description="the screen's name")]


def register(t: ToolContext) -> None:
    server = t.server

    @server.tool(annotations=READ)
    async def list_screen_metrics() -> dict[str, Any]:
        """Every metric a screen may filter or sort on: id, group (price or
        fundamental), unit and what it measures."""
        return items(await t.get("/api/screener/metrics"))

    @server.tool(annotations=READ)
    async def list_screen_presets() -> dict[str, Any]:
        """Named starting screens (value, momentum, quality, new 52-week
        highs, dividend income): id, name, what each looks for and its spec,
        ready for run_screen or create_screen."""
        return items(await t.get("/api/screener/presets"))

    @server.tool(annotations=READ)
    async def run_screen(
        spec: Spec = None,
        screen_id: ScreenId = None,
        as_of: Annotated[
            IsoDate | None,
            Field(description="YYYY-MM-DD; only data known on this day counts; default today"),
        ] = None,
    ) -> dict[str, Any]:
        """Run a screen (or one of your saved ones) on the lake as it was on
        ``as_of`` (default today): the matching tickers with the value of
        each metric it uses. Only data known on that day counts. A slow
        screen runs as a job instead: the answer then holds ``job``, and
        wait_for_job returns the matches. Research only, not a signal."""
        body = drop_none({"spec": spec, "screen_id": screen_id, "as_of": iso(as_of)})
        return await t.post_or_job("/api/screener/run", body, "/api/screener/jobs")

    @server.tool(annotations=READ)
    async def list_screens(
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Your saved screens, oldest first."""
        return items(
            await t.get("/api/screener/screens", params={"limit": limit, "offset": offset})
        )

    @server.tool(annotations=READ)
    async def get_screen(
        screen_id: Annotated[str, Field(description="a saved screen id from list_screens")],
    ) -> dict[str, Any]:
        """One of your saved screens with its spec."""
        return await t.get(f"/api/screener/screens/{seg(screen_id)}")

    @server.tool(annotations=WRITE)
    async def create_screen(name: ScreenName, spec: Spec = None) -> dict[str, Any]:
        """Save a screen under a name, unique per person. Needs a trading token."""
        return await t.post("/api/screener/screens", {"name": name, "spec": spec or {}})

    @server.tool(annotations=EDIT)
    async def update_screen(
        screen_id: Annotated[str, Field(description="a saved screen id from list_screens")],
        name: Annotated[
            str | None,
            Field(min_length=1, max_length=80, description="the new name; left out: unchanged"),
        ] = None,
        spec: Spec = None,
    ) -> dict[str, Any]:
        """Rename one of your saved screens, replace its spec, or both."""
        body = drop_none({"name": name, "spec": spec})
        return await t.patch(f"/api/screener/screens/{seg(screen_id)}", body)

    @server.tool(annotations=SCREEN_DELETE)
    async def delete_screen(
        screen_id: Annotated[str, Field(description="a saved screen id from list_screens")],
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Delete one of your saved screens. Universes made from it stay.
        Without confirm=true returns a preview."""
        sid = seg(screen_id)
        if not confirm:
            current = await t.get(f"/api/screener/screens/{sid}")
            return preview(
                action="delete_screen",
                target=current,
                warnings=["the saved screen is removed for good"],
            )
        await t.delete(f"/api/screener/screens/{sid}")
        return applied(deleted=screen_id)

    @server.tool(annotations=SCREEN_UNIVERSE)
    async def save_screen_as_universe(
        universe_id: Annotated[str, Field(description="new universe id, e.g. cheap_tech")],
        spec: Spec = None,
        screen_id: ScreenId = None,
        mode: Annotated[
            Literal["rule", "snapshot"],
            Field(
                description="rule reruns the screen at each rebalance (point in time); "
                "snapshot stores today's matches"
            ),
        ] = "rule",
        start: Annotated[
            IsoDate | None, Field(description="YYYY-MM-DD; first day of a rule universe")
        ] = None,
        end: Annotated[
            IsoDate | None,
            Field(description="YYYY-MM-DD; last day of a rule universe; default open"),
        ] = None,
        rebalance: Annotated[
            Literal["weekly", "monthly", "quarterly"],
            Field(description="how often a rule universe picks its members again"),
        ] = "monthly",
        name: Annotated[
            str | None, Field(description="the universe's name; default the screen's")
        ] = None,
        description: Annotated[
            str | None,
            Field(max_length=2000, description="what the universe is for, in your words"),
        ] = None,
        refresh: Annotated[bool, Field(description="fill the members now, in a job")] = True,
        reason: ChangeReason = None,
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Store a screen as a universe for the lab and queue its refresh
        (follow up with wait_for_job). Without confirm=true returns a preview."""
        body = drop_none(
            {
                "universe_id": universe_id,
                "spec": spec,
                "screen_id": screen_id,
                "mode": mode,
                "start": iso(start),
                "end": iso(end),
                "rebalance": rebalance,
                "name": name,
                "description": description,
                "refresh": refresh,
                "reason": reason,
            }
        )
        if not confirm:
            warnings = ["stores a new universe definition and queues a refresh job"]
            if mode == "snapshot":
                warnings.append("a snapshot carries survivorship bias (P14)")
            return preview(action="save_screen_as_universe", target=body, warnings=warnings)
        saved = await t.post("/api/screener/universes", body)
        return applied(**saved)
