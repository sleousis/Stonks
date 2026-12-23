"""The assistant's metric review (CHAT-OBS-17, CHAT-OBS-16): no engagement
figure is shown as a target, and every usage figure comes with the
thumbs-down rate and the share of unverified numbers, read from real turns.
Scripted model, no network."""

from __future__ import annotations

import pytest

from stonks.app.assistant_views import AssistantMetricsView, MetricsRowView, PersonUsageView
from stonks.assistant.fake import FakeChatModel, Script
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait
from tests.integration.app.stepup import allow_step_up
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"


@pytest.fixture
def admin_headers(app, people) -> dict[str, str]:
    allow_step_up(app)  # admin settings need a fresh second factor
    return people["ada"]["headers"]


@pytest.fixture
def model(app) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = "http://model.local/v1"
    services.context.settings.assistant.auto_titles = False
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


#: Engagement figures that must never be a target of the review (Goodhart).
ENGAGEMENT = ("per_user", "session", "return", "retention", "active", "streak", "daily")


def test_the_review_has_no_engagement_figure_and_pairs_usage_with_quality():
    fields = set(MetricsRowView.model_fields)
    assert not [f for f in fields if any(word in f for word in ENGAGEMENT)]
    assert {"turns", "thumbs_down_rate", "unverified_share"} <= fields
    # beside the rows only the admin's per-person safety counts (CHAT-PRIV-10)
    assert set(AssistantMetricsView.model_fields) == {"rows", "people"}
    person = set(PersonUsageView.model_fields)
    assert not [f for f in person if any(word in f for word in ENGAGEMENT)]


def test_each_row_carries_usage_thumbs_down_and_unverified_share(
    app, client, people, model, admin_headers
):
    alice = people["alice"]["headers"]
    # 4321 came from no tool: one of the answer's figures is unverified
    model.turns = [Script(text="You hold 4321 shares.")]
    cid = _chat(client, alice)
    tid = _send(client, alice, cid, "what do I hold", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    answer = client.get(f"{API}/conversations/{cid}", headers=alice).json()["messages"][-1]
    rated = client.put(
        f"{API}/messages/{answer['id']}/feedback", json={"rating": "down"}, headers=alice
    )
    assert rated.status_code == 200, rated.text
    rows = client.get(f"{API}/admin/metrics", headers=admin_headers).json()["rows"]
    assert len(rows) == 1
    row = rows[0]
    assert row["turns"] == 1
    assert row["thumbsDownRate"] == 1.0
    assert row["unverifiedShare"] == 1.0
