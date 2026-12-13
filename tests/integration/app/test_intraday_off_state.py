"""With streaming, the engine and live options off (the default), every
route and MCP tool of the area answers with a plain "turned off" state and
never an error (REQ-ADV-XC-11)."""

from __future__ import annotations

from functools import partial

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from stonks.accounts.rules import AccountProfile
from stonks.accounts.rules.profiles import set_profile
from stonks.api import create_app
from stonks.engine.settings import EngineSettings
from stonks.mcp.server import build_server
from stonks.store.state import SqliteState
from tests.integration.app.conftest import AUTH
from tests.integration.app.test_mcp_server import BASE, _api, call

PF = "pf_default"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def test_client(settings, seeded, fake_source):
    app = create_app(settings, source_factory=lambda: fake_source, sse_poll_seconds=0.02)
    with TestClient(app, base_url=BASE, client=("127.0.0.1", 50000)) as tc:
        yield tc


@pytest.fixture
async def mcp(test_client):
    async with Client(build_server(_api(test_client), max_wait_seconds=30)) as c:
        yield c


def _check_status(body) -> None:
    assert body["engine_enabled"] is False
    assert body["engine_state"] == "off"
    assert "turned off" in body["engine_note"]
    assert body["streaming_enabled"] is False
    assert "turned off" in body["streaming_note"]
    assert body["engines"] == []


def test_the_routes_say_turned_off(test_client):
    get = partial(test_client.get, headers=AUTH)
    status = get("/api/stream/status")
    assert status.status_code == 200, status.text
    _check_status(status.json())

    books = get("/api/stream/engine-books")
    assert books.status_code == 200, books.text
    assert books.json()["items"] == []
    assert "turned off" in books.json()["note"]

    rows = get("/api/risk/intraday")
    assert rows.status_code == 200, rows.text
    assert rows.json()["items"] == []
    assert "not kept" in rows.json()["note"]

    options = get(f"/api/portfolios/{PF}/live/options")
    assert options.status_code == 200, options.text
    assert options.json()["enabled"] is False
    assert any("turned off" in r for r in options.json()["reasons"])

    assert get("/metrics").status_code == 200


@pytest.mark.anyio
async def test_the_mcp_tools_say_turned_off(mcp):
    _check_status(await call(mcp, "get_stream_status"))
    rows = await call(mcp, "list_intraday_snapshots")
    assert rows["items"] == [] and "not kept" in rows["note"]
    options = await call(mcp, "get_options_live", {"portfolio_id": PF})
    assert options["enabled"] is False
    assert any("turned off" in r for r in options["reasons"])


def _book(settings, cash: float) -> None:
    settings.engine = EngineSettings.model_validate(
        {"books": [{"id": "orb", "portfolio_id": PF, "strategies": ["x"], "initial_cash": cash}]}
    )


def test_turning_the_engine_on_is_refused_for_a_day_trading_margin_book(test_client, settings):
    """REQ-ADV-ENGINE-12: refused when it is configured, not at the open."""
    _book(settings, 10_000.0)
    with SqliteState(settings.state.path) as state:
        set_profile(state, AccountProfile(PF, "us", "margin"), actor="u")
    body = {"value": True, "reason": "try intraday"}
    refused = test_client.put("/api/settings/system/engine.enabled", headers=AUTH, json=body)
    assert refused.status_code == 422, refused.text
    assert "pattern day trader" in refused.json()["detail"]
    assert test_client.get("/api/stream/status", headers=AUTH).json()["engine_state"] == "off"
