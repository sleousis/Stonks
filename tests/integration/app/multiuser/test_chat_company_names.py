"""The figure check of a chat turn knows the companies of the lake by name
(CHAT-GRND-1, CHAT-GRND-2): a tool result that only holds codes still ties a
figure to the company the answer names."""

from __future__ import annotations

import time
from typing import Any

from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.tools import Progress, ToolOutcome
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant/conversations"


class CodesOnly(FakeBridge):
    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        rows = [
            {"ticker": "ZZA.US", "volatility": 0.244},
            {"ticker": "ZZB.US", "volatility": 0.219},
        ]
        return ToolOutcome(ok=True, content={"series": rows})


def test_the_lake_tells_the_check_who_a_company_is(app, client, people):
    services = app.state.services
    with services.context.lake() as lake:
        lake.con.execute(
            "INSERT INTO instruments (id, name, asset_class) VALUES"
            " ('ZZA.US', 'Alpha Arcs Inc', 'equity'), ('ZZB.US', 'Beta Boats plc', 'equity')"
        )
    services.context.settings.assistant.base_url = "http://model.local/v1"
    services.context.settings.assistant.auto_titles = False
    model = FakeChatModel()
    model.turns = [
        Script(calls=(call("get_portfolio"),)),
        Script(text="The volatility of Alpha Arcs is 21.9%, that of Beta Boats 21.9%."),
    ]
    services.assistant.model_factory = lambda cfg: model
    services.assistant.bridge_factory = lambda app, principal: CodesOnly()

    headers = people["alice"]["headers"]
    cid = client.post(API, json={}, headers=headers).json()["id"]
    sent = client.post(
        f"{API}/{cid}/messages",
        json={"clientMessageId": "c-00000001", "text": "Which one is calmer?"},
        headers=headers,
    )
    assert sent.status_code == 202, sent.text
    turn_id = sent.json()["turn"]["id"]
    chat = services.assistant_chat
    end = time.monotonic() + 20
    while chat.store.turn(turn_id).status == "running" or chat.runtime.is_running(turn_id):
        assert time.monotonic() < end, "the turn still runs"
        time.sleep(0.02)

    detail = client.get(f"{API}/{cid}", headers=headers).json()
    alpha, beta = detail["messages"][-1]["meta"]["grounding"]["figures"]
    assert (alpha["status"], alpha["mismatch"]["on"]) == ("unverified", "ticker")
    assert (beta["status"], beta["source"]["ticker"]) == ("verified", "ZZB.US")
