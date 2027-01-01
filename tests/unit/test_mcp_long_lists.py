"""A long list can be paged from any tool, and an order carries every field
the person gave."""

from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest
from mcp import Client

from stonks.mcp.client import ApiClient
from stonks.mcp.server import build_server

MEMBERS = [f"T{i:03d}.US" for i in range(503)]


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _server(sent: list[tuple[str, Any]]):
    def answer(request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path.endswith("/members"):
            return httpx2.Response(200, json={"tickers": MEMBERS, "count": len(MEMBERS)})
        sent.append((path, json.loads(request.content) if request.content else None))
        return httpx2.Response(200, json={"large_order": {"notional": 5_000.0}})

    transport = httpx2.MockTransport(answer)
    return build_server(ApiClient("http://127.0.0.1:8000", token="token", transport=transport))


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "who"),
    [("get_universe_members", {"universe_id": "big"}), ("get_index_members", {"index_id": "big"})],
)
@pytest.mark.parametrize("limit", [50, 200])
async def test_every_member_of_a_long_list_can_be_read(tool, who, limit):
    """Also when a page is asked larger than one answer may be."""
    async with Client(_server([])) as client:
        seen: list[str] = []
        offset: int | None = 0
        while offset is not None:
            asked = {**who, "limit": limit, "offset": offset}
            page = (await client.call_tool(tool, asked)).structured_content
            assert page["count"] == len(MEMBERS)
            seen += page["tickers"]
            offset = page.get("next_offset")
    assert seen == MEMBERS


@pytest.mark.anyio
async def test_a_stop_order_with_its_typed_amount_reaches_the_api():
    order = {
        "ticker": "AAPL.US",
        "side": "buy",
        "quantity": 20,
        "reason": "breakout",
        "order_type": "stop_limit",
        "limit_price": 252.0,
        "trigger_price": 250.0,
        "time_in_force": "gtc",
        "stop_price": 230.0,
        "target_price": 300.0,
        "confirm_amount": 5_040.0,
        "override_id": "ovr_1",
    }
    sent: list[tuple[str, Any]] = []
    async with Client(_server(sent)) as client:
        seen = (await client.call_tool("place_order", order)).structured_content
        assert any("confirm_amount" in w for w in seen["warnings"])
        await client.call_tool("place_order", {**order, "confirm": True})
    orders = [(path, body) for path, body in sent if path.startswith("/api/orders/")]
    assert {path for path, _ in orders} == {"/api/orders/manual/preview", "/api/orders/manual"}
    for _, body in orders:
        assert {**body, "allow_reduce": None} == {**order, "allow_reduce": None}
