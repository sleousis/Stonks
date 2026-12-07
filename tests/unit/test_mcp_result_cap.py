"""MCP tool results are capped at 50 rows or 64 KB (REQ-API-MCP-23)."""

from __future__ import annotations

import json
from typing import Any

import anyio
import pytest
from mcp import Client
from mcp.server import MCPServer

from stonks.mcp.result_cap import MAX_BYTES, MAX_ROWS, cap_result, install_result_cap


def _rows(n: int, width: int = 10) -> list[dict[str, Any]]:
    return [{"id": i, "text": "x" * width} for i in range(n)]


def _size(value: Any) -> int:
    return len(json.dumps(value, default=str).encode())


def test_small_results_pass_unchanged():
    value = {"items": _rows(10), "total": 10}
    assert cap_result(value, offset=None, pages=True) is value
    assert cap_result("ok", offset=None, pages=False) == "ok"
    assert cap_result(None, offset=None, pages=False) is None


def test_more_than_50_rows_are_cut_with_a_note_and_the_next_offset():
    out = cap_result({"items": _rows(120), "total": 120}, offset=0, pages=True)
    assert len(out["items"]) == MAX_ROWS
    note = out["truncated"]
    assert note["returned"] == MAX_ROWS
    assert note["rows"] == 120
    assert note["next_offset"] == MAX_ROWS
    assert "offset=50" in note["note"]
    assert out["total"] == 120


def test_next_offset_adds_to_the_offset_asked_for():
    out = cap_result({"items": _rows(80)}, offset=100, pages=True)
    assert out["truncated"]["next_offset"] == 150


def test_a_tool_without_paging_says_to_narrow_the_request():
    out = cap_result({"rows": _rows(60)}, offset=None, pages=False)
    assert len(out["rows"]) == MAX_ROWS
    assert "next_offset" not in out["truncated"]
    assert "narrow" in out["truncated"]["note"].lower()


def test_a_top_level_list_becomes_items_with_a_note():
    out = cap_result(_rows(70), offset=None, pages=False)
    assert len(out["items"]) == MAX_ROWS
    assert out["truncated"]["rows"] == 70


def test_wide_rows_are_cut_until_the_result_fits_64_kb():
    out = cap_result({"items": _rows(40, width=4000)}, offset=0, pages=True)
    assert _size(out) <= MAX_BYTES
    assert 0 < len(out["items"]) < 40
    assert out["truncated"]["next_offset"] == len(out["items"])


def test_one_huge_value_becomes_a_preview_under_the_cap():
    out = cap_result({"report": "y" * (MAX_BYTES * 2)}, offset=None, pages=False)
    assert _size(out) <= MAX_BYTES
    assert "64 KB" in out["truncated"]["note"]
    huge = cap_result("z" * (MAX_BYTES * 3), offset=None, pages=False)
    assert _size(huge) <= MAX_BYTES


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_installed_cap_wraps_every_tool_of_a_server():
    server = MCPServer("t")

    @server.tool()
    async def list_things(limit: int = 500, offset: int = 0) -> dict[str, Any]:
        """Things."""
        return {"items": _rows(limit)[offset:]}

    @server.tool()
    def sync_report() -> dict[str, Any]:
        """A report."""
        return {"rows": _rows(90)}

    install_result_cap(server)
    async with Client(server) as client:
        res = await client.call_tool("list_things", {"limit": 200, "offset": 20})
        data = res.structured_content
        assert data is not None
        assert len(data["items"]) == MAX_ROWS
        assert data["truncated"]["next_offset"] == 70
        res = await client.call_tool("sync_report", {})
        data = res.structured_content
        assert data is not None
        assert len(data["rows"]) == MAX_ROWS
        assert "next_offset" not in data["truncated"]


def test_install_is_idempotent():
    server = MCPServer("t")

    @server.tool()
    async def one() -> dict[str, Any]:
        """One."""
        return {"items": _rows(60)}

    install_result_cap(server)
    install_result_cap(server)

    async def run() -> Any:
        async with Client(server) as client:
            return (await client.call_tool("one", {})).structured_content

    data = anyio.run(run)
    assert data["truncated"]["rows"] == 60
