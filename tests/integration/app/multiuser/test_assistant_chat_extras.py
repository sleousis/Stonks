"""Skills, prefs, attachments, titles and the skill's tool narrowing
(design 6.4, 6.5, 6.8; CHAT-SKILL-*, CHAT-ATT-*, CHAT-CONV-*). Scripted model."""

from __future__ import annotations

import io
import time

import pytest
from PIL import Image

from stonks.accounts import UserRepository
from stonks.assistant import catalog
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"


@pytest.fixture
def model(app, tmp_path) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = "http://model.local/v1"
    services.context.settings.assistant.attachments.dir = tmp_path / "attachments"
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


SKILL_MD = """---
name: cash-check
description: Read the cash and say it plainly.
allowed-tools: [get_portfolio]
---

Read the portfolio, then state the cash.
"""


def test_skills_builtin_import_edit_conflict_export_delete(client, people, model):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    listed = client.get(f"{API}/skills", headers=alice).json()
    builtins = [s for s in listed if s["source"] == "builtin"]
    assert {s["name"] for s in builtins} >= {"portfolio-review", "news-digest"}
    assert all(s["readOnly"] and s["body"] is None for s in builtins)
    made = client.post(f"{API}/skills/import", json={"text": SKILL_MD}, headers=alice)
    assert made.status_code == 201, made.text
    skill = made.json()
    assert skill["name"] == "cash-check" and skill["allowedTools"] == ["get_portfolio"]
    dup = client.post(f"{API}/skills/import", json={"text": SKILL_MD}, headers=alice)
    assert dup.status_code == 409 and dup.json()["code"] == "skill_exists"
    body = {"name": "cash-check", "description": "v2", "body": "Say the cash.", "baseVersion": 1}
    v2 = client.put(f"{API}/skills/{skill['id']}", json=body, headers=alice)
    assert v2.status_code == 200 and v2.json()["version"] == 2
    stale = client.put(f"{API}/skills/{skill['id']}", json=body, headers=alice)
    assert stale.status_code == 409 and stale.json()["code"] == "skill_conflict"
    assert stale.json()["current"]["version"] == 2  # the newer skill itself
    versions = client.get(f"{API}/skills/{skill['id']}/versions", headers=alice).json()
    assert [v["version"] for v in versions] == [2, 1]
    exported = client.get(f"{API}/skills/{skill['id']}/export", headers=alice)
    assert exported.status_code == 200 and "name: cash-check" in exported.text
    assert client.get(f"{API}/skills/{skill['id']}", headers=bob).status_code == 404
    gone = client.delete(f"{API}/skills/builtin:news-digest", headers=alice)
    assert gone.status_code == 409
    assert client.delete(f"{API}/skills/{skill['id']}", headers=alice).status_code == 204
    bad = client.post(f"{API}/skills/import", json={"text": "no front matter"}, headers=alice)
    assert bad.status_code == 422


def test_a_skill_narrows_the_tools_and_reaches_the_prompt_as_the_persons_words(
    app, client, people, model
):
    alice = people["alice"]
    skill = client.post(
        f"{API}/skills/import", json={"text": SKILL_MD}, headers=alice["headers"]
    ).json()
    cid = _chat(client, alice["headers"])
    resp = client.patch(
        f"{API}/conversations/{cid}", json={"skillId": skill["id"]}, headers=alice["headers"]
    )
    assert resp.status_code == 200
    model.turns = [Script(text="Cash is 1000.")]
    tid = _send(client, alice["headers"], cid, "cash?", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    messages, tools, _ = model.requests[0]
    assert '<skill trust="user" name="cash-check"' in messages[0].content
    # the meta tools (categories, find, ask, plan) are always offered
    offered = set(tools) - set(catalog.META_TOOLS)
    assert offered == {"get_portfolio"}


def test_prefs_instructions_with_a_version_check(app, client, people, model):
    alice = people["alice"]
    p = client.get(f"{API}/prefs", headers=alice["headers"]).json()
    assert p["instructionsVersion"] == 0 and p["timeZone"] == "UTC"
    put = client.put(
        f"{API}/prefs",
        json={"instructions": "Answer in German.", "baseInstructionsVersion": 0},
        headers=alice["headers"],
    )
    assert put.status_code == 200 and put.json()["instructionsVersion"] == 1
    stale = client.put(
        f"{API}/prefs",
        json={"instructions": "Answer in French.", "baseInstructionsVersion": 0},
        headers=alice["headers"],
    )
    assert stale.status_code == 409 and stale.json()["code"] == "instructions_conflict"
    assert (
        client.put(
            f"{API}/prefs", json={"timeZone": "Mars/Base"}, headers=alice["headers"]
        ).status_code
        == 422
    )
    # the zone on the account is the assistant's too (REQ-ACCT-ID-9)
    with SqliteState(app.state.services.context.settings.state.path) as state:
        UserRepository(state).set_timezone(alice["id"], "Europe/Athens", actor="service:test")
    cid = _chat(client, alice["headers"])
    model.turns = [Script(text="Gut.")]
    tid = _send(client, alice["headers"], cid, "hi", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    system = model.requests[0][0][0].content
    assert '<instructions trust="user">\nAnswer in German.' in system
    assert "Europe/Athens" in system


def _png(w: int = 64, h: int = 48) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (w, h), (10, 120, 200)).save(out, format="PNG")
    return out.getvalue()


def test_text_and_image_attachments(app, client, people, model):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    text = client.post(
        f"{API}/attachments",
        files={"file": ("notes.csv", b"ticker,qty\nAAPL.US,3\n", "text/csv")},
        headers=alice,
    )
    assert text.status_code == 201, text.text
    image = client.post(
        f"{API}/attachments",
        files={"file": ("chart.bin", _png(), "application/octet-stream")},  # bytes decide
        headers=alice,
    )
    assert image.status_code == 201, image.text
    img = image.json()
    assert img["kind"] == "image" and (img["width"], img["height"]) == (64, 48)
    thumb = client.get(f"{API}/attachments/{img['id']}/content?variant=thumb", headers=alice)
    assert thumb.status_code == 200 and thumb.content[:3] == b"\xff\xd8\xff"
    assert client.get(f"{API}/attachments/{img['id']}/content", headers=bob).status_code == 404
    bad = client.post(
        f"{API}/attachments",
        files={"file": ("x.exe", b"MZ\x00\x01", "application/x-msdownload")},
        headers=alice,
    )
    assert bad.status_code == 415
    cid = _chat(client, alice)
    model.turns = [Script(text="You hold 3 AAPL.")]
    sent = _send(
        client,
        alice,
        cid,
        "what is in the file?",
        "c-00000001",
        attachmentIds=[text.json()["id"], img["id"]],
    ).json()
    _wait(app, sent["turn"]["id"])
    user = model.requests[0][0][-1]
    assert '<attachment trust="untrusted" name="notes.csv">' in user.content
    assert "cannot see images" in user.content  # the fake model has no vision
    detail = client.get(f"{API}/conversations/{cid}", headers=alice).json()
    assert [a["kind"] for a in detail["messages"][0]["attachments"]] == ["text", "image"]
    foreign = _send(client, bob, _chat(client, bob), "x", "c-00000002", attachmentIds=[img["id"]])
    assert foreign.status_code == 422
    assert client.delete(f"{API}/attachments/{img['id']}", headers=alice).status_code == 204


def test_an_attachment_downloads_only_as_a_file_and_only_for_its_owner(client, people, model):
    """CHAT-ATT-7: Content-Disposition attachment and nosniff on every variant,
    under the uploaded name, and 404 for anyone else."""
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    up = client.post(
        f"{API}/attachments",
        files={"file": ("notes.txt", b"plain words", "text/plain")},
        headers=alice,
    ).json()
    img = client.post(
        f"{API}/attachments", files={"file": ("p.png", _png(), "image/png")}, headers=alice
    ).json()
    for url in (
        f"{API}/attachments/{up['id']}/content",
        f"{API}/attachments/{img['id']}/content?variant=thumb",
        f"{API}/attachments/{img['id']}/content?variant=full",
    ):
        got = client.get(url, headers=alice)
        assert got.status_code == 200
        assert got.headers["content-disposition"].startswith("attachment;")
        assert got.headers["x-content-type-options"] == "nosniff"
        assert client.get(url, headers=bob).status_code == 404
    assert (
        'filename="notes.txt"'
        in client.get(f"{API}/attachments/{up['id']}/content", headers=alice).headers[
            "content-disposition"
        ]
    )


def test_the_server_enforces_the_files_per_message_setting(app, client, people, model):
    """CHAT-ATT-5: [assistant.attachments] max_files holds on the server too."""
    alice = people["alice"]["headers"]
    app.state.services.context.settings.assistant.attachments.max_files = 2
    ids = [
        client.post(
            f"{API}/attachments",
            files={"file": (f"n{i}.txt", b"words", "text/plain")},
            headers=alice,
        ).json()["id"]
        for i in range(3)
    ]
    cid = _chat(client, alice)
    refused = _send(client, alice, cid, "three files", "c-00000004", attachmentIds=ids)
    assert refused.status_code == 422
    assert refused.json()["code"] == "invalid"
    assert "Only 2 files per message." in refused.text
    model.turns = [Script(text="Two read.")]
    ok = _send(client, alice, cid, "two files", "c-00000005", attachmentIds=ids[:2])
    assert ok.status_code in (200, 201, 202), ok.text
    _wait(app, ok.json()["turn"]["id"])


def test_low_disk_refuses_uploads_but_text_still_sends(app, client, people, model, monkeypatch):
    """CHAT-ATT-16: below the free-disk floor an upload gets 507 with a plain
    message, and a text message still runs."""
    import shutil as _shutil

    alice = people["alice"]["headers"]
    usage = _shutil.disk_usage(".")
    monkeypatch.setattr(
        "stonks.assistant.attachments.shutil.disk_usage", lambda _p: usage._replace(free=0)
    )
    refused = client.post(
        f"{API}/attachments", files={"file": ("n.txt", b"x", "text/plain")}, headers=alice
    )
    assert refused.status_code == 507
    assert refused.json()["code"] == "disk_low"
    assert "uploads are paused" in refused.text
    cid = _chat(client, alice)
    model.turns = [Script(text="Still here.")]
    sent = _send(client, alice, cid, "hello", "c-00000003")
    assert sent.status_code in (200, 201, 202), sent.text
    _wait(app, sent.json()["turn"]["id"])
    detail = client.get(f"{API}/conversations/{cid}", headers=alice).json()
    assert any("Still here." in m["content"] for m in detail["messages"])


def test_the_first_answer_gets_a_model_title_unless_renamed(app, client, people, model):
    alice = people["alice"]
    model.turns = [Script(text="Here is your cash."), Script(text="Cash overview")]
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "how much cash do I have", "c-00000001").json()[
        "turn"
    ]["id"]
    _wait(app, tid)
    end = time.monotonic() + 5
    while time.monotonic() < end:
        conv = client.get(f"{API}/conversations/{cid}", headers=alice["headers"]).json()
        if conv["titleSource"] == "auto":
            break
        time.sleep(0.05)
    assert conv["title"] == "Cash overview" and conv["titleSource"] == "auto"


def test_a_model_title_is_stored_as_plain_text(app, client, people, model):
    """CHAT-MSG-12: markdown or HTML in a model title never reaches the list."""
    alice = people["alice"]
    model.turns = [Script(text="Here."), Script(text="**Cash** <b>overview</b> [link](x)")]
    cid = _chat(client, alice["headers"])
    sent = _send(client, alice["headers"], cid, "cash", "c-00000001").json()
    _wait(app, sent["turn"]["id"])
    end = time.monotonic() + 5
    while time.monotonic() < end:
        conv = client.get(f"{API}/conversations/{cid}", headers=alice["headers"]).json()
        if conv["titleSource"] == "auto":
            break
        time.sleep(0.05)
    assert conv["title"] == "Cash overview link" and conv["titleSource"] == "auto"


def test_ask_user_question_and_secret_refusal(app, client, people, model):
    alice = people["alice"]
    model.turns = [
        Script(
            calls=(
                call(
                    "ask_user",
                    {
                        "prompt": "Your 2FA code?",
                        "kind": "form",
                        "fields": [{"id": "c", "label": "Code", "type": "text"}],
                    },
                ),
            )
        ),
        Script(
            calls=(
                call(
                    "ask_user",
                    {
                        "prompt": "Which listing?",
                        "kind": "choices",
                        "choices": [
                            {"id": "us", "label": "AAPL.US"},
                            {"id": "de", "label": "APC.XETRA"},
                        ],
                    },
                    id="q1",
                ),
            )
        ),
        Script(text="Using AAPL.US."),
    ]
    cid = _chat(client, alice["headers"])
    tid = _send(client, alice["headers"], cid, "apple", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    detail = client.get(f"{API}/conversations/{cid}", headers=alice["headers"]).json()
    card = detail["pendingInterrupt"]
    assert card["reason"] == "question" and card["payload"]["prompt"] == "Which listing?"
    refused = next(m for m in detail["messages"] if m["role"] == "tool")
    assert "never ask for a password" in refused["content"]
    resp = client.post(
        f"{API}/turns/{tid}/resume",
        json={"interruptId": card["id"], "decision": "accept", "answer": {"choice": "us"}},
        headers=alice["headers"],
    )
    assert resp.status_code == 202
    _wait(app, resp.json()["turn"]["id"])
    detail = client.get(f"{API}/conversations/{cid}", headers=alice["headers"]).json()
    assert detail["messages"][-1]["content"] == "Using AAPL.US."
