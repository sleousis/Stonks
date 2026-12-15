"""Chat screen states on the server (CHAT-STATE-2, 4 and 5): first-use
starters with no data, Refresh figures asks again with current data, and a
long history loads in pages from the newest message."""

from __future__ import annotations

import pytest

from stonks.assistant.fake import FakeChatModel, Script
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"
CHATS = f"{API}/conversations"
#: Starter ids that read the person's own account data.
ACCOUNT_IDS = {"halt", "alert", "portfolio", "coverage", "strategies", "halts"}


@pytest.fixture
def model(app) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = "http://model.local/v1"
    services.context.settings.assistant.auto_titles = False
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


def test_a_viewer_with_no_data_gets_starters_that_need_none(client, people, model):
    """CHAT-STATE-2: four reads, none about the person's own account."""
    items = client.get(f"{API}/starters", headers=people["vic"]["headers"]).json()
    assert len(items) == 4
    assert not {s["id"] for s in items} & ACCOUNT_IDS
    assert not any("approv" in s["text"].lower() for s in items)


def test_refresh_figures_asks_again_with_current_data(app, client, people, model):
    """CHAT-STATE-4: the same question runs again, told to read every figure anew."""
    alice = people["alice"]["headers"]
    model.turns = [Script(text="AAPL closed at 190."), Script(text="AAPL closed at 195.")]
    cid = _chat(client, alice)
    first = _send(client, alice, cid, "Where did AAPL close?", "c-00000001").json()
    _wait(app, first["turn"]["id"])
    again = client.post(f"{API}/turns/{first['turn']['id']}/refresh", headers=alice)
    assert again.status_code == 202, again.text
    _wait(app, again.json()["turn"]["id"])
    sent = " ".join(m.content for m in model.requests[-1][0])
    assert "Where did AAPL close?" in sent
    assert "Read every figure again with tools" in sent
    detail = client.get(f"{CHATS}/{cid}", headers=alice).json()
    assert detail["messages"][-1]["content"] == "AAPL closed at 195."
    # Someone else cannot refresh it.
    other = client.post(
        f"{API}/turns/{first['turn']['id']}/refresh", headers=people["bob"]["headers"]
    )
    assert other.status_code == 404


def test_a_long_history_loads_in_pages_from_the_newest(app, client, people, model):
    """CHAT-STATE-5: the newest page first, then the one before, until none is left."""
    alice = people["alice"]["headers"]
    model.turns = [Script(text=f"a{i}") for i in range(3)]
    cid = _chat(client, alice)
    for i in range(3):
        sent = _send(client, alice, cid, f"q{i}", f"c-0000001{i}").json()
        _wait(app, sent["turn"]["id"])
    newest = client.get(f"{CHATS}/{cid}", params={"limit": 2}, headers=alice).json()
    assert [m["content"] for m in newest["messages"]] == ["q2", "a2"]
    assert newest["hasMore"] is True
    older = client.get(
        f"{CHATS}/{cid}",
        params={"limit": 2, "before_id": newest["messages"][0]["id"]},
        headers=alice,
    ).json()
    assert [m["content"] for m in older["messages"]] == ["q1", "a1"]
    assert older["hasMore"] is True
    oldest = client.get(
        f"{CHATS}/{cid}",
        params={"limit": 2, "before_id": older["messages"][0]["id"]},
        headers=alice,
    ).json()
    assert [m["content"] for m in oldest["messages"]] == ["q0", "a0"]
    assert oldest["hasMore"] is False
