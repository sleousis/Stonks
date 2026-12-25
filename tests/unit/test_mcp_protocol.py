"""The MCP protocol revision we offer (REQ-API-MCP-16)."""

from __future__ import annotations

from pathlib import Path

import pytest
from mcp import Client
from mcp.types import LATEST_PROTOCOL_VERSION

from stonks.mcp.client import ApiClient
from stonks.mcp.protocol import PROTOCOL_REVISION
from stonks.mcp.server import build_server
from tools import mcp_revision_check as tool

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_the_sdk_speaks_the_revision_we_name():
    assert PROTOCOL_REVISION == LATEST_PROTOCOL_VERSION


@pytest.mark.anyio
async def test_the_server_offers_it_to_a_client():
    async with Client(build_server(ApiClient("http://127.0.0.1:9"))) as client:
        assert client.protocol_version == PROTOCOL_REVISION


@pytest.mark.anyio
async def test_an_older_client_still_connects():
    server = build_server(ApiClient("http://127.0.0.1:9"))
    async with Client(server, mode="legacy") as client:
        assert client.protocol_version < PROTOCOL_REVISION
        assert (await client.list_tools()).tools


def test_the_current_revision_passes():
    assert tool.supported_revision(REPO) == PROTOCOL_REVISION
    assert tool.check(REPO, lambda: PROTOCOL_REVISION) == []


def test_a_newer_revision_is_named():
    [problem] = tool.check(REPO, lambda: "2099-01-01")
    assert "2099-01-01" in problem and PROTOCOL_REVISION in problem


def test_an_unreachable_specification_is_a_problem_not_a_pass():
    def down() -> str:
        raise OSError("no network")

    [problem] = tool.check(REPO, down)
    assert "could not read" in problem


def test_a_lock_under_the_pin_is_named(tmp_path):
    (tmp_path / "src/stonks/mcp").mkdir(parents=True)
    (tmp_path / "src/stonks/mcp/protocol.py").write_text(
        'PROTOCOL_REVISION = "2026-07-28"\n', encoding="utf-8"
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies = ["mcp>=2.10.0"]\n', encoding="utf-8"
    )
    (tmp_path / "uv.lock").write_text(
        '[[package]]\nname = "mcp"\nversion = "2.9.1"\n', encoding="utf-8"
    )
    [problem] = tool.check(tmp_path, lambda: "2026-07-28")
    assert "2.9.1" in problem and "2.10.0" in problem


def test_the_revision_comes_from_the_dated_address():
    base = "https://modelcontextprotocol.io/specification/"
    assert tool.revision_in(f"{base}2026-07-28") == "2026-07-28"
    assert tool.revision_in(f"{base}2026-07-28/server/tools") == "2026-07-28"
    with pytest.raises(ValueError, match="no dated revision"):
        tool.revision_in(f"{base}draft")
