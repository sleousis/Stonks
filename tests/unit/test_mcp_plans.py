"""The plan tools of the MCP server (REQ-LEAD-EASE-3): the same actions as
the API, every write behind ``confirm``, and only a draft for a plan that
trades real money."""

from __future__ import annotations

from typing import Any

import pytest
from mcp import Client
from mcp.server import MCPServer

from stonks.assistant import catalog
from stonks.mcp.client import ApiError
from stonks.mcp.tools import plans
from stonks.mcp.tools.common import ToolContext

TERMS = {
    "name": "World",
    "amount": 200.0,
    "currency": "EUR",
    "cadence": "monthly",
    "first_date": "2026-01-02",
    "target": {"kind": "mix", "weights": {"VWCE.XETRA": 1.0}},
    "acts": "auto",
    "book": "broker",
    "drift_band": 0.05,
}


class FakeApi:
    """Keeps every call. ``real``: a direct change is refused, as the app
    refuses one of a real-money plan."""

    def __init__(self, *, real: bool) -> None:
        self.real = real
        self.calls: list[tuple[str, str, Any]] = []

    def redact(self, text: str) -> str:
        return text

    def _write(self, method: str, path: str, body: Any) -> Any:
        self.calls.append((method, path, body))
        direct = method == "PUT" or path.endswith("/actions")
        if self.real and direct:
            raise ApiError("only a draft from here", status=409, code="plan_draft_only")
        if path.endswith("/preview"):
            return {"next": None, "problems": ["not yours to buy"]}
        return {"id": "pld_1" if path.endswith("/drafts") else "pln_1"}

    async def get(self, path: str, params: Any = None) -> Any:
        self.calls.append(("GET", path, params))
        return {"id": "pln_1", "portfolio_id": "pf_1", "terms": dict(TERMS), "items": []}

    async def post(self, path: str, body: Any = None) -> Any:
        return self._write("POST", path, body)

    async def put(self, path: str, body: Any) -> Any:
        return self._write("PUT", path, body)

    @property
    def writes(self) -> list[tuple[str, str]]:
        return [(m, p) for m, p, _ in self.calls if m != "GET" and not p.endswith("/preview")]


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def _call(api: FakeApi, tool: str, args: dict[str, Any]) -> Any:
    t = ToolContext(MCPServer("plans"), api)  # type: ignore[arg-type]
    plans.register(t)
    async with Client(t.server) as client:
        out = await client.call_tool(tool, args)
    assert not out.is_error, out.content
    return out.structured_content


CREATE = {
    "portfolio_id": "pf_1",
    "amount": 200,
    "currency": "eur",
    "cadence": "monthly",
    "first_date": "2026-01-02",
    "mix": {"VWCE.XETRA": 1.0},
}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("create_plan", CREATE),
        ("change_plan", {"plan_id": "pln_1", "amount": 250}),
        ("set_plan_state", {"plan_id": "pln_1", "action": "pause"}),
    ],
)
async def test_nothing_is_written_without_a_confirm(tool, args):
    api = FakeApi(real=False)
    out = await _call(api, tool, args)
    assert out["preview"] is True and out["applied"] is False
    assert api.writes == []


@pytest.mark.anyio
async def test_a_new_plan_never_asks_for_real_orders():
    api = FakeApi(real=False)
    shown = await _call(api, "create_plan", CREATE)
    assert shown["warnings"] == ["not yours to buy"]
    made = await _call(api, "create_plan", CREATE | {"confirm": True})
    assert made["applied"] is True
    [(_, path, body)] = [c for c in api.calls if c[1] == "/api/plans"]
    assert path == "/api/plans" and "book" not in body and body["acts"] == "remind"
    assert body["currency"] == "EUR"


@pytest.mark.anyio
async def test_a_paper_plan_changes_directly():
    api = FakeApi(real=False)
    out = await _call(api, "change_plan", {"plan_id": "pln_1", "amount": 250, "confirm": True})
    assert out["applied"] is True and api.writes == [("PUT", "/api/plans/pln_1")]
    sent = api.calls[-1][2]
    assert sent == TERMS | {"amount": 250}  # what is left out stays


@pytest.mark.anyio
async def test_a_change_to_reminders_sends_no_orders():
    api = FakeApi(real=False)
    await _call(api, "change_plan", {"plan_id": "pln_1", "acts": "remind", "confirm": True})
    assert api.calls[-1][2]["book"] == "paper"


@pytest.mark.anyio
async def test_a_real_money_plan_only_gets_a_draft():
    api = FakeApi(real=True)
    out = await _call(api, "change_plan", {"plan_id": "pln_1", "amount": 50, "confirm": True})
    assert out["applied"] is False and out["draft"]["id"] == "pld_1"
    assert "web app" in out["next_step"]
    assert api.calls[-1] == (
        "POST",
        "/api/plans/pln_1/drafts",
        {"action": "change", "terms": TERMS | {"amount": 50}},
    )
    out = await _call(api, "set_plan_state", {"plan_id": "pln_1", "action": "end", "confirm": True})
    assert out["applied"] is False
    assert api.calls[-1][2] == {"action": "end"}


def test_the_assistant_asks_before_each_plan_write_and_never_applies_a_draft():
    about, tools = catalog.CATEGORIES["plans"]
    assert about
    writes = {"create_plan", "change_plan", "set_plan_state"}
    assert writes <= tools
    for name in writes:
        assert name in catalog.REVIEWED_WRITES and name not in catalog.RESEARCH_WRITES
        assert not catalog.runs_without_asking(name, {})
        assert catalog.confirm_payload(name, {})["verb"]
    assert not any("apply" in t or "draft" in t for t in tools)
