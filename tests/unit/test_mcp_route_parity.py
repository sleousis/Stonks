"""Every MCP tool offers what its REST route takes.

A tool's inputs are written by hand, so a field added to a route is easily
missed. This test reads each tool's own calls (:mod:`stonks.mcp.tool_routes`)
and the committed OpenAPI document, and compares names and closed sets. What
a tool leaves out on purpose stands in ``LEFT_OUT`` with the reason.
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path
from typing import Any

import pytest

from stonks.mcp.docs import collect_reference
from stonks.mcp.tool_routes import tool_route_calls
from stonks.mcp.tools.common import ALIASES

_OPENAPI = Path(__file__).parents[2] / "web" / "openapi.json"

#: Route fields no tool offers, whatever the route.
NEVER = {
    "actor": "the API audits the owner of the server's token",
    "cursor": "limit and offset page the same rows",
}
_LOCKBOX = "a person opens the months kept back for the final check, in the web app"
_ORDERS = "a plan made here starts as reminders or on paper; a person moves it to a broker"
_DEMOTION = "the approval check it leaves out only guards approvals"
_NO_COST = "it does not change what a test costs to run"
_COUNTED = "every test of a factor counts as a trial; leaving one out is a person's choice"
_NEWEST = dict.fromkeys(("limit", "offset"), "runs oldest first: its newest rows are given")
_DRAFT = "built by the tool for a plan about real money"
#: ``{tool: {route field: why it is not offered, or the input that sets it}}``.
LEFT_OUT: dict[str, dict[str, str]] = {
    "change_plan": {
        "action": _DRAFT,
        "terms": _DRAFT,
        "book": _ORDERS,
        "broker_plan": _ORDERS,
        "currency": "kept from the plan",
        "portfolio_id": "kept from the plan",
        "target": "set by mix",
    },
    "confirm_rebalance": {"key": "the server makes one from the plan's trades"},
    "create_plan": {
        "book": _ORDERS,
        "broker_plan": _ORDERS,
        "plan_id": "only a change of a plan has one",
        "target": "set by mix or strategy_id",
    },
    "create_price_alert": {"enabled": "a new alert is on; update_price_alert turns it off"},
    "create_universe": {"id": "set by universe_id"},
    "disable_draft": {"override": _DEMOTION},
    "estimate_draft_test": {
        "account_currency": _NO_COST,
        "benchmark": _NO_COST,
        "cost_model": _NO_COST,
        "fee_per_trade": _NO_COST,
        "fill_from": _NO_COST,
        "initial_cash": _NO_COST,
        "rebalance_every_bars": _NO_COST,
        "slippage_bps": _NO_COST,
        "threshold": _NO_COST,
    },
    "get_block_catalogue": {"q": "set by search"},
    "get_coverage": {"q": "set by search"},
    "get_moves_together": {
        "names": "set by tickers",
        "pairs": "every pair is for a drawn grid; the closest and farthest are sent",
        "source": "follows from portfolio_id, watchlist_id or tickers",
    },
    "get_model_version_history": _NEWEST,
    "get_strategy_history": _NEWEST,
    "list_signups": {"origin": "always the accounts people made themselves"},
    "register_draft": {"open_lists": "a person opens a private list to everyone, in the web app"},
    "reject_model_version": {"override": _DEMOTION},
    "retire_strategy": {"override": _DEMOTION},
    "run_backtest": {"strategy": "set by strategy_id, or class_path and params"},
    "run_draft_lab": {"open_lockbox_reason": _LOCKBOX},
    "run_factor_bench": {"record": _COUNTED},
    "run_lab": {"open_lockbox_reason": _LOCKBOX, "strategy": "set by class_path"},
    "run_rank_test": {"record": _COUNTED},
    "run_signal_ic": {"strategy": "set by strategy_id, or class_path and params"},
    "run_sweep": {
        "open_lockbox_reason": _LOCKBOX,
        "register_if_passes": "a sweep from here never registers; run_lab does, with confirm",
        "register_strategy": "a sweep from here never registers; run_lab does, with confirm",
    },
    "run_tick": {"bars_due_at": "the scheduler sends its own fire time"},
    "set_event_alerts": {
        "economic_alerts": "set by economic_countries and economic_importance",
        "event_alerts": "set by earnings, dividends and economic",
        "preferences": "channels per category are set in the web app",
    },
    "set_plan_state": {"terms": "only a change of terms has them"},
    "shadow_strategy": {"override": _DEMOTION},
    "update_subscription": {
        "confirm_portfolio_name": "typed for a switch to approve or auto, refused here"
    },
    "verify_lab_results": {
        "alert": "the weekly job alerts the operator; here the answer is read at once",
        "take_missing_snapshots": "the weekly job keeps the snapshots",
    },
}
#: ``{tool: {input: why it takes fewer values than its route}}``.
FEWER_VALUES: dict[str, dict[str, str]] = {
    "subscribe": {"mode": "a new follow starts in notify or paper"},
    "update_subscription": {"mode": "approve and auto need a second factor in the web app"},
}


def _resolve(schema: dict[str, Any], parts: dict[str, Any]) -> list[dict[str, Any]]:
    """The schema without references and unions: every object or value it may be."""
    if "$ref" in schema:
        return _resolve(parts[schema["$ref"].rsplit("/", 1)[-1]], parts)
    inner = [s for key in ("anyOf", "allOf", "oneOf") for s in schema.get(key, [])]
    return [schema, *(r for s in inner for r in _resolve(s, parts))]


def _enum(schema: dict[str, Any], parts: dict[str, Any]) -> frozenset[Any]:
    options = _resolve(schema, parts)
    options += [r for o in options if "items" in o for r in _resolve(o["items"], parts)]
    return frozenset(v for o in options for v in o.get("enum", ()))


@cache
def _routes() -> dict[tuple[str, str], dict[str, frozenset[Any]]]:
    """``{(method, path): {field: its closed set}}``, deprecated fields left out."""
    doc = json.loads(_OPENAPI.read_text(encoding="utf-8"))
    parts = doc["components"]["schemas"]
    out: dict[tuple[str, str], dict[str, frozenset[Any]]] = {}
    for path, methods in doc["paths"].items():
        for method, op in methods.items():
            fields = {
                p["name"]: p["schema"] for p in op.get("parameters", []) if p["in"] == "query"
            }
            content = op.get("requestBody", {}).get("content", {})
            if body := content.get("application/json", {}).get("schema"):
                for option in _resolve(body, parts):
                    fields |= option.get("properties", {})
            out[method.upper(), re.sub(r"\{[^}]*\}", "{}", path)] = {
                name: _enum(schema, parts)
                for name, schema in fields.items()
                if not schema.get("deprecated")
            }
    return out


@cache
def _tools() -> dict[str, dict[str, Any]]:
    return {t["name"]: t["input_schema"] for t in collect_reference()["tools"]}


def _expected(tool: str) -> dict[str, frozenset[Any]]:
    """The fields of the routes ``tool`` calls. A tool that writes also reads
    to build its preview, and those reads take no input of the tool's."""
    calls = tool_route_calls()[tool]
    writes = [c for c in calls if c[0] != "GET"]
    return {
        name: values for call in writes or calls for name, values in _routes().get(call, {}).items()
    }


@pytest.mark.parametrize("tool", sorted(tool_route_calls()))
def test_a_tool_offers_every_field_of_its_route(tool):
    left_out = NEVER | LEFT_OUT.get(ALIASES.get(tool, tool), {})
    missing = set(_expected(tool)) - set(_tools()[tool].get("properties", {})) - set(left_out)
    assert not missing, f"add these inputs to {tool}, or say why not in LEFT_OUT"


@pytest.mark.parametrize("tool", sorted(tool_route_calls()))
def test_a_tool_names_the_same_closed_sets_as_its_route(tool):
    schema = _tools()[tool]
    fewer = FEWER_VALUES.get(ALIASES.get(tool, tool), {})
    for name, values in _expected(tool).items():
        offered = _enum(schema.get("properties", {}).get(name, {}), schema.get("$defs", {}))
        if not values or not offered:
            continue
        assert not offered - values, f"{tool} {name}: the route refuses these"
        if name not in fewer:
            assert offered == values, f"{tool} {name}: values the tool does not offer"


def test_every_exception_is_still_needed():
    for tool, fields in LEFT_OUT.items():
        stale = set(fields) - (set(_expected(tool)) - set(_tools()[tool]["properties"]))
        assert not stale, f"{tool}: remove from LEFT_OUT"


def test_backfill_status_reads_the_in_app_backfill():
    from stonks.mcp.tools.reads import ROUTE_READS

    tools = {t["name"]: t for t in collect_reference()["tools"]}
    tool = tools["backfill_status"]
    assert tool["annotations"]["read_only"] is True
    assert tool["needs_confirm"] is False
    route = next(r for r in ROUTE_READS if r.name == "backfill_status")
    assert route.path == "/api/ingest/backfill/status"
