"""Each order draft of a chat is its own: Stonks makes the draft's retry key,
the model neither sees nor sets it (CHAT-SAFE-4)."""

from __future__ import annotations

import json
import re
from typing import Any

from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.tools import Progress, ToolInfo, ToolOutcome

from .chat_support import FakeBridge, harness, run

#: draft_order as the MCP server describes it: retry_key is required.
DRAFT = {
    "type": "object",
    "properties": {
        "ticker": {"type": "string"},
        "side": {"type": "string"},
        "quantity": {"type": "number"},
        "retry_key": {"type": "string", "pattern": r"^[A-Za-z0-9_.:\-]{1,120}$"},
    },
    "required": ["ticker", "side", "quantity", "retry_key"],
}
SEARCH = {"type": "object", "properties": {"q": {"type": "string"}}}


class DraftBridge(FakeBridge):
    async def tools(self) -> list[ToolInfo]:
        return [
            ToolInfo("search_instruments", "find", SEARCH, True, False, False),
            ToolInfo("draft_order", "suggest an order", DRAFT, False, False, False),
        ]

    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        self.calls.append((name, dict(arguments)))
        if name == "search_instruments":
            return ToolOutcome(ok=True, content={"items": [{"id": "AAA.US"}, {"id": "BBB.US"}]})
        return ToolOutcome(ok=True, content={"id": f"od_{len(self.calls)}", "status": "pending"})


def _order(ticker: str, *, id: str = "call_0", **extra: Any):
    return call("draft_order", {"ticker": ticker, "side": "buy", "quantity": 1, **extra}, id=id)


def _search():
    return Script(calls=(call("search_instruments", {"q": "a"}, id="call_0"),))


def _turn(h, cid: str, text: str = "Buy one share", **kw: Any) -> str:
    async def go() -> str:
        async with h.runtime.serve():
            tid, _ = h.start(cid, text, **kw)
            await h.runtime.wait(tid)
        return tid

    return run(go)


def _keys(h) -> list[str]:
    return [a["retry_key"] for n, a in h.bridge.calls if n == "draft_order"]


def test_the_model_never_sees_the_retry_key(tmp_path):
    model = FakeChatModel([Script(text="Hello.")])
    h = harness(tmp_path, model, bridge=DraftBridge())
    _turn(h, h.conversation())
    spec = next(s for s in model.requests[0][1] if s.name == "draft_order")
    assert "retry_key" not in json.dumps(spec.parameters)
    assert spec.parameters["required"] == ["ticker", "side", "quantity"]


def test_every_draft_gets_its_own_key_whatever_the_model_sends(tmp_path):
    """The model repeats its key, and the server numbers calls from zero in
    every answer, so neither may decide which draft is meant."""
    model = FakeChatModel(
        [
            _search(),
            Script(calls=(_order("AAA.US", retry_key="draft-1"),)),
            Script(calls=(_order("BBB.US", retry_key="draft-1"),)),
            Script(text="Drafted."),
            Script(calls=(_order("AAA.US", retry_key="draft-1"),)),
            Script(text="Drafted."),
        ]
    )
    h = harness(tmp_path, model, bridge=DraftBridge())
    cid = h.conversation()
    _turn(h, cid)
    _turn(h, cid)
    keys = _keys(h)
    assert len(keys) == 3 and len(set(keys)) == 3 and "draft-1" not in keys
    assert all(re.fullmatch(r"[A-Za-z0-9_.:\-]{1,120}", k) for k in keys)


def test_a_draft_without_a_key_still_runs(tmp_path):
    model = FakeChatModel([_search(), Script(calls=(_order("AAA.US"),)), Script(text="Drafted.")])
    h = harness(tmp_path, model, bridge=DraftBridge())
    _turn(h, h.conversation())
    assert len(_keys(h)) == 1


def test_a_confirmed_draft_keeps_the_server_key(tmp_path):
    """A card made before a restart or an update may still hold a key the
    model wrote. The confirmed call runs with Stonks's own key."""
    model = FakeChatModel(
        [
            _search(),
            Script(calls=(_order("AAA.US", retry_key="draft-1"),)),
            Script(text="Drafted."),
        ]
    )
    h = harness(tmp_path, model, bridge=DraftBridge())
    cid = h.conversation()
    h.store.update(cid, mode="ask")
    _turn(h, cid)
    assert _keys(h) == []
    conv = h.store.conversation(cid)
    assert conv is not None
    resume = {
        "toolCallId": "call_0",
        "tool": "draft_order",
        "kind": "confirm",
        "decision": "accept",
        "arguments": {"ticker": "AAA.US", "side": "buy", "quantity": 1, "retry_key": "draft-1"},
    }
    _turn(h, cid, "yes", extra={"resume": resume})
    keys = _keys(h)
    assert len(keys) == 1 and keys != ["draft-1"]
