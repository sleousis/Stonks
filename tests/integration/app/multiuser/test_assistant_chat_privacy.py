"""Privacy and audit of the agentic chat (CHAT-PRIV-2, -3, -5, -6, -7, -12):
an admin never reads another person's chat, a purge leaves nothing but the
audit rows, no log line or trace carries chat content, retention follows
each person's choice, and exports mask IBANs. Scripted model, fake bridge."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
from structlog.testing import capture_logs

from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.logging import ScrubFilter, privacy_processors
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"
CANARY = "CANARYzq81"
API_KEY = "sk-canary-key-77xq"


@pytest.fixture
def model(app, tmp_path) -> FakeChatModel:
    services = app.state.services
    cfg = services.context.settings.assistant
    cfg.base_url = "http://model.local/v1"
    cfg.auto_titles = False
    cfg.attachments.dir = tmp_path / "attachments"
    fake = FakeChatModel()
    services.assistant.model_factory = lambda c: fake
    services.assistant.bridge_factory = lambda a, p: FakeBridge()
    return fake


def _upload(client, headers, name: str, data: bytes):
    made = client.post(
        f"{API}/attachments", files={"file": (name, data, "text/plain")}, headers=headers
    )
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _full_chat(app, client, headers, model, text: str) -> tuple[str, str, str]:
    """A chat with a tool call and an attachment: ``(chat, turn, file)``."""
    model.turns = [
        Script(calls=(call("get_portfolio", {"note": text}, id="t1"),)),
        Script(text=f"You hold 3 AAPL. {text}"),
    ]
    file_id = _upload(client, headers, "notes.txt", text.encode())
    cid = _chat(client, headers)
    sent = _send(client, headers, cid, text, "c-00000001", attachmentIds=[file_id])
    assert sent.status_code == 202, sent.text
    tid = sent.json()["turn"]["id"]
    _wait(app, tid)
    return cid, tid, file_id


# ---- CHAT-PRIV-2 ------------------------------------------------------------------------


def test_an_admin_gets_404_on_every_route_of_another_persons_chat(app, client, people, model):
    alice, ada = people["alice"]["headers"], people["ada"]["headers"]
    cid, tid, file_id = _full_chat(app, client, alice, model, f"my plan {CANARY}")
    detail = client.get(f"{API}/conversations/{cid}", headers=alice).json()
    first = detail["messages"][0]["id"]
    # a full result is kept only when the model saw a short one: keep one here
    store = app.state.services.assistant_chat.store
    store.save_tool_result("t1", cid, {"cash": 1000, "note": CANARY}, 10)
    # the event stream stays open for its owner: only the refusal is checked
    assert client.get(f"{API}/conversations/{cid}/events", headers=ada).status_code == 404
    for path in (
        f"/conversations/{cid}",
        f"/conversations/{cid}/branch-impact?from_message_id={first}",
        f"/conversations/{cid}/queue",
        f"/conversations/{cid}/export?format=md",
        f"/conversations/{cid}/export?format=json",
        f"/turns/{tid}/trace",
        "/tool-results/t1",
        f"/attachments/{file_id}/content",
    ):
        mine = client.get(f"{API}{path}", headers=alice)
        assert mine.status_code == 200, (path, mine.status_code)
        theirs = client.get(f"{API}{path}", headers=ada)
        assert theirs.status_code == 404, (path, theirs.status_code)
    # the admin's own lists, searches and export hold none of it
    for path in (
        "/conversations",
        f"/search?q={CANARY}",
        f"/prompt-history?q={CANARY}",
        "/admin/cases",
        "/admin/metrics",
    ):
        got = client.get(f"{API}{path}", headers=ada)
        assert got.status_code < 500, (path, got.status_code)
        assert CANARY not in got.text and cid not in got.text, path
    everything = client.get(f"{API}/export", headers=ada)
    assert everything.status_code == 200 and CANARY.encode() not in everything.content


# ---- CHAT-PRIV-3, CHAT-PRIV-6 --------------------------------------------------------------

#: Tables a purge leaves rows in on purpose: the audit, the tombstone and
#: the order draft (Approvals says Conversation deleted).
_KEPT = {"assistant_tool_audit", "assistant_purges", "order_drafts"}


def test_a_purge_leaves_only_the_audit_rows(app, client, people, model, settings):
    alice = people["alice"]["headers"]
    cid, tid, file_id = _full_chat(app, client, alice, model, "purge me")
    assert client.delete(f"{API}/conversations/{cid}", headers=alice).status_code == 204
    assert client.post(f"{API}/conversations/{cid}/purge", headers=alice).status_code == 204
    with SqliteState(settings.state.path) as state:
        tables = [
            r["name"]
            for r in state.sql("SELECT name FROM sqlite_master WHERE type = 'table'")
            if not str(r["name"]).startswith("sqlite_")
        ]
        left: dict[str, int] = {}
        for table in tables:
            cols = {c["name"] for c in state.sql(f"PRAGMA table_info('{table}')")}
            for col, value in (("conversation_id", cid), ("turn_id", tid)):
                if col in cols:
                    n = state.sql(f"SELECT COUNT(*) AS n FROM {table} WHERE {col} = ?", [value])
                    if n[0]["n"]:
                        left[table] = left.get(table, 0) + int(n[0]["n"])
        assert set(left) <= _KEPT, left
        audit = state.sql(
            "SELECT tool, status, arguments_sha256 FROM assistant_tool_audit WHERE turn_id = ?",
            [tid],
        )
        assert [(a["tool"], a["status"]) for a in audit] == [("get_portfolio", "done")]
        assert len(audit[0]["arguments_sha256"]) == 64
        assert not state.sql("SELECT 1 FROM assistant_attachments WHERE id = ?", [file_id])
        assert state.sql("SELECT 1 FROM assistant_purges WHERE conversation_id = ?", [cid])
    assert client.get(f"{API}/attachments/{file_id}/content", headers=alice).status_code == 404


# ---- CHAT-PRIV-5 ---------------------------------------------------------------------------


@pytest.fixture
def captured(caplog):
    caplog.set_level(logging.DEBUG)
    caplog.handler.addFilter(ScrubFilter())
    with capture_logs(processors=privacy_processors()) as events:
        yield events, caplog


def test_no_log_trace_or_error_detail_carries_chat_content(
    app, client, people, model, captured, monkeypatch
):
    """A planted canary in the message, the tool payload and the answer, the
    API key and a base64 blob in a model error: none reaches a log line, the
    trace or the admin's error detail."""
    monkeypatch.setenv("STONKS_ASSISTANT_API_KEY", API_KEY)
    events, caplog = captured
    alice = people["alice"]
    cid, tid, _ = _full_chat(app, client, alice["headers"], model, f"secret {CANARY}")
    blob = "QUJD" * 80
    model.turns = [Script(error=f"upstream said {API_KEY} {blob}")]
    failed = _send(client, alice["headers"], cid, f"again {CANARY}", "c-00000002")
    failed_tid = failed.json()["turn"]["id"]
    _wait(app, failed_tid)

    lines = json.dumps(list(events), default=str) + "\n".join(
        r.getMessage() for r in caplog.records
    )
    assert any(e.get("event") == "assistant.turn_failed" for e in events)
    for planted in (CANARY, API_KEY, blob):
        assert planted not in lines, planted
    trace = client.get(f"{API}/turns/{tid}/trace", headers=alice["headers"]).text
    assert CANARY not in trace and "get_portfolio" in trace
    with SqliteState(app.state.services.context.settings.state.path) as state:
        detail = state.sql("SELECT error_detail FROM assistant_turns WHERE id = ?", [failed_tid])
    text = str(detail[0]["error_detail"])
    assert text and API_KEY not in text and blob not in text and CANARY not in text


# ---- CHAT-PRIV-7 ---------------------------------------------------------------------------


def test_each_person_can_shorten_retention_or_keep_forever(app, client, people, model, settings):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    chat = app.state.services.assistant_chat
    chat.config.retention_days = 180
    model.turns = [Script(text="a"), Script(text="b")]
    short = _chat(client, alice)
    _wait(app, _send(client, alice, short, "hi", "c-00000001").json()["turn"]["id"])
    forever = _chat(client, bob)
    _wait(app, _send(client, bob, forever, "hi", "c-00000001").json()["turn"]["id"])
    assert client.put(f"{API}/prefs", json={"retentionDays": 7}, headers=alice).status_code == 200
    assert client.put(f"{API}/prefs", json={"retentionDays": 0}, headers=bob).status_code == 200
    old = (datetime.now(UTC) - timedelta(days=400)).isoformat(timespec="seconds")
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE assistant_conversations SET updated_at = ?", [old])
    assert chat.purge() == 1
    with SqliteState(settings.state.path) as state:
        ids = {r["id"] for r in state.sql("SELECT id FROM assistant_conversations")}
    assert ids == {forever}


# ---- CHAT-PRIV-12 --------------------------------------------------------------------------


def test_exports_mask_account_numbers_and_ibans(app, client, people, model):
    alice = people["alice"]["headers"]
    iban = "GB29NWBK60161331926819"
    model.turns = [
        Script(calls=(call("get_portfolio", {"iban": iban}, id="t1"),)),
        Script(text=f"Paid from {iban} and account U12345678."),
    ]
    cid = _chat(client, alice)
    _wait(app, _send(client, alice, cid, f"pay from {iban}", "c-00000001").json()["turn"]["id"])
    md = client.get(f"{API}/conversations/{cid}/export?format=md", headers=alice).text
    js = client.get(f"{API}/conversations/{cid}/export?format=json", headers=alice).text
    for out in (md, js):
        assert iban not in out and "U12345678" not in out and "6819" in out
