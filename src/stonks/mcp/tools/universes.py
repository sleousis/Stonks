"""Universe tools: read stored universes and their point-in-time members,
plus guarded writes (create, refresh, ensure data, index import, delete).
Every write needs ``confirm=true``; without it the tool returns a preview
and sends nothing mutating."""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

from stonks.mcp.guards import applied, preview
from stonks.mcp.tools.common import (
    READ,
    BarInterval,
    ChangeReason,
    Confirm,
    IsoDate,
    Limit,
    Offset,
    ToolContext,
    drop_none,
    iso,
    items,
    page_of_list,
    seg,
)

#: Changes which names a universe holds; repeating the same write converges.
UNIVERSE_WRITE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
)
#: Removes a definition and its membership rows; lab runs and ticks that
#: name it stop resolving.
UNIVERSE_DELETE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)
#: Fetches from a vendor and writes the lake (membership rows or bars).
UNIVERSE_FETCH = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True
)

UniverseId = Annotated[str, Field(description="universe id, e.g. sp500 or us_common")]
Kind = Literal["list", "exchange", "rule", "index"]
Spec = Annotated[
    dict[str, Any] | None,
    Field(
        description="kind settings. list: {tickers, spans}. exchange: {exchange, source, "
        "security_types, include_delisted}. rule: {start, end, rebalance, min_adv, min_price, "
        "asset_classes, security_types, sectors, exclude_sectors, exchanges}. index: "
        "{index_id, source, start_date}"
    ),
]


def register(t: ToolContext) -> None:
    server = t.server

    @server.tool(annotations=READ)
    async def list_universes(
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Stored universes: id, kind, spec, last refresh and member count."""
        return items(await t.get("/api/universes", {"limit": limit, "offset": offset}))

    @server.tool(annotations=READ)
    async def get_universe(universe_id: UniverseId) -> dict[str, Any]:
        """One stored universe definition."""
        return await t.get(f"/api/universes/{seg(universe_id)}")

    @server.tool(annotations=READ)
    async def get_universe_members(
        universe_id: UniverseId,
        as_of: Annotated[
            IsoDate | None,
            Field(description="YYYY-MM-DD; the members on this day; default today (UTC)"),
        ] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Members of a universe on a date (default today's UTC date, and
        ``as_of_default`` is then true), point in time: names that later
        died are members on the days they were listed. `count`
        is all of them: page a long list with limit and offset."""
        answer = await t.get(
            f"/api/universes/{seg(universe_id)}/members", drop_none({"as_of": iso(as_of)})
        )
        return page_of_list(answer, "tickers", limit, offset)

    @server.tool(annotations=UNIVERSE_WRITE)
    async def create_universe(
        universe_id: UniverseId,
        kind: Annotated[
            Kind,
            Field(description="list (typed tickers), exchange, rule (filters over time) or index"),
        ],
        spec: Spec = None,
        name: Annotated[str | None, Field(description="a readable name; default the id")] = None,
        description: Annotated[
            str | None, Field(description="what the universe is for, in your words")
        ] = None,
        csv: Annotated[
            str | None, Field(description="list only: CSV with a ticker column (replaces spec)")
        ] = None,
        reason: ChangeReason = None,
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Store a universe definition. It has no members until refreshed
        (refresh_universe). Without confirm=true returns a preview."""
        body = drop_none(
            {
                "id": universe_id,
                "kind": kind,
                "spec": spec or {},
                "name": name,
                "description": description,
                "csv": csv,
                "reason": reason,
            }
        )
        if not confirm:
            warnings = []
            if kind == "list":
                warnings.append("a plain ticker list carries survivorship bias (P14)")
            return preview(action="create", target=body, warnings=warnings)
        created = await t.post("/api/universes", body)
        return applied(universe=created)

    @server.tool(annotations=READ)
    async def get_universe_history(
        universe_id: UniverseId,
        ticker: Annotated[
            str | None, Field(description="keep tickers containing this, e.g. AAPL")
        ] = None,
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Membership spans of a universe, latest change first: each ticker
        joined on start_date (null: from the start) and left on end_date
        (null: still a member)."""
        return await t.get(
            f"/api/universes/{seg(universe_id)}/history",
            drop_none({"ticker": ticker, "limit": limit, "offset": offset}),
        )

    @server.tool(annotations=READ)
    async def get_universe_coverage(universe_id: UniverseId) -> dict[str, Any]:
        """Members per year (on 30 June, and today) against today's count. ``warning``
        says when the history thins out going back, so backtests over those
        years may favour the names that survived."""
        return await t.get(f"/api/universes/{seg(universe_id)}/coverage")

    @server.tool(annotations=READ)
    async def list_universe_exchanges(
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Exchanges our instruments name, with instrument counts, for an
        exchange universe's spec. The data source may list more."""
        return await t.get("/api/universes/exchanges", {"limit": limit, "offset": offset})

    @server.tool(annotations=UNIVERSE_WRITE)
    async def update_universe(
        universe_id: UniverseId,
        kind: Annotated[
            Kind,
            Field(description="list (typed tickers), exchange, rule (filters over time) or index"),
        ],
        spec: Spec = None,
        name: Annotated[str | None, Field(description="a readable name; default the id")] = None,
        description: Annotated[
            str | None, Field(description="what the universe is for, in your words")
        ] = None,
        csv: Annotated[
            str | None, Field(description="list only: CSV with a ticker column (replaces spec)")
        ] = None,
        reason: ChangeReason = None,
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Replace a universe's definition. The members stay as they are
        until the next refresh (refresh_universe). Without confirm=true
        returns a preview with the current definition."""
        uid = seg(universe_id)
        body = drop_none(
            {
                "kind": kind,
                "spec": spec or {},
                "name": name,
                "description": description,
                "csv": csv,
                "reason": reason,
            }
        )
        if not confirm:
            current = await t.get(f"/api/universes/{uid}")
            return preview(
                action="update",
                target={"current": current, "new": body},
                warnings=["replaces the definition; refresh afterwards to rebuild the members"],
            )
        updated = await t.put(f"/api/universes/{uid}", body)
        return applied(universe=updated)

    @server.tool(annotations=UNIVERSE_FETCH)
    async def refresh_universe(universe_id: UniverseId, confirm: Confirm = False) -> dict[str, Any]:
        """Queue a refresh that rebuilds the universe's membership (an
        exchange universe lists symbols at the data source). Follow up with
        wait_for_job. Without confirm=true returns a preview."""
        uid = seg(universe_id)
        current = await t.get(f"/api/universes/{uid}")
        if not confirm:
            warnings = ["replaces the universe's membership rows"]
            if current.get("kind") == "exchange":
                warnings.append("lists every symbol on the exchange at the data source")
            return preview(action="refresh", target=current, warnings=warnings)
        job = await t.post(f"/api/universes/{uid}/refresh")
        return applied(job=job)

    @server.tool(annotations=UNIVERSE_FETCH)
    async def fetch_index(
        index_id: Annotated[str, Field(description="index id from list_indices, e.g. sp500")],
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Queue the fetch of an index that is not stored yet, then read its
        members with get_index_members. Follow up with wait_for_job. Without
        confirm=true returns a preview."""
        iid = seg(index_id)
        if not confirm:
            return preview(
                action="fetch_index",
                target={"index_id": iid},
                warnings=["uses vendor calls from the one daily budget when it is not stored"],
            )
        return applied(job=await t.post(f"/api/market/indices/{iid}/fetch"))

    @server.tool(annotations=UNIVERSE_FETCH)
    async def ensure_universe_data(
        universe_id: UniverseId,
        start: IsoDate,
        end: IsoDate,
        interval: BarInterval = "1d",
        source: Annotated[
            Literal["eodhd", "yahoo", "defillama"] | None,
            Field(description="the data source to fetch from; default the configured one"),
        ] = None,
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Queue a job that fetches only the missing bars of every member
        over the window (delisted names included) from the data source.
        Follow up with wait_for_job. Without confirm=true returns a preview."""
        uid = seg(universe_id)
        body = drop_none(
            {"start": iso(start), "end": iso(end), "interval": interval, "source": source}
        )
        if not confirm:
            current = await t.get(f"/api/universes/{uid}")
            return preview(
                action="ensure_data",
                target={"universe": current, **body},
                warnings=[
                    "fetches market data from the vendor; the EODHD free tier keeps one year"
                ],
            )
        job = await t.post(f"/api/universes/{uid}/ensure", body)
        return applied(job=job)

    @server.tool(annotations=UNIVERSE_WRITE)
    async def import_index_history(
        index_id: Annotated[str, Field(description="lower_snake_case index code, e.g. sp500")],
        content: Annotated[str, Field(description="the CSV or JSON text")],
        format: Annotated[
            Literal["csv", "json"], Field(description="the format of the text: csv or json")
        ] = "csv",
        reason: ChangeReason = None,
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Import an index's constituents and changes. CSV columns
        date,ticker,action with action add, remove or member. Without
        confirm=true returns a preview."""
        body = drop_none(
            {"index_id": index_id, "format": format, "content": content, "reason": reason}
        )
        if not confirm:
            return preview(
                action="import_index_history",
                target=drop_none(
                    {
                        "index_id": index_id,
                        "format": format,
                        "bytes": len(content),
                        "reason": reason,
                    }
                ),
                warnings=["adds to the stored history of this index"],
            )
        result = await t.post("/api/universes/index-history", body)
        return applied(result=result)

    @server.tool(annotations=UNIVERSE_DELETE)
    async def delete_universe(
        universe_id: UniverseId,
        reason: Annotated[
            str | None, Field(max_length=500, description="why; kept in the audit log")
        ] = None,
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Delete a stored universe and its membership rows (admins only).
        Refused with the list of users while the daily trading run, a
        strategy, a rule universe or a screen alert uses it.
        Without confirm=true returns a preview."""
        uid = seg(universe_id)
        current = await t.get(f"/api/universes/{uid}")
        if not confirm:
            return preview(
                action="delete",
                target=current,
                warnings=[
                    "removes the definition and every membership row",
                    "refused while the trading run, a strategy, a rule universe or a "
                    "screen alert uses it",
                ],
            )
        await t.delete(f"/api/universes/{uid}", {"reason": reason})  # 204, no body
        return applied(universe=current)
