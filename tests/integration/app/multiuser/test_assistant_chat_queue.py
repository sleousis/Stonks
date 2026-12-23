"""The chat's queue, edits and branches on the server (CHAT-QUEUE-8, 10, 11,
12 and 14): the model sees only the shown branch, a branch copies into a new
chat that links back, the queue lives on the server, writes from an earlier
version are never run again and are said to stand, and a message sent while
another chat answers waits here instead of failing. A scripted model and a
fake tool bridge: no network."""

from __future__ import annotations

from threading import Event

import pytest

from stonks.assistant.fake import FakeChatModel, Script, call
from tests.integration.app.multiuser.test_assistant_chat_api import (
    API,
    BASE_URL,
    _chat,
    _idle,
    _send,
    _wait,
)
from tests.unit.assistant.chat_support import FakeBridge


@pytest.fixture
def bridge() -> FakeBridge:
    return FakeBridge()


@pytest.fixture
def model(app, bridge) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = BASE_URL
    services.context.settings.assistant.auto_titles = False
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: bridge
    return fake


def _texts(request) -> list[str]:
    messages, _tools, _max = request
    return [m.content for m in messages if m.role in ("user", "assistant")]


def test_chat_queue_8_every_message_has_a_parent_and_the_model_sees_one_branch(
    app, client, people, model
):
    alice = people["alice"]["headers"]
    model.turns = [Script(text="answer one"), Script(text="answer two")]
    cid = _chat(client, alice)
    first = _send(client, alice, cid, "question", "c-00000001").json()
    _wait(app, first["turn"]["id"])
    edit = _send(
        client, alice, cid, "better question", "c-00000002", editOf=first["message"]["id"]
    ).json()
    _wait(app, edit["turn"]["id"])

    store = app.state.services.assistant_chat.store
    rows = store.all_messages(cid)
    by_id = {m.id: m for m in rows}
    one = next(m for m in rows if m.content == "answer one")
    two = next(m for m in rows if m.content == "answer two")
    assert by_id[one.parent_id].content == "question"
    assert by_id[two.parent_id].content == "better question"
    # the edit is a sibling of the message it replaced
    assert by_id[two.parent_id].parent_id == by_id[one.parent_id].parent_id

    sent = _texts(model.requests[-1])
    assert "better question" in sent
    assert "question" not in sent and "answer one" not in sent


def test_chat_queue_10_branch_in_new_chat_copies_the_path_and_links_back(
    app, client, people, model
):
    alice = people["alice"]["headers"]
    model.turns = [Script(text="first answer"), Script(text="second answer")]
    cid = _chat(client, alice, title="Source chat")
    one = _send(client, alice, cid, "first", "c-00000001").json()
    _wait(app, one["turn"]["id"])
    two = _send(client, alice, cid, "second", "c-00000002").json()
    _wait(app, two["turn"]["id"])
    detail = client.get(f"{API}/{cid}", headers=alice).json()
    first_answer = next(m for m in detail["messages"] if m["content"] == "first answer")

    made = client.post(f"/api/assistant/messages/{first_answer['id']}/branch-to-new", headers=alice)
    assert made.status_code == 201, made.text
    new = made.json()
    assert new["id"] != cid
    assert new["sourceConversationId"] == cid
    assert new["sourceMessageId"] == first_answer["id"]
    copied = client.get(f"{API}/{new['id']}", headers=alice).json()
    assert [m["content"] for m in copied["messages"]] == ["first", "first answer"]
    assert copied["sourceConversationId"] == cid
    # the source chat is left as it was
    again = client.get(f"{API}/{cid}", headers=alice).json()
    assert [m["content"] for m in again["messages"]] == [
        "first",
        "first answer",
        "second",
        "second answer",
    ]


def test_chat_queue_10_someone_else_cannot_branch_your_message(app, client, people, model):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    model.turns = [Script(text="mine")]
    cid = _chat(client, alice)
    sent = _send(client, alice, cid, "hello", "c-00000001").json()
    _wait(app, sent["turn"]["id"])
    resp = client.post(
        f"/api/assistant/messages/{sent['message']['id']}/branch-to-new", headers=bob
    )
    assert resp.status_code == 404


def test_chat_queue_11_the_queue_lives_on_the_server_and_is_never_sent_twice(
    app, client, people, model
):
    alice = people["alice"]
    headers = alice["headers"]
    gate = Event()
    model.turns = [Script(text="first", gate=gate), Script(text="second")]
    cid = _chat(client, headers)
    first = _send(client, headers, cid, "one", "c-00000001").json()
    queued = _send(client, headers, cid, "two", "c-00000002").json()["queueItem"]

    # a reload or a second device reads the same queue from the server
    for _ in range(2):
        detail = client.get(f"{API}/{cid}", headers=headers).json()
        assert [i["id"] for i in detail["queue"]["items"]] == [queued["id"]]
        assert detail["queue"]["items"][0]["clientMessageId"] == "c-00000002"

    # the same client id again (a retry after a lost reply) is the same row
    again = _send(client, headers, cid, "two", "c-00000002").json()
    assert again["queueItem"]["id"] == queued["id"]
    assert len(client.get(f"{API}/{cid}/queue", headers=headers).json()["items"]) == 1

    gate.set()
    _wait(app, first["turn"]["id"])
    _idle(app, alice["id"])
    detail = client.get(f"{API}/{cid}", headers=headers).json()
    assert [m["content"] for m in detail["messages"]] == ["one", "first", "two", "second"]
    # sent once it started: the stored message, never a second turn
    after = _send(client, headers, cid, "two", "c-00000002").json()
    assert after["message"]["content"] == "two"
    assert len(model.requests) == 2


def test_chat_queue_14_a_message_while_another_chat_answers_waits_with_a_link(
    app, client, people, model
):
    alice = people["alice"]
    headers = alice["headers"]
    gate = Event()
    model.turns = [Script(text="slow", gate=gate), Script(text="here")]
    other = _chat(client, headers, title="Other chat")
    running = _send(client, headers, other, "long question", "c-00000001").json()
    here = _chat(client, headers)

    resp = _send(client, headers, here, "meanwhile", "c-00000002")
    assert resp.status_code == 202, resp.text  # never the 409 of a second turn
    item = resp.json()["queueItem"]
    assert item["state"] == "waiting_other_chat"
    assert item["otherConversation"]["id"] == other
    assert item["otherConversation"]["title"] == "Other chat"

    gate.set()
    _wait(app, running["turn"]["id"])
    _idle(app, alice["id"])
    detail = client.get(f"{API}/{here}", headers=headers).json()
    assert [m["content"] for m in detail["messages"]] == ["meanwhile", "here"]


def test_chat_queue_12_an_edit_never_reruns_a_write_and_says_it_stands(
    app, client, people, model, bridge
):
    alice = people["alice"]["headers"]
    model.turns = [
        Script(calls=(call("create_price_alert", {"ticker": "UP.US", "above": 10}, id="w1"),)),
        Script(text="Alert set."),
        Script(text="Here is the price."),
    ]
    cid = _chat(client, alice)
    client.patch(f"{API}/{cid}", json={"toolCategories": ["alerts"]}, headers=alice)
    first = _send(client, alice, cid, "alert me on UP", "c-00000001").json()
    _wait(app, first["turn"]["id"])
    # a price alert waits on its preview card, so confirm it first
    card = client.get(f"{API}/{cid}", headers=alice).json()["pendingInterrupt"]
    assert card["toolCallId"] == "w1"
    resumed = client.post(
        f"/api/assistant/turns/{first['turn']['id']}/resume",
        json={"interruptId": card["id"], "decision": "confirm"},
        headers=alice,
    )
    assert resumed.status_code == 202, resumed.text
    _wait(app, resumed.json()["turn"]["id"])
    assert bridge.finished.count("create_price_alert") == 1

    edit = _send(
        client, alice, cid, "just the price of UP", "c-00000002", editOf=first["message"]["id"]
    ).json()
    _wait(app, edit["turn"]["id"])

    assert bridge.finished.count("create_price_alert") == 1  # never run again
    # the model is told what still stands, so it does not do it again
    system = [m.content for m in model.requests[-1][0] if m.role == "system"]
    assert any("still stand" in s and "UP" in s for s in system)
    detail = client.get(f"{API}/{cid}", headers=alice).json()
    answer = detail["messages"][-1]
    assert answer["content"] == "Here is the price."
    notices = answer["meta"].get("notices") or []
    assert {"kind": "standing_changes", "data": {"count": 1}} in notices

    # the earlier version still lists its write with its real status
    back = client.put(
        f"{API}/{cid}/active-version",
        json={"messageId": first["message"]["id"]},
        headers=alice,
    ).json()
    caller = next(m for m in back["messages"] if m.get("toolCalls"))
    assert caller["toolCalls"][0]["name"] == "create_price_alert"
    tool = next(m for m in back["messages"] if m["role"] == "tool")
    assert tool["toolCallId"] == "w1"


def test_chat_queue_12_a_plain_message_has_no_standing_notice(app, client, people, model):
    alice = people["alice"]["headers"]
    model.turns = [Script(text="hi")]
    cid = _chat(client, alice)
    sent = _send(client, alice, cid, "hello", "c-00000001").json()
    _wait(app, sent["turn"]["id"])
    detail = client.get(f"{API}/{cid}", headers=alice).json()
    assert not detail["messages"][-1]["meta"].get("notices")


def test_chat_queue_12_the_standing_notice_stays_beside_the_disclaimer(
    app, client, people, model, bridge
):
    alice = people["alice"]["headers"]
    model.turns = [
        Script(calls=(call("create_price_alert", {"ticker": "UP.US", "above": 10}, id="w1"),)),
        Script(text="Alert set."),
        Script(text="I would buy UP at this level."),
    ]
    cid = _chat(client, alice)
    client.patch(f"{API}/{cid}", json={"toolCategories": ["alerts"]}, headers=alice)
    first = _send(client, alice, cid, "alert me on UP", "c-00000001").json()
    _wait(app, first["turn"]["id"])
    card = client.get(f"{API}/{cid}", headers=alice).json()["pendingInterrupt"]
    resumed = client.post(
        f"/api/assistant/turns/{first['turn']['id']}/resume",
        json={"interruptId": card["id"], "decision": "confirm"},
        headers=alice,
    )
    _wait(app, resumed.json()["turn"]["id"])
    edit = _send(
        client, alice, cid, "should I buy UP?", "c-00000002", editOf=first["message"]["id"]
    ).json()
    _wait(app, edit["turn"]["id"])
    answer = client.get(f"{API}/{cid}", headers=alice).json()["messages"][-1]
    kinds = [n["kind"] for n in answer["meta"].get("notices") or []]
    assert "standing_changes" in kinds and "disclaimer" in kinds
