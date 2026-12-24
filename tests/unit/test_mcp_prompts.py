"""MCP prompts for the common flows, built only from read tools (REQ-API-MCP-19)."""

from __future__ import annotations

import re

import anyio
import pytest
from mcp import Client

from stonks.assistant.skills import BUILTINS
from stonks.mcp.client import ApiClient
from stonks.mcp.prompts import PROMPTS, skill_prompt_name
from stonks.mcp.server import build_server


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _server(toolsets=None):
    api = ApiClient("http://127.0.0.1:1", token=None)
    return build_server(api, toolsets=toolsets)


def test_three_common_flows_are_offered():
    names = {p.name for p in PROMPTS}
    assert {"morning_check", "why_did_it_trade", "compare_strategies"} <= names


def test_every_prompt_uses_only_read_tools_that_exist():
    async def run():
        return await _server().list_tools()

    tools = {t.name: t for t in anyio.run(run)}
    for prompt in PROMPTS:
        assert prompt.tools, prompt.name
        for name in prompt.tools:
            assert name in tools, (prompt.name, name)
            hints = tools[name].annotations
            assert hints is not None and hints.read_only_hint, (prompt.name, name)


def test_prompt_text_names_only_its_declared_tools():
    for prompt in PROMPTS:
        text = prompt.render({a.name: "X" for a in prompt.arguments})
        mentioned = set(re.findall(r"\b((?:get|list|compare)_[a-z_]+)\b", text))
        assert mentioned <= set(prompt.tools), (prompt.name, mentioned - set(prompt.tools))
        assert "never" in text.lower()


@pytest.mark.anyio
async def test_prompts_are_listed_and_rendered_over_mcp():
    async with Client(_server()) as client:
        listed = {p.name: p for p in (await client.list_prompts()).prompts}
        assert "why_did_it_trade" in listed
        args = {a.name: a.required for a in listed["why_did_it_trade"].arguments or []}
        assert args["ticker"] is True
        got = await client.get_prompt("why_did_it_trade", {"ticker": "AAPL.US"})
        text = got.messages[0].content.text  # type: ignore[union-attr]
        assert "AAPL.US" in text
        assert "list_trade_decisions" in text


@pytest.mark.anyio
async def test_a_limited_token_gets_only_prompts_whose_tools_it_has():
    async with Client(_server(toolsets={"decisions"})) as client:
        names = {p.name for p in (await client.list_prompts()).prompts}
    assert "morning_check" not in names


# ---- the chat's built-in skills as prompts (CHAT-SKILL-11) ------------------------


@pytest.mark.anyio
async def test_builtin_skills_are_mcp_prompts_with_typed_arguments():
    async with Client(_server()) as client:
        listed = {p.name: p for p in (await client.list_prompts()).prompts}
        metric = listed["skill_explain_metric"]
        assert metric.description == BUILTINS["builtin:explain-metric"].description
        args = {a.name: a.required for a in metric.arguments or []}
        assert args == {"metric": True, "strategy_id": False}
        got = await client.get_prompt("skill_explain_metric", {"metric": "Sharpe"})
        text = got.messages[0].content.text  # type: ignore[union-attr]
        assert "- metric: Sharpe" in text
        assert BUILTINS["builtin:explain-metric"].body in text
        review = await client.get_prompt("skill_portfolio_review", {})
        assert "Use only these tools: get_portfolio" in review.messages[0].content.text  # type: ignore[union-attr]


@pytest.mark.anyio
async def test_every_builtin_skill_is_offered_to_a_token_with_every_tool():
    """A built-in that names a tool nobody has was silently left out."""
    async with Client(_server()) as client:
        names = {p.name for p in (await client.list_prompts()).prompts}
    assert {skill_prompt_name(s) for s in BUILTINS.values()} <= names


@pytest.mark.anyio
async def test_a_skill_prompt_needs_every_tool_it_names():
    async with Client(_server(toolsets={"decisions"})) as client:
        names = {p.name for p in (await client.list_prompts()).prompts}
    assert {n for n in names if n.startswith("skill_")} == set()
    async with Client(_server(toolsets={"reads", "calendars"})) as client:
        names = {p.name for p in (await client.list_prompts()).prompts}
    assert "skill_news_digest" in names
    assert "skill_price_alert_setup" not in names
