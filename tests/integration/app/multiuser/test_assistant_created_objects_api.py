"""Created by assistant through the API (CHAT-TOOL-10): an object a chat
created names that chat for its owner only, and a chat in Recently deleted
is no longer linked. Scripted model, fake bridge, no network."""

from __future__ import annotations

import pytest

from stonks.assistant.fake import FakeChatModel
from tests.integration.app.multiuser.test_assistant_chat_api import _chat
from tests.integration.app.multiuser.test_assistant_tool_rows_api import _alert_turn
from tests.unit.assistant.chat_support import FakeBridge


@pytest.fixture
def model(app, tmp_path) -> FakeChatModel:
    services = app.state.services
    cfg = services.context.settings.assistant
    cfg.base_url = "http://model.local/v1"
    cfg.auto_titles = False
    cfg.attachments.dir = tmp_path / "attachments"
    fake = FakeChatModel()
    bridge = FakeBridge()
    services.assistant.model_factory = lambda c: fake
    services.assistant.bridge_factory = lambda a, p: bridge
    return fake


CREATED = "/api/assistant/created-objects"


def test_an_alert_made_in_a_chat_links_back_for_its_owner_only(app, client, people, model):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    cid, _tid = _alert_turn(app, client, alice, model)
    resp = client.get(CREATED, params={"kind": "price_alert"}, headers=alice)
    assert resp.status_code == 200, resp.text
    assert [(r["objectId"], r["conversationId"]) for r in resp.json()] == [("alr_1", cid)]
    assert client.get(CREATED, params={"kind": "price_alert"}, headers=bob).json() == []
    assert client.get(CREATED, params={"kind": "job"}, headers=alice).json() == []


def test_a_deleted_chat_is_no_longer_linked(app, client, people, model):
    alice = people["alice"]["headers"]
    cid, _tid = _alert_turn(app, client, alice, model)
    assert client.delete(f"/api/assistant/conversations/{cid}", headers=alice).status_code in (
        200,
        204,
    )
    assert client.get(CREATED, params={"kind": "price_alert"}, headers=alice).json() == []


@pytest.mark.parametrize("kind", ["alerts", "", "PRICE_ALERT"])
def test_an_unknown_kind_is_refused(client, people, kind):
    alice = people["alice"]["headers"]
    assert client.get(CREATED, params={"kind": kind}, headers=alice).status_code == 422


def test_a_fresh_chat_has_created_nothing(client, people, model):
    alice = people["alice"]["headers"]
    _chat(client, alice)
    assert client.get(CREATED, params={"kind": "strategy_draft"}, headers=alice).json() == []
