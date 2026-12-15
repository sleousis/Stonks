"""MCP prompts for the common flows (REQ-API-MCP-19).

A prompt is a ready-made request a person picks in their MCP client
("Morning check", "Why did it trade?", "Compare strategies"). Each one is
built only from read tools: it tells the model which ``get_*`` / ``list_*``
tools to call and never asks it to change anything. Adding a flow is one
row in :data:`PROMPTS`; a prompt whose tools a limited token lacks is not
offered at all. The assistant chat's built-in skills are offered too, as
``skill_<name>`` with their typed arguments (CHAT-SKILL-11).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from mcp.server import MCPServer
from mcp.server.mcpserver.prompts.base import Prompt, PromptArgument

from stonks.assistant.skills import BUILTINS, Skill

_READ_ONLY = (
    "Use only the read tools named here. Never place, change or cancel an order, and "
    "never change a strategy, subscription or setting. Say which tool each figure came "
    "from and its as-of date. Give facts, not advice."
)


@dataclass(frozen=True)
class FlowArg:
    name: str
    description: str
    required: bool = False


@dataclass(frozen=True)
class FlowPrompt:
    """One prompt: its arguments, the read tools it uses and its text.

    ``template`` is formatted with the arguments; a missing optional
    argument renders as its ``fallback`` sentence."""

    name: str
    title: str
    description: str
    tools: tuple[str, ...]
    template: str
    arguments: tuple[FlowArg, ...] = ()
    fallbacks: Mapping[str, str] | None = None

    def render(self, args: Mapping[str, str | None]) -> str:
        values: dict[str, str] = {}
        for arg in self.arguments:
            value = (args.get(arg.name) or "").strip()
            if not value:
                value = (self.fallbacks or {}).get(arg.name, "")
            values[arg.name] = value
        return self.template.format(**values).strip() + "\n\n" + _READ_ONLY


PROMPTS: tuple[FlowPrompt, ...] = (
    FlowPrompt(
        name="morning_check",
        title="Morning check",
        description="Is everything healthy, what changed overnight and what waits for me today.",
        tools=(
            "get_api_health",
            "get_health_report",
            "list_halts",
            "list_portfolios",
            "get_portfolio",
            "get_pnl",
            "list_tickets",
            "list_order_drafts",
            "list_alerts",
            "get_calendar",
        ),
        arguments=(FlowArg("portfolio_id", "one of your portfolios; default: all of them"),),
        fallbacks={"portfolio_id": "each of my portfolios (list_portfolios)"},
        template="""
Give me my morning check for {portfolio_id}.
1. Is Stonks healthy? Call get_api_health and get_health_report, and list_halts for any
   halt that blocks trading.
2. Where do I stand? Call get_portfolio and get_pnl: value, cash, yesterday's change and
   drawdown.
3. What waits for me? Call list_tickets and list_order_drafts for anything to approve, and
   list_alerts for anything unread.
4. What is coming? Call get_calendar for earnings and ex-dividend dates of my holdings this
   week.
Answer in four short sections with the most urgent item first.
""",
    ),
    FlowPrompt(
        name="why_did_it_trade",
        title="Why did it trade?",
        description="Why a ticker did or did not trade in one of my portfolios.",
        tools=(
            "list_trade_decisions",
            "list_trade_journal",
            "list_orders",
            "get_strategy_agreement",
        ),
        arguments=(
            FlowArg("ticker", "the instrument, e.g. AAPL.US", required=True),
            FlowArg("portfolio_id", "one of your portfolios; default: your own book"),
        ),
        fallbacks={"portfolio_id": "my default portfolio"},
        template="""
Why did {ticker} trade (or not trade) in {portfolio_id}?
1. Call list_trade_decisions for {ticker}: each row names the step that decided (signal,
   construction, a risk rule, lot rounding, a halt).
2. Call list_trade_journal and list_orders for {ticker}: the trigger, signal score and rank,
   and what filled.
3. Call get_strategy_agreement to show whether each active strategy agrees with the
   holding today.
Explain the chain from signal to order in plain words, oldest step first.
""",
    ),
    FlowPrompt(
        name="compare_strategies",
        title="Compare strategies",
        description="Two or more registered strategies side by side on their paper record.",
        tools=("list_strategies", "get_strategy", "get_tear_sheet", "get_golive_report"),
        arguments=(
            FlowArg("strategy_ids", "strategy ids separated by commas; default: the active ones"),
        ),
        fallbacks={"strategy_ids": "my active strategies (list_strategies with status active)"},
        template="""
Compare these strategies: {strategy_ids}.
1. Call get_strategy for each: class, parameters and survival-test results.
2. Call get_tear_sheet for each: paper return, Sharpe, worst drawdown and turnover.
3. Call get_golive_report for each: which approval checks pass and which do not.
Put the figures in one table with a row per strategy, then say in two sentences where
they differ most.
""",
    ),
)


def _fn(prompt: FlowPrompt):
    def render(**kwargs: str | None) -> str:
        return prompt.render(kwargs)

    return render


def skill_prompt_name(skill: Skill) -> str:
    return "skill_" + skill.name.replace("-", "_")


def render_skill(skill: Skill, args: Mapping[str, str | None]) -> str:
    """A built-in skill as a prompt: its body, the values given for its
    typed arguments, and the tools it keeps to (CHAT-SKILL-11)."""
    parts = [skill.body]
    given = [
        f"- {a.name}: {value}"
        for a in skill.arguments
        if (value := (args.get(a.name) or "").strip())
    ]
    if given:
        parts.append("Values:\n" + "\n".join(given))
    if skill.allowed_tools:
        parts.append("Use only these tools: " + ", ".join(skill.allowed_tools) + ".")
    parts.append(
        "Say which tool each figure came from and its as-of date. Give facts, not advice. "
        "Never place, change or cancel an order."
    )
    return "\n\n".join(parts)


def _skill_fn(skill: Skill):
    def render(**kwargs: str | None) -> str:
        return render_skill(skill, kwargs)

    return render


def _register_skills(server: MCPServer, tools: Collection[str]) -> None:
    """The chat's built-in skills, each as a prompt with typed arguments,
    when every tool it names is one this token may use."""
    for skill in BUILTINS.values():
        if skill.allowed_tools and not set(skill.allowed_tools) <= set(tools):
            continue
        server.add_prompt(
            Prompt(
                name=skill_prompt_name(skill),
                title=skill.name.replace("-", " ").capitalize(),
                description=skill.description,
                arguments=[
                    PromptArgument(name=a.name, description=a.description, required=a.required)
                    for a in skill.arguments
                ],
                fn=_skill_fn(skill),
                context_kwarg=None,
            )
        )


def register_prompts(server: MCPServer, tools: Collection[str]) -> None:
    """Add each prompt whose read tools are all among ``tools`` (the tools
    this server's token may use), then the chat's built-in skills."""
    _register_skills(server, tools)
    for prompt in PROMPTS:
        if not set(prompt.tools) <= set(tools):
            continue
        server.add_prompt(
            Prompt(
                name=prompt.name,
                title=prompt.title,
                description=prompt.description,
                arguments=[
                    PromptArgument(name=a.name, description=a.description, required=a.required)
                    for a in prompt.arguments
                ],
                fn=_fn(prompt),
                context_kwarg=None,
            )
        )
