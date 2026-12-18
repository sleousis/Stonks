"""Everything a person can do to a strategy as blocks has an API route and an
MCP tool, or a written reason why not (REQ-FLOW-API-1).

What a person can do to the document is the list of typed edits
(:data:`stonks.strategies.flow.edits.FlowEdit`): every editor changes a flow
only through them (REQ-FLOW-API-3). Besides the edits, a person reads the
flow, its blocks, its values and what a test would cost. This test fails
when an edit is added that the MCP tool does not describe, or a Studio flow
route is added that neither reaches MCP nor says why.
"""

from __future__ import annotations

import json
import tomllib
import typing
from pathlib import Path

from stonks.strategies.flow.edits import FlowEdit

ROOT = Path(__file__).resolve().parents[3]
MATRIX = ROOT / "tests" / "parity" / "capabilities.toml"
OPENAPI = ROOT / "web" / "openapi.json"
MIN_REASON = 12

#: Studio routes that act on a strategy as blocks.
FLOW_ROUTES = ("/flow", "/blocks", "/estimate")


def _edit_ops() -> set[str]:
    union = typing.get_args(FlowEdit)[0]
    return {typing.get_args(m.model_fields["op"].annotation)[0] for m in typing.get_args(union)}


def _capabilities() -> list[dict]:
    return tomllib.loads(MATRIX.read_text(encoding="utf-8"))["capability"]


def _flow_routes() -> list[str]:
    spec = json.loads(OPENAPI.read_text(encoding="utf-8"))
    out = []
    for path, ops in spec["paths"].items():
        if not path.startswith("/api/studio") or not any(p in path for p in FLOW_ROUTES):
            continue
        out += [
            f"{m.upper()} {path}" for m in ops if m in {"get", "post", "put", "patch", "delete"}
        ]
    return out


def test_every_edit_reaches_mcp() -> None:
    from stonks.mcp.docs import collect_reference

    tools = {t["name"]: t for t in collect_reference()["tools"]}
    described = json.dumps(tools["edit_draft_flow"]["input_schema"])
    for op in sorted(_edit_ops()):
        assert op in described, f"edit_draft_flow does not describe the edit {op!r}"


def test_every_edit_goes_through_the_one_edit_route() -> None:
    spec = json.loads(OPENAPI.read_text(encoding="utf-8"))
    body = spec["paths"]["/api/studio/drafts/{draft_id}/flow/edits"]["post"]
    schema = json.dumps(spec["components"]["schemas"])
    assert body["operationId"] == "editDraftFlow"
    for op in _edit_ops():
        assert f'"{op}"' in schema, f"the API schema has no edit {op!r}"


def test_every_flow_route_has_an_mcp_tool_or_a_reason() -> None:
    routes = _flow_routes()
    assert "POST /api/studio/drafts/{draft_id}/flow/values" in routes
    by_route = {r: c for c in _capabilities() for r in c.get("routes", [])}
    for route in routes:
        capability = by_route.get(route)
        assert capability is not None, f"{route} is in no capability"
        mcp = capability.get("mcp")
        if isinstance(mcp, dict):
            assert len(str(mcp.get("limited", ""))) >= MIN_REASON, f"{route}: say why not"
        else:
            assert mcp, f"{route} has no MCP tool"
