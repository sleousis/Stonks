"""Save to journal (CHAT-MSG-10): an answer becomes a journal note on a
ticker or a playbook, with its sources and the as-of time of its data.
Notes are their owner's alone. Scripted model."""

from __future__ import annotations

import pytest

from stonks.assistant.fake import FakeChatModel, Script
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"
NOTES = "/api/journal/notes"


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


def _answer(app, client, headers, model, text: str) -> tuple[str, int]:
    model.turns = [Script(text=text)]
    cid = _chat(client, headers)
    tid = _send(client, headers, cid, "how is apple", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    answer = client.get(f"{API}/conversations/{cid}", headers=headers).json()["messages"][-1]
    assert answer["role"] == "assistant"
    return cid, int(answer["id"])


def test_an_answer_saved_on_a_ticker_keeps_its_text_sources_and_as_of(app, client, people, model):
    alice = people["alice"]["headers"]
    cid, mid = _answer(app, client, alice, model, "AAPL.US closed at **190**.")
    store = app.state.services.assistant_chat.store
    store.update_message(
        mid,
        meta={
            "grounding": {
                "figures": [
                    {
                        "text": "190",
                        "occurrence": 0,
                        "status": "verified",
                        "source": {
                            "toolCallId": "t1",
                            "tool": "get_prices",
                            "key": "AAPL.US close",
                            "asOf": 1_765_324_800_000,
                        },
                    }
                ],
                "asOf": {"oldest": 1_765_324_800_000, "newest": 1_765_324_800_000},
            }
        },
    )
    saved = client.post(f"{API}/messages/{mid}/journal", json={"ticker": "aapl.us"}, headers=alice)
    assert saved.status_code == 201, saved.text
    body = saved.json()
    assert body["subjectKind"] == "ticker" and body["subject"] == "AAPL.US"

    notes = client.get(NOTES, params={"ticker": "AAPL.US"}, headers=alice).json()["items"]
    [note] = notes
    assert note["id"] == body["noteId"]
    assert note["body"] == "AAPL.US closed at **190**."
    assert note["subject_name"] == "AAPL.US"
    assert note["as_of"] == "2025-12-10T00:00:00Z"
    assert note["sources"] == [
        {"tool": "get_prices", "key": "AAPL.US close", "as_of": "2025-12-10T00:00:00Z"}
    ]
    assert (note["conversation_id"], note["message_id"]) == (cid, mid)
    assert client.get(NOTES, params={"ticker": "MSFT.US"}, headers=alice).json()["items"] == []


def test_an_answer_saved_on_a_playbook_names_it(app, client, people, model):
    alice = people["alice"]["headers"]
    _, mid = _answer(app, client, alice, model, "Breakouts work best on volume.")
    playbook = client.post(
        "/api/journal/playbooks", json={"name": "Breakouts"}, headers=alice
    ).json()
    saved = client.post(
        f"{API}/messages/{mid}/journal", json={"playbookId": playbook["id"]}, headers=alice
    )
    assert saved.status_code == 201, saved.text
    assert saved.json()["subjectName"] == "Breakouts"
    [note] = client.get(NOTES, params={"playbook_id": playbook["id"]}, headers=alice).json()[
        "items"
    ]
    assert note["subject_kind"] == "playbook" and note["subject_name"] == "Breakouts"
    assert note["as_of"]  # no checked data: when the answer was written


def test_a_note_needs_one_subject_and_a_real_ticker(app, client, people, model):
    alice = people["alice"]["headers"]
    _, mid = _answer(app, client, alice, model, "Fine.")
    url = f"{API}/messages/{mid}/journal"
    assert client.post(url, json={}, headers=alice).status_code == 422
    both = {"ticker": "AAPL.US", "playbookId": "pbk_x"}
    assert client.post(url, json=both, headers=alice).status_code == 422
    assert client.post(url, json={"ticker": "<b>hi</b>"}, headers=alice).status_code == 422
    missing = client.post(url, json={"playbookId": "pbk_000000000000"}, headers=alice)
    assert missing.status_code == 404


def test_notes_are_their_owners_alone(app, client, people, model, settings):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    _, mid = _answer(app, client, alice, model, "Hold.")
    # Another person's answer, and another person's playbook, read as missing.
    assert (
        client.post(f"{API}/messages/{mid}/journal", json={"ticker": "AAPL.US"}, headers=bob)
    ).status_code == 404
    bobs = client.post("/api/journal/playbooks", json={"name": "Mine"}, headers=bob).json()
    assert (
        client.post(f"{API}/messages/{mid}/journal", json={"playbookId": bobs["id"]}, headers=alice)
    ).status_code == 404
    note = client.post(
        f"{API}/messages/{mid}/journal", json={"ticker": "AAPL.US"}, headers=alice
    ).json()
    assert client.get(NOTES, headers=bob).json()["items"] == []
    assert client.delete(f"{NOTES}/{note['noteId']}", headers=bob).status_code == 404
    assert client.delete(f"{NOTES}/{note['noteId']}", headers=alice).status_code == 204
    assert client.get(NOTES, headers=alice).json()["items"] == []
    with SqliteState(settings.state.path) as state:
        actions = [
            r["action"]
            for r in state.sql(
                "SELECT action FROM audit_log WHERE target_id = ? ORDER BY id", [note["noteId"]]
            )
        ]
    assert actions == ["journal.subject_note.add", "journal.subject_note.delete"]


def test_a_viewer_cannot_save_to_the_journal(app, client, people, model):
    vic = people["vic"]["headers"]
    _, mid = _answer(app, client, vic, model, "Hello.")
    refused = client.post(f"{API}/messages/{mid}/journal", json={"ticker": "AAPL.US"}, headers=vic)
    assert refused.status_code == 403


def test_notes_come_a_page_at_a_time_newest_first(app, client, people, model):
    """A person's notes grow with use, so the list is paged (AS-17)."""
    alice = people["alice"]["headers"]
    ids = []
    for text in ("first", "second", "third"):
        _, mid = _answer(app, client, alice, model, f"AAPL.US {text}.")
        saved = client.post(
            f"{API}/messages/{mid}/journal", json={"ticker": "AAPL.US"}, headers=alice
        )
        ids.append(saved.json()["noteId"])
    page = client.get(NOTES, params={"limit": 2}, headers=alice).json()
    assert (page["total"], page["limit"], page["offset"]) == (3, 2, 0)
    assert [n["id"] for n in page["items"]] == [ids[2], ids[1]]
    rest = client.get(NOTES, params={"limit": 2, "offset": 2}, headers=alice).json()
    assert [n["id"] for n in rest["items"]] == [ids[0]]
