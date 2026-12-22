"""A strategy as blocks over MCP: the same catalogue, check and edits as the
API (REQ-FLOW-API-3, REQ-FLOW-WIRE-1)."""

from __future__ import annotations

import pytest

from tests.integration.app.test_mcp_server import call, call_error
from tests.integration.app.test_mcp_studio import (  # noqa: F401
    _draft,
    anyio_backend,
    mcp,
    test_client,
)
from tests.unit.flow.kit import dip

test_client.__test__ = False  # a fixture, not a test

pytestmark = pytest.mark.anyio


async def test_a_model_finds_a_block_and_edits_a_draft(mcp):  # noqa: F811
    found = await call(mcp, "get_block_catalogue", {"search": "moving average"})
    assert found["blocks"][0]["kind"] == "measure.sma"
    assert "measure.sma" in str(await call(mcp, "get_flow_schema"))

    draft = await _draft(mcp)
    flow = await call(mcp, "get_draft_flow", {"draft_id": draft["id"]})
    edits = [{"op": "set_fields", "id": "fast", "set": {"period": 9}}]
    args = {"draft_id": draft["id"], "revision": flow["revision"], "edits": edits}
    saved = await call(mcp, "edit_draft_flow", args)
    assert saved["check"]["rules"]["indicators"][0]["period"] == 9
    assert saved["undo"][0]["set"] == {"period": 5}

    late = await call_error(mcp, "edit_draft_flow", args)
    assert "changed somewhere else" in late


async def test_a_refused_connection_names_the_block_and_the_edits_that_fix_it(mcp):  # noqa: F811
    draft = await _draft(mcp)
    flow = await call(mcp, "get_draft_flow", {"draft_id": draft["id"]})
    edits = [{"op": "connect", "to": "hold", "input": "buy", "from": "fast"}]
    error = await call_error(
        mcp,
        "edit_draft_flow",
        {"draft_id": draft["id"], "revision": flow["revision"], "edits": edits},
    )
    assert "hold.in.buy: The average price is a number. Buy needs a yes or no." in error
    assert '"op": "add_block"' in error


async def test_check_create_and_read_a_registered_strategy(mcp):  # noqa: F811
    checked = await call(mcp, "check_flow", {"document": dip()})
    assert checked["ready"]
    draft = await call(mcp, "create_draft", {"name": "dip", "flow": dip()})
    assert draft["format"] == "blocks" and draft["spec"] == {**checked["rules"], "name": "dip"}
    done = await call(mcp, "register_draft", {"draft_id": draft["id"], "confirm": True})
    sid = done["draft"]["registered_strategy_id"]
    flow = await call(mcp, "get_strategy_flow", {"strategy_id": sid})
    assert flow["check"]["rules"] == draft["spec"]
