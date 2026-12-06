"""Guarded MCP status tools pass reason / override to the governed API
(W1.6), end to end over the real FastAPI app."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from stonks.api import create_app
from stonks.mcp.server import build_server
from tests.integration.app.test_mcp_server import _api, call, call_error
from tests.integration.app.test_studio import TREND

LONG_REASON = "owner override: incubation cut short, see ticket 42"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def test_client(settings, seeded, fake_source):
    app = create_app(settings, source_factory=lambda: fake_source, sse_poll_seconds=0.02)
    with TestClient(app, client=("127.0.0.1", 50000)) as tc:
        yield tc


@pytest.fixture
async def mcp(test_client):
    async with Client(build_server(_api(test_client), max_wait_seconds=120)) as c:
        yield c


@pytest.mark.anyio
async def test_promote_previews_with_override_and_reason_and_refuses_to_apply(mcp, seeded):
    """STRAT3: promoting needs a fresh second factor, which a token never has,
    so the tool previews here and refuses to apply, pointing at the web app."""
    sid = seeded["shadow_id"]
    preview = await call(
        mcp, "promote_strategy", {"strategy_id": sid, "override": True, "reason": LONG_REASON}
    )
    assert preview["preview"] is True
    assert preview["reason"] == LONG_REASON and preview["override"] is True
    for extra in ({}, {"override": True, "reason": LONG_REASON}):
        err = await call_error(
            mcp, "promote_strategy", {"strategy_id": sid, "confirm": True} | extra
        )
        assert "step_up_required" in err and "web app" in err
    assert (await call(mcp, "get_strategy", {"strategy_id": sid}))["status"] == "shadow"


@pytest.mark.anyio
async def test_promoting_a_missing_strategy_is_not_found_first(mcp):
    err = await call_error(mcp, "promote_strategy", {"strategy_id": "nope", "confirm": True})
    assert "step_up_required" not in err


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "status"), [("retire_strategy", "retired"), ("shadow_strategy", "shadow")]
)
async def test_demotions_with_reason(mcp, seeded, tool, status):
    out = await call(
        mcp, tool, {"strategy_id": seeded["active_id"], "reason": "edge decayed", "confirm": True}
    )
    assert out["strategy"]["status"] == status
    assert out["strategy"]["status_history"][-1]["reason"] == "edge decayed"


@pytest.mark.anyio
async def test_strategy_history_tool(mcp, seeded):
    history = await call(mcp, "get_strategy_history", {"strategy_id": seeded["active_id"]})
    assert [c["to_status"] for c in history["items"]] == ["active"]


@pytest.mark.anyio
async def test_enable_is_refused_and_disable_takes_a_reason(mcp, test_client):
    from tests.integration.app.stepup import allow_step_up

    draft = await call(mcp, "create_draft", {"name": "trend", "spec": TREND})
    await call(mcp, "register_draft", {"draft_id": draft["id"], "confirm": True})
    err = await call_error(
        mcp,
        "enable_draft",
        {"draft_id": draft["id"], "override": True, "reason": LONG_REASON, "confirm": True},
    )
    assert "step_up_required" in err and "web app" in err
    # A person enables it in the web app with a fresh second factor.
    allow_step_up(test_client.app)
    on = await _api(test_client).post(
        f"/api/studio/drafts/{draft['id']}/enable", {"override": True, "reason": LONG_REASON}
    )
    assert on["strategy_status"] == "active", on
    off = await call(
        mcp, "disable_draft", {"draft_id": draft["id"], "reason": "back to paper", "confirm": True}
    )
    assert off["draft"]["strategy_status"] == "shadow"
