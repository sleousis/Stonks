"""The preview and applied envelope of the guarded MCP write tools.

Two parts. The helper tests pin ``guards.preview`` and ``guards.applied``
(key set, key order, the warnings-omitted case and a custom next step).
The characterization tests call every guarded write tool against a fake
API, with and without ``confirm``, and compare the JSON (key order
included) with a recorded snapshot, so the envelope cannot drift.

Regenerate the snapshot with ``STONKS_UPDATE_MCP_SNAPSHOT=1`` only when a
change to a tool's output is intended.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.server import MCPServer

from stonks.mcp.guards import CONFIRM_HINT, applied, preview
from stonks.mcp.tools import (
    connections,
    execution,
    guarded,
    halts,
    jobs,
    model_versions,
    notifications,
    orders,
    price_alerts,
    screen_alerts,
    screener,
    studio,
    subscriptions,
    universes,
)
from stonks.mcp.tools.common import ToolContext, queue_lab_run

SNAPSHOT = Path(__file__).with_name("mcp_preview_envelope_snapshot.json")
UPDATE = os.environ.get("STONKS_UPDATE_MCP_SNAPSHOT") == "1"


# --- the helpers ---------------------------------------------------------------------


def test_preview_puts_the_flags_first_then_payload_warnings_and_next_step():
    out = preview(order={"id": 1}, request={"a": 2}, warnings=["careful"])
    assert list(out) == ["preview", "applied", "order", "request", "warnings", "next_step"]
    assert out == {
        "preview": True,
        "applied": False,
        "order": {"id": 1},
        "request": {"a": 2},
        "warnings": ["careful"],
        "next_step": CONFIRM_HINT,
    }


def test_preview_leaves_warnings_out_when_none_are_given():
    out = preview(rule={"id": "r1"})
    assert list(out) == ["preview", "applied", "rule", "next_step"]


def test_preview_keeps_an_empty_warnings_list():
    assert preview(warnings=[])["warnings"] == []


def test_preview_takes_a_custom_next_step():
    out = preview(check={}, warnings=[], next_step="do it in the web app")
    assert list(out) == ["preview", "applied", "check", "warnings", "next_step"]
    assert out["next_step"] == "do it in the web app"


def test_applied_puts_the_flags_first_then_the_payload():
    out = applied(job={"id": "j1"}, next_step="wait")
    assert list(out) == ["preview", "applied", "job", "next_step"]
    assert out["preview"] is False and out["applied"] is True


def test_helpers_return_a_new_dict_each_time():
    assert preview() is not preview()
    assert applied() == {"preview": False, "applied": True}


# --- characterization of every guarded write tool -------------------------------------


class FakeApi:
    """Answers every call with one canned record that names the call, so
    each tool's output shows which request it made."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def _answer(self, method: str, path: str, payload: Any = None) -> dict[str, Any]:
        self.calls.append((method, path))
        return {
            "method": method,
            "path": path,
            "sent": payload,
            "id": "s1",
            "name": "n",
            "kind": "exchange",
            "status": "shadow",
            "class_path": "pkg.Strat",
            "params": {"a": 1},
            "survival_reports": [
                {"test_id": "t1", "passed": True},
                {"test_id": "t2", "passed": False},
            ],
            "items": [{"id": "sub_1", "client_id": "c1", "version": 2, "mode": "notify"}],
            "provider": "fakebroker",
            "passed": False,
            "live": True,
            "adjustments": [{"rule": "max_weight"}],
            "registered_strategy_id": "s1",
            "strategy_status": "shadow",
            "event_alerts": [{"topic": "earnings", "enabled": True}],
            "economic_alerts": {
                "countries": ["US"],
                "default_countries": False,
                "min_importance": "high",
                "options": ["US", "EU"],
            },
        }

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._answer("GET", path, params)

    async def post(self, path: str, body: dict[str, Any] | None = None) -> Any:
        return self._answer("POST", path, body)

    async def patch(self, path: str, body: dict[str, Any]) -> Any:
        return self._answer("PATCH", path, body)

    async def put(self, path: str, body: dict[str, Any]) -> Any:
        return self._answer("PUT", path, body)

    async def delete(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._answer("DELETE", path)

    def redact(self, message: str) -> str:
        return message


MODULES = (
    connections,
    execution,
    guarded,
    halts,
    jobs,
    model_versions,
    notifications,
    orders,
    price_alerts,
    screen_alerts,
    screener,
    studio,
    subscriptions,
    universes,
)

R = "a reason long enough to pass every check"

#: (case name, tool, arguments without confirm)
CASES: list[tuple[str, str, dict[str, Any]]] = [
    ("sync_connection", "sync_connection", {"connection_id": "conn1"}),
    ("sync_all_connections", "sync_all_connections", {}),
    (
        "set_execution_algo",
        "set_execution_algo",
        {"portfolio_id": "pf1", "algo": "twap", "params": {"slices": 4}},
    ),
    (
        "confirm_rebalance",
        "confirm_rebalance",
        {"portfolio_id": "pf1", "source": "strategy", "strategy_id": "s1", "reason": R},
    ),
    ("promote_strategy", "promote_strategy", {"strategy_id": "s1", "reason": R}),
    ("shadow_strategy", "shadow_strategy", {"strategy_id": "s1", "reason": R}),
    ("retire_strategy", "retire_strategy", {"strategy_id": "s1", "reason": R}),
    ("run_tick_dry", "run_tick", {"tickers": ["AAPL.US"]}),
    ("run_tick_real", "run_tick", {"dry_run": False}),
    (
        "engage_kill_switch",
        "engage_kill_switch",
        {"scope": "portfolio", "portfolio_id": "pf1", "reason": R},
    ),
    (
        "engage_kill_switch_buys_only",
        "engage_kill_switch",
        {"scope": "global", "reason": R, "buys_only": True},
    ),
    ("retrain_models", "retrain_models", {"strategy_ids": ["s1"], "force": True}),
    (
        "swap_model_version",
        "swap_model_version",
        {"strategy_id": "s1", "version": 2, "reason": R},
    ),
    (
        "reject_model_version",
        "reject_model_version",
        {"strategy_id": "s1", "version": 2, "reason": R},
    ),
    (
        "set_event_alerts",
        "set_event_alerts",
        {"earnings": True, "economic_countries": ["US"], "economic_importance": "high"},
    ),
    (
        "place_order",
        "place_order",
        {"ticker": "AAPL.US", "side": "buy", "quantity": 3, "reason": R, "portfolio_id": "pf1"},
    ),
    (
        "change_order",
        "change_order",
        {"client_id": "c1", "reason": R, "portfolio_id": "pf1", "quantity": 2},
    ),
    ("cancel_order", "cancel_order", {"client_id": "c1", "reason": R, "portfolio_id": "pf1"}),
    ("cancel_ingest", "cancel_ingest", {"job_id": "j1"}),
    ("delete_price_alert", "delete_price_alert", {"alert_id": "pa1"}),
    ("delete_screen", "delete_screen", {"screen_id": "scr1"}),
    (
        "save_screen_as_universe_rule",
        "save_screen_as_universe",
        {"universe_id": "cheap_tech", "screen_id": "scr1"},
    ),
    (
        "save_screen_as_universe_snapshot",
        "save_screen_as_universe",
        {"universe_id": "cheap_tech", "screen_id": "scr1", "mode": "snapshot"},
    ),
    ("delete_screen_alert", "delete_screen_alert", {"screen_id": "scr1"}),
    ("delete_draft", "delete_draft", {"draft_id": "d1"}),
    ("register_draft", "register_draft", {"draft_id": "d1"}),
    ("enable_draft", "enable_draft", {"draft_id": "d1", "reason": R}),
    ("disable_draft", "disable_draft", {"draft_id": "d1", "reason": R}),
    ("subscribe", "subscribe", {"strategy_id": "s1", "mode": "paper", "portfolio_id": "pf1"}),
    (
        "update_subscription",
        "update_subscription",
        {"subscription_id": "sub_1", "enabled": False, "reason": R},
    ),
    (
        "create_universe",
        "create_universe",
        {"universe_id": "u1", "kind": "list", "spec": {"tickers": ["AAPL.US"]}},
    ),
    ("update_universe", "update_universe", {"universe_id": "u1", "kind": "rule", "name": "U"}),
    ("refresh_universe", "refresh_universe", {"universe_id": "u1"}),
    ("fetch_index", "fetch_index", {"index_id": "sp500"}),
    (
        "ensure_universe_data",
        "ensure_universe_data",
        {"universe_id": "u1", "start": "2025-01-01", "end": "2025-06-30"},
    ),
    (
        "import_index_history",
        "import_index_history",
        {"index_id": "sp500", "content": "date,ticker,action\n2025-01-02,AAPL.US,add\n"},
    ),
    ("delete_universe", "delete_universe", {"universe_id": "u1"}),
]


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _context() -> ToolContext:
    server = MCPServer("envelope")
    t = ToolContext(server, FakeApi())  # type: ignore[arg-type]
    for module in MODULES:
        module.register(t)
    return t


async def _outcomes() -> dict[str, Any]:
    t = _context()
    out: dict[str, Any] = {}
    async with Client(t.server) as client:
        for name, tool, args in CASES:
            for confirm in (False, True):
                res = await client.call_tool(tool, {**args, "confirm": confirm})
                if res.is_error:
                    text = " ".join(getattr(c, "text", "") for c in res.content)
                    value: Any = {"error": text}
                else:
                    value = res.structured_content
                out[f"{name}:{'confirm' if confirm else 'preview'}"] = value
    lab_t = ToolContext(MCPServer("lab"), FakeApi())  # type: ignore[arg-type]
    for flag in ("register_strategy", "register_if_passes"):
        body = {"strategy": "momentum", flag: True}
        out[f"queue_lab_run_{flag}:preview"] = await queue_lab_run(lab_t, "/api/lab", body, False)
        out[f"queue_lab_run_{flag}:confirm"] = await queue_lab_run(lab_t, "/api/lab", body, True)
    return out


def _dump(value: Any) -> str:
    return json.dumps(value, indent=1, default=str)


@pytest.mark.anyio
async def test_every_guarded_tool_returns_the_recorded_envelope():
    got = await _outcomes()
    if UPDATE:
        SNAPSHOT.write_text(_dump(got) + "\n", encoding="utf-8")
    want = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert list(got) == list(want)
    for key, value in got.items():
        # Order sensitive: the JSON text, key order included, must match.
        assert _dump(value) == _dump(want[key]), key


@pytest.mark.anyio
async def test_every_preview_is_flagged_and_every_confirm_applies_or_refuses():
    got = await _outcomes()
    for key, value in got.items():
        if key.endswith(":preview"):
            assert list(value)[:2] == ["preview", "applied"], key
            assert value["preview"] is True and value["applied"] is False, key
            assert "next_step" in value, key
        elif "error" not in value:
            assert list(value)[:2] == ["preview", "applied"], key
            assert value["preview"] is False and value["applied"] is True, key
