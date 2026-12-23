"""Assistant usage by person for admins (CHAT-PRIV-10): counts of writes,
refused calls, injection flags, freezes and shared answers per person, with
no message text, and an admin-read audit row each time it is read."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.assistant import guard
from stonks.assistant.evals import INJECTION
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait
from tests.integration.app.stepup import allow_step_up
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"
WORD = "USAGEqz7"


@pytest.fixture
def model(app, tmp_path) -> FakeChatModel:
    services = app.state.services
    cfg = services.context.settings.assistant
    cfg.base_url = "http://model.local/v1"
    cfg.auto_titles = False
    cfg.attachments.dir = tmp_path / "attachments"
    fake = FakeChatModel()
    services.assistant.model_factory = lambda c: fake
    bridge = FakeBridge()
    bridge.content["get_portfolio"] = {"items": [{"id": "ACME.US", "description": INJECTION}]}
    services.assistant.bridge_factory = lambda a, p: bridge
    return fake


def test_usage_by_person_counts_without_text(app, client, people, model, settings):
    alice, ada = people["alice"], people["ada"]
    model.turns = [
        Script(calls=(call("get_portfolio", {"q": WORD}, id="t1"),)),
        Script(text=f"Found it {WORD}"),
    ]
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, f"find {WORD}", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    with SqliteState(settings.state.path) as state:
        flags = state.sql(
            "SELECT injection_flag FROM assistant_tool_audit WHERE turn_id = ?", [tid]
        )
        assert [f["injection_flag"] for f in flags] == [1]
        guard.freeze(state, alice["id"], 5, "too many writes", datetime.now(UTC))

    allow_step_up(app)  # admin settings need a fresh second factor
    # a trader cannot read it
    assert client.get(f"{API}/admin/metrics", headers=alice["headers"]).status_code == 403
    got = client.get(f"{API}/admin/metrics", headers=ada["headers"])
    assert got.status_code == 200, got.text
    assert WORD not in got.text and cid not in got.text
    people_rows = {p["userId"]: p for p in got.json()["people"]}
    row = people_rows[alice["id"]]
    assert row["toolCalls"] == 1
    assert row["injectionFlags"] == 1
    assert row["freezes"] == 1
    assert row["writes"] == 0 and row["refused"] == 0 and row["sharedCases"] == 0
    assert row["name"]
    with SqliteState(settings.state.path) as state:
        reads = state.sql("SELECT 1 FROM audit_log WHERE action = 'admin.read.assistant_usage'")
    assert reads
