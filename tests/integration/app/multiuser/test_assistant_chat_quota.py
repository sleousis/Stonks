"""Every way to ask the assistant counts against the daily message allowance
(REQ-ACCT-SIGNUP-27, platform review 118)."""

from __future__ import annotations

from threading import Event
from typing import Any

import pytest

from stonks.assistant.fake import Script
from tests.integration.app.multiuser.test_assistant_chat_api import (
    API,
    _chat,
    _idle,
    _send,
    _wait,
    model,  # noqa: F401 - the fixture
)

KIND = "assistant_messages_per_day"


@pytest.fixture
def allow(app):
    """Set the allowance of everybody, as an admin does in System settings."""

    def set_to(limit: int | None) -> None:
        app.state.services.context.settings.accounts.quotas.assistant_messages_per_day = limit

    return set_to


def _used(app, owner_id: str) -> int:
    return next(q.used for q in app.state.services.quotas.usage(owner_id) if q.kind == KIND)


def _refused(resp: Any) -> None:
    assert resp.status_code == 429, resp.text
    assert resp.json()["code"] == "quota_exceeded"
    assert int(resp.headers["Retry-After"]) > 0


def test_messages_count_until_the_allowance_is_used(app, client, people, model, allow):  # noqa: F811
    alice = people["alice"]
    allow(2)
    model.turns = [Script(text="one"), Script(text="two")]
    cid = _chat(client, alice["headers"])
    for n in (1, 2):
        sent = _send(client, alice["headers"], cid, f"q{n}", f"c-0000000{n}")
        assert sent.status_code == 202, sent.text
        _wait(app, sent.json()["turn"]["id"])
        # a repeated POST finds the stored message and costs nothing
        assert _send(client, alice["headers"], cid, f"q{n}", f"c-0000000{n}").status_code == 202
    assert _used(app, alice["id"]) == 2
    _refused(_send(client, alice["headers"], cid, "q3", "c-00000003"))
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    assert [m["content"] for m in detail["messages"]] == ["q1", "one", "q2", "two"]
    # one person's allowance is nobody else's
    bob = people["bob"]
    model.turns = [Script(text="hello Bob")]
    other = _send(client, bob["headers"], _chat(client, bob["headers"]), "hi", "c-00000009")
    assert other.status_code == 202, other.text


def test_a_refused_message_costs_nothing(app, client, people, model, allow):  # noqa: F811
    alice = people["alice"]
    allow(5)
    cid = _chat(client, alice["headers"])
    assert _send(client, alice["headers"], cid, "  ", "c-00000001").status_code == 422
    assert _used(app, alice["id"]) == 0


def test_a_new_version_of_an_answer_counts_too(app, client, people, model, allow):  # noqa: F811
    alice = people["alice"]
    allow(3)
    model.turns = [Script(text="one"), Script(text="again"), Script(text="retried")]
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "q", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    detail = client.get(f"{API}/{cid}", headers=alice["headers"]).json()
    answer = detail["messages"][-1]["id"]
    regenerate = f"/api/assistant/messages/{answer}/regenerate"
    version = {"clientMessageId": "c-00000003"}
    again = client.post(regenerate, json=version, headers=alice["headers"])
    assert again.status_code == 202, again.text
    _wait(app, again.json()["turn"]["id"])
    retry = {"clientMessageId": "c-00000002"}
    retried = client.post(f"/api/assistant/turns/{tid}/retry", json=retry, headers=alice["headers"])
    assert retried.status_code == 202, retried.text
    _wait(app, retried.json()["turn"]["id"])
    assert _used(app, alice["id"]) == 3
    _refused(client.post(regenerate, json=version, headers=alice["headers"]))
    for step in ("retry", "refresh", "continue", "keep-going"):
        path = f"/api/assistant/turns/{tid}/{step}"
        _refused(
            client.post(path, json=retry if step == "retry" else None, headers=alice["headers"])
        )
    _refused(client.post(f"{API}/{cid}/btw", json={"text": "and?"}, headers=alice["headers"]))
    assert _used(app, alice["id"]) == 3


def test_a_queued_message_counts_once_and_comes_back_when_taken_back(
    app,
    client,
    people,
    model,  # noqa: F811
    allow,
):
    alice = people["alice"]
    allow(3)
    answer = Event()
    model.turns = [Script(text="first", gate=answer), Script(text="second")]
    cid = _chat(client, alice["headers"])
    first = _send(client, alice["headers"], cid, "one", "c-00000001").json()
    item = _send(client, alice["headers"], cid, "two", "c-00000002").json()["queueItem"]
    assert _send(client, alice["headers"], cid, "three", "c-00000003").status_code == 202
    _refused(_send(client, alice["headers"], cid, "four", "c-00000004"))
    _refused(_send(client, alice["headers"], cid, "now", "c-00000005", deliver="steer"))
    assert _used(app, alice["id"]) == 3
    removed = client.delete(f"{API}/{cid}/queue/{item['id']}", headers=alice["headers"])
    assert removed.status_code in (200, 204), removed.text
    assert _used(app, alice["id"]) == 2
    back = client.post(f"{API}/{cid}/queue/return", headers=alice["headers"])
    assert back.status_code == 200 and [i["text"] for i in back.json()] == ["three"]
    assert _used(app, alice["id"]) == 1
    assert _send(client, alice["headers"], cid, "three!", "c-00000006").status_code == 202
    answer.set()
    _wait(app, first["turn"]["id"])
    _idle(app, alice["id"])
    assert _used(app, alice["id"]) == 2  # starting a queued message adds nothing
