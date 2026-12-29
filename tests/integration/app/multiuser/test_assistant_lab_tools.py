"""A chat with the lab category on really offers the lab's write tools
through the real in-process MCP bridge (2026-12-12, cnv_a556: the model was
told start_research was "not available in this chat"). A scripted model:
no network."""

from __future__ import annotations

import json
import time
from typing import Any

import pytest

from stonks.assistant.fake import FakeChatModel, Script, call

BASE_URL = "http://model.local/v1"
API = "/api/assistant/conversations"


@pytest.fixture
def model(app) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = BASE_URL
    services.context.settings.assistant.auto_titles = False
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    return fake  # the default bridge: the real MCP tools over the in-process API


def _wait(app, turn_id: str, timeout: float = 20.0) -> None:
    chat = app.state.services.assistant_chat
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        turn = chat.store.turn(turn_id)
        if turn is not None and turn.status != "running" and not chat.runtime.is_running(turn_id):
            return
        time.sleep(0.02)
    raise AssertionError(f"turn {turn_id} still running")


def _turn(
    client, app, headers, model, scripts: list[Script], text: str = "go", **patch: Any
) -> dict[str, Any]:
    cid = client.post(API, json={}, headers=headers).json()["id"]
    if patch:
        resp = client.patch(f"{API}/{cid}", json=patch, headers=headers)
        assert resp.status_code == 200, resp.text
    model.turns = scripts
    sent = client.post(
        f"{API}/{cid}/messages",
        json={"clientMessageId": "c-00000001", "text": text},
        headers=headers,
    )
    assert sent.status_code == 202, sent.text
    _wait(app, sent.json()["turn"]["id"])
    return client.get(f"{API}/{cid}", headers=headers).json()


def _tool_rows(detail: dict[str, Any]) -> dict[str, str]:
    return {m["toolName"]: m["content"] for m in detail["messages"] if m["role"] == "tool"}


def test_lab_on_offers_start_research(app, client, people, model):
    alice = people["alice"]["headers"]
    detail = _turn(
        client,
        app,
        alice,
        model,
        [
            Script(calls=(call("start_research", {"goal": "x"}),)),
            Script(text="done"),
        ],
        toolCategories=["lab"],
        mode="auto",
    )
    rows = _tool_rows(detail)
    assert "not available in this chat" not in rows["start_research"], rows
    offered = model.requests[0][1]
    assert "start_research" in offered and "run_lab" in offered


def _send(client, app, headers, cid: str, text: str, n: int) -> str:
    sent = client.post(
        f"{API}/{cid}/messages",
        json={"clientMessageId": f"c-0000000{n}", "text": text},
        headers=headers,
    )
    assert sent.status_code == 202, sent.text
    tid = sent.json()["turn"]["id"]
    _wait(app, tid)
    return tid


def test_the_cnv_a556_sequence_offers_start_research(app, client, people, model):
    """The live chat's order of events: studio turned on by the model, a
    draft that waits for a confirm card (Ask before any change is on),
    find_tools by the tool's own name, then the person turns every category
    on in the sheet and the model calls start_research."""
    ada = people["ada"]["headers"]
    cid = client.post(API, json={}, headers=ada).json()["id"]
    client.patch(f"{API}/{cid}", json={"mode": "ask"}, headers=ada)
    model.turns = [
        Script(calls=(call("enable_tool_category", {"category": "studio"}, id="e1"),)),
        Script(calls=(call("create_draft", {"kind": "rule", "name": "x", "spec": {}}, id="d1"),)),
        Script(text="Made it."),
    ]
    tid = _send(client, app, ada, cid, "make a draft", 1)
    detail = client.get(f"{API}/{cid}", headers=ada).json()
    card = detail["pendingInterrupt"]
    assert card is not None and card["toolCallId"] == "d1"
    resp = client.post(
        f"/api/assistant/turns/{tid}/resume",
        json={"interruptId": card["id"], "decision": "confirm"},
        headers=ada,
    )
    _wait(app, resp.json()["turn"]["id"])
    model.turns = [
        Script(calls=(call("find_tools", {"query": "start_research"}, id="f1"),)),
        Script(text="Turn lab on."),
    ]
    _send(client, app, ada, cid, "is it running", 2)
    every = ["alerts", "lab", "market", "portfolio", "risk", "studio"]
    for i in range(1, len(every) + 1):
        client.patch(f"{API}/{cid}", json={"toolCategories": every[:i]}, headers=ada)
    model.turns = [
        Script(calls=(call("list_tool_categories", {}, id="l1"),)),
        Script(
            calls=(
                call(
                    "start_research",
                    {"budget": 50, "goal": "maximize_sharpe", "strategy_draft_id": "draft_x"},
                    id="s1",
                ),
            )
        ),
        Script(text="ok"),
    ]
    _send(client, app, ada, cid, "I enabled", 3)
    detail = client.get(f"{API}/{cid}", headers=ada).json()
    rows = {m["toolCallId"]: m["content"] for m in detail["messages"] if m["role"] == "tool"}
    found = json.loads(rows["f1"])["result"]["matches"]
    assert [m["tool"] for m in found] == ["start_research"]
    assert found[0]["category"] == "lab" and found[0]["category_on"] is False
    # offered now; the model's guessed arguments are refused before any card
    start = json.loads(rows["s1"])
    assert start["ok"] is False and "unknown arguments budget, strategy_draft_id" in start["error"]
    assert detail["pendingInterrupt"] is None
