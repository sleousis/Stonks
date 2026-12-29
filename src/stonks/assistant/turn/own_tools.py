"""The tools the chat answers itself, with no bridge call."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

from stonks.assistant import catalog, compute
from stonks.assistant.figures.facts import walk_texts, walk_tools
from stonks.assistant.model import ToolCall
from stonks.assistant.tools import ToolOutcome
from stonks.assistant.turn.branch import Branch
from stonks.assistant.turn.context import TurnContext, log
from stonks.assistant.turn.offers import Offers
from stonks.assistant.turn.types import SkillLoader


def _without_inputs(answer: Any) -> Any:
    if not isinstance(answer, dict) or not isinstance(answer.get("result"), dict):  # pyright: ignore[reportUnknownMemberType]
        return answer  # pyright: ignore[reportUnknownVariableType]
    result: dict[str, Any] = answer["result"]
    return {**answer, "result": {k: v for k, v in result.items() if k != "inputs"}}  # pyright: ignore[reportUnknownVariableType]


class OwnTools:
    """Plans, tool categories, skills, earlier chats and sums."""

    def __init__(
        self, ctx: TurnContext, *, offers: Offers, branch: Branch, skill_loader: SkillLoader | None
    ) -> None:
        self.ctx = ctx
        self._offers = offers
        self._branch = branch
        self._skill_loader = skill_loader

    def result(self, call: ToolCall) -> ToolOutcome:
        name, args = call.name, call.arguments
        conv = self.ctx.store.get(self.ctx.input.owner_id, self.ctx.input.conversation_id)
        if name == catalog.ENABLE_CATEGORY:
            category = str(args.get("category", ""))
            if category not in catalog.categories():
                return ToolOutcome(ok=False, error=f"no tool category {category!r}")
            # turned on again: it becomes the newest, so the request budget keeps it
            current = [c for c in conv.tool_categories if c != category] + [category]
            self.ctx.store.update(
                self.ctx.input.conversation_id, tool_categories_json=json.dumps(current)
            )
            on = catalog.effective_categories(current, order_tools=self.ctx.gate.order_tools)
            content: dict[str, Any] = {"enabled": list(on)}
            set_aside = [c for c in current if c not in on]
            if set_aside:
                content["set_aside"] = set_aside
                content["hint"] = (
                    "To keep the tool list short, these older categories are off for now."
                    " Turn one on again when you need it."
                )
            return ToolOutcome(ok=True, content=content)
        if name == catalog.LOAD_SKILL:
            wanted = str(args.get("name", "")).strip()[:64]
            body = self._skill_loader(wanted) if self._skill_loader and wanted else None
            if body is None:
                return ToolOutcome(ok=False, error=f"no skill named {wanted!r}")
            # the body is the person's words, never system rules (CHAT-SKILL-7)
            return ToolOutcome(ok=True, content={"skill": body})
        if name == catalog.SEARCH_CHATS:
            return ToolOutcome(ok=True, content=self._search_chats(str(args.get("query", ""))))
        if name == compute.COMPUTE_TOOL:
            return self._compute(args)
        if name == "find_tools":
            found = catalog.find_tools(
                str(args.get("query", "")),
                conv.tool_categories,
                offered_now=self._offers.names,
                skill_tools=self.ctx.input.skill_tools,
            )
            return ToolOutcome(ok=True, content=found)
        enabled = set(
            catalog.effective_categories(
                conv.tool_categories, order_tools=self.ctx.gate.order_tools
            )
        )
        return ToolOutcome(
            ok=True,
            content={
                "categories": [
                    {"name": c, "about": about, "on": c in enabled, "tools": sorted(tools)}
                    for c, (about, tools) in sorted(catalog.categories().items())
                ]
            },
        )

    def _compute(self, args: dict[str, Any]) -> ToolOutcome:
        """``compute_figure``: the sum in Stonks code, over inputs this
        turn's tool data holds (CHAT-GRND-15, CHAT-GRND-22)."""
        raw = args.get("inputs")
        inputs: dict[str, Any] = dict(raw) if isinstance(raw, dict) else {}  # pyright: ignore[reportUnknownArgumentType]
        tools, users = self._branch.turn_data()
        # an earlier sum's result is data, the inputs it repeats are not
        told = [
            replace(t, result=_without_inputs(t.result)) if t.tool == compute.COMPUTE_TOOL else t
            for t in tools
        ]
        try:
            result = compute.figure(
                str(args.get("kind", "")), inputs, walk_tools(told).facts, walk_texts(users)
            )
        except compute.ComputeError as exc:
            return ToolOutcome(ok=False, error=str(exc))
        return ToolOutcome(ok=True, content=result)

    def _search_chats(self, query: str) -> dict[str, Any]:
        """The person's own earlier chats that match ``query``, each with a
        link the answer can cite (CHAT-MCP-7). This chat is left out."""
        try:
            rows = self.ctx.store.search(
                self.ctx.input.owner_id,
                query[:100],
                before_id=None,
                limit=catalog.SEARCH_CHATS_LIMIT * 3,
            )
        except Exception as exc:  # a bad search never breaks the turn
            log.warning("assistant.search_chats_failed", error=type(exc).__name__)
            rows = []
        matches: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            cid = str(row["conversation_id"])
            if cid == self.ctx.input.conversation_id or cid in seen:
                continue
            seen.add(cid)
            snippet = str(row.get("snip") or "").replace("\x02", "").replace("\x03", "")
            matches.append(
                {
                    "conversation_id": cid,
                    "title": str(row.get("title") or ""),
                    "snippet": " ".join(snippet.split())[:200],
                    "link": f"/assistant/{cid}?m={row['id']}",
                }
            )
            if len(matches) == catalog.SEARCH_CHATS_LIMIT:
                break
        hint = (
            "Cite a chat you use as a markdown link with its link."
            if matches
            else "No earlier chat matched. Say so plainly."
        )
        return {"matches": matches, "hint": hint}

    def plan(self, call: ToolCall, arguments: dict[str, Any], parent: int) -> None:
        """``update_plan``: the plan card, never a tool row. The model gets a
        short answer so its history stays valid (CHAT-FAIL-6)."""
        items = catalog.plan_items(arguments)
        if isinstance(items, str):
            payload: dict[str, Any] = {"ok": False, "error": f"Plan not updated: {items}."}
        else:
            self.ctx.state.plan = items
            value = {"runId": self.ctx.input.turn_id, "items": items}
            self.ctx.emit("plan", value)
            self.ctx.store.update_message(parent, meta={"plan": value})
            payload = {"ok": True, "result": {"steps": len(items)}}
        mid = self.ctx.store.add_message(
            self.ctx.input.conversation_id,
            "tool",
            json.dumps(payload),
            parent_id=self.ctx.state.leaf_id,
            turn_id=self.ctx.input.turn_id,
            tool_call_id=call.id,
            tool_name=call.name,
        )
        self.ctx.state.leaf_id = mid
        self.ctx.state.open_calls.pop(call.id, None)
