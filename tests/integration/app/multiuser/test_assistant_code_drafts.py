"""The assistant writes a Python strategy draft (REQ-STRAT-CODE-9): an
admin turns code strategies on in the console with no restart, the
scripted model reads the Studio capabilities, the code draft waits for the
person, and its test runs in the sandbox. Real REST routes and MCP tools,
a scripted model, no model server."""

from __future__ import annotations

import sys

import pytest

from stonks.app.studio import USER_MODULE_PREFIX
from stonks.assistant.fake import Script, call
from stonks.sandbox.strategy import SandboxedStrategy
from tests.integration.app.multiuser.test_assistant_api import (
    _conversation,
    _events,
    _say,
    model,  # noqa: F401 (fixture)
)
from tests.integration.app.stepup import allow_step_up
from tests.integration.app.test_studio import GOOD_CODE

KEY = "api.allow_code_strategies"


@pytest.fixture(autouse=True)
def _forget_user_modules():
    yield
    for name in [m for m in sys.modules if m.startswith(USER_MODULE_PREFIX)]:
        del sys.modules[name]


def _switch_on(app, client, people) -> None:
    allow_step_up(app)
    resp = client.put(
        f"/api/settings/system/{KEY}",
        json={"value": True, "reason": "owner approved sandboxed code strategies"},
        headers=people["ada"]["headers"],
    )
    assert resp.status_code == 200, resp.text


def test_a_trader_cannot_turn_code_strategies_on(app, client, people):
    allow_step_up(app)
    resp = client.put(
        f"/api/settings/system/{KEY}",
        json={"value": True, "reason": "mine"},
        headers=people["alice"]["headers"],
    )
    assert resp.status_code == 403
    caps = client.get("/api/studio/capabilities", headers=people["alice"]["headers"]).json()
    assert caps["code_strategies"] is False


def test_the_assistant_writes_a_code_draft_the_person_confirms(app, client, people, model):  # noqa: F811
    alice = people["alice"]["headers"]
    caps = client.get("/api/studio/capabilities", headers=alice).json()
    assert caps["code_strategies"] is False
    _switch_on(app, client, people)
    caps = client.get("/api/studio/capabilities", headers=alice).json()
    assert caps["code_strategies"] is True

    args = {"name": "Always up", "kind": "code", "source_code": GOOD_CODE, "spec": {"edge": 0.02}}
    model.turns = [
        Script(calls=(call("enable_tool_category", {"category": "studio"}),)),
        Script(calls=(call("get_studio_capabilities"),)),
        Script(calls=(call("create_draft", args),)),
        Script(text="Please check the code."),
    ]
    cid = _conversation(client, alice)
    events = _say(client, alice, cid, "write me a python strategy that always buys")
    seen = [e["data"] for e in events if e["kind"] == "tool_result"]
    assert any(
        r["ok"] and isinstance(r["result"], dict) and r["result"].get("code_strategies") is True
        for r in seen
    )
    confirm = next(e for e in events if e["kind"] == "confirm_required")["data"]
    assert confirm["tool"] == "create_draft"
    assert confirm["arguments"]["source_code"] == GOOD_CODE
    # nothing is saved until the person confirms
    assert client.get("/api/studio/drafts", headers=alice).json()["total"] == 0

    model.turns = [Script(text="Saved.")]
    resp = client.post(
        f"/api/assistant/conversations/{cid}/actions/{confirm['action_id']}",
        json={"approve": True},
        headers=alice,
    )
    assert resp.status_code == 200, resp.text
    made = next(e for e in _events(resp.text) if e["kind"] == "tool_result")["data"]
    assert made["ok"] is True, made
    draft = made["result"]
    assert draft["kind"] == "code"
    listed = client.get("/api/studio/drafts", headers=alice).json()["items"]
    assert [d["id"] for d in listed] == [draft["id"]]

    # the draft's test runs at once, in the sandbox
    model.turns = [
        Script(calls=(call("validate_draft", {"draft_id": draft["id"]}),)),
        Script(text="It passed."),
    ]
    events = _say(client, alice, cid, "test it")
    assert not any(e["kind"] == "confirm_required" for e in events)
    checked = next(e for e in events if e["kind"] == "tool_result")["data"]
    assert checked["ok"] is True, checked
    assert checked["result"]["valid"] is True, checked["result"]
    module = next(m for n, m in sys.modules.items() if n.startswith(f"{USER_MODULE_PREFIX}."))
    assert issubclass(module.AlwaysUp, SandboxedStrategy)
    assert "estimate_return" not in vars(module)  # the model's code never ran in the server


def test_a_rejected_code_draft_is_never_saved(app, client, people, model):  # noqa: F811
    alice = people["alice"]["headers"]
    _switch_on(app, client, people)
    args = {"name": "x", "kind": "code", "source_code": GOOD_CODE}
    model.turns = [
        Script(calls=(call("enable_tool_category", {"category": "studio"}),)),
        Script(calls=(call("create_draft", args),)),
        Script(text="ok"),
    ]
    cid = _conversation(client, alice)
    events = _say(client, alice, cid, "python please")
    confirm = next(e for e in events if e["kind"] == "confirm_required")["data"]
    model.turns = [Script(text="Not saved.")]
    resp = client.post(
        f"/api/assistant/conversations/{cid}/actions/{confirm['action_id']}",
        json={"approve": False},
        headers=alice,
    )
    assert resp.status_code == 200, resp.text
    assert client.get("/api/studio/drafts", headers=alice).json()["total"] == 0
