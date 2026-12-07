"""Security review fixes of the agentic chat routes: attachments stay their
owner's through the queue, any file name downloads, and the export streams.
Scripted model, fake bridge: no network."""

from __future__ import annotations

import io
import os
import time
import zipfile
from urllib.parse import quote

import pytest

from stonks.accounts import Role
from stonks.assistant.fake import FakeChatModel, Script
from stonks.auth.principal import ApiScope, Principal
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _idle, _send, _wait
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"


@pytest.fixture
def model(app, tmp_path) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = "http://model.local/v1"
    services.context.settings.assistant.auto_titles = False
    services.context.settings.assistant.attachments.dir = tmp_path / "attachments"
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: FakeBridge()
    return fake


def _upload(client, headers, name: str, data: bytes, mime: str = "text/plain"):
    return client.post(f"{API}/attachments", files={"file": (name, data, mime)}, headers=headers)


def test_a_queued_message_cannot_take_another_persons_attachment(app, client, people, model):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    theirs = _upload(client, bob, "bob.txt", b"bob's private notes")
    assert theirs.status_code == 201, theirs.text
    model.turns = [Script(text="slow", delay=0.8), Script(text="done")]
    cid = _chat(client, alice)
    first = _send(client, alice, cid, "one", "c-00000001").json()
    item = _send(client, alice, cid, "two", "c-00000002").json()["queueItem"]
    edited = client.patch(
        f"{API}/conversations/{cid}/queue/{item['id']}",
        json={"attachmentIds": [theirs.json()["id"]]},
        headers=alice,
    )
    assert edited.status_code == 422, edited.text
    removed = client.delete(f"{API}/conversations/{cid}/queue/{item['id']}", headers=alice)
    assert removed.status_code == 204
    _wait(app, first["turn"]["id"])
    for request in model.requests:
        assert all("bob's private notes" not in m.content for m in request[0])


def test_a_queued_turn_runs_with_the_role_the_person_has_now(app, client, people, model):
    alice = people["alice"]
    seen: list[Principal] = []

    def bridge(app_, principal):
        seen.append(principal)
        return FakeBridge()

    app.state.services.assistant.bridge_factory = bridge
    model.turns = [Script(text="slow", delay=0.8), Script(text="second")]
    cid = _chat(client, alice["headers"])
    first = _send(client, alice["headers"], cid, "one", "c-00000001").json()
    queued = _send(client, alice["headers"], cid, "two", "c-00000002").json()
    assert queued["queueItem"]["state"] == "queued"
    with app.state.services.context.state() as state:
        state.execute("UPDATE users SET role = 'viewer' WHERE id = ?", [alice["id"]])
    _wait(app, first["turn"]["id"])
    # the queued turn builds its own bridge; wait for it (the queue hands over
    # to the next turn in a moment where neither shows as busy)
    end = time.monotonic() + 10
    while len(seen) < 2 and time.monotonic() < end:
        time.sleep(0.02)
    _idle(app, alice["id"])
    assert len(seen) == 2
    assert seen[0].role == Role.TRADER
    assert seen[-1].role == Role.VIEWER
    assert ApiScope.TRADE not in seen[-1].scopes


def test_any_file_name_downloads_with_a_valid_header(client, people, model):
    alice = people["alice"]["headers"]
    name = "отчёт Q3 €.txt"
    made = _upload(client, alice, name, b"figures")
    assert made.status_code == 201, made.text
    got = client.get(f"{API}/attachments/{made.json()['id']}/content", headers=alice)
    assert got.status_code == 200 and got.content == b"figures"
    disposition = got.headers["content-disposition"]
    assert disposition.startswith("attachment; ")
    assert f"filename*=UTF-8''{quote(name, safe='')}" in disposition
    assert got.headers["content-type"].startswith("text/plain")


def test_an_html_upload_is_refused(client, people, model):
    alice = people["alice"]["headers"]
    resp = _upload(client, alice, "page.html", b"<script>alert(1)</script>", "text/html")
    assert resp.status_code == 415


def test_the_full_export_streams_in_bounded_chunks(app, client, people, model):
    from stonks.app.assistant_chat_admin import EXPORT_CHUNK_BYTES

    alice = people["alice"]["headers"]
    # random hex barely compresses, so the zip is larger than one chunk
    big = os.urandom(1_500_000).hex().encode()
    assert _upload(client, alice, "big.txt", big).status_code == 201
    principal = Principal.create(
        user_id=people["alice"]["id"],
        kind="human",
        role=Role.TRADER,
        scopes=[ApiScope.READ],
        mfa_fresh=False,
        via="session",
    )
    chunks = list(app.state.services.assistant_chat.export_all(principal))
    assert len(chunks) > 1 and max(len(c) for c in chunks) <= EXPORT_CHUNK_BYTES
    archive = zipfile.ZipFile(io.BytesIO(b"".join(chunks)))
    assert any(n.endswith("-big.txt") for n in archive.namelist())
    whole = client.get(f"{API}/export", headers=alice)
    assert whole.status_code == 200
    assert zipfile.ZipFile(io.BytesIO(whole.content)).namelist() == archive.namelist()


def test_a_skill_exports_as_one_md_file(client, people, model):
    alice = people["alice"]["headers"]
    text = "---\nname: cash-check\ndescription: d\n---\n\nSay the cash.\n"
    made = client.post(f"{API}/skills/import", json={"text": text}, headers=alice)
    assert made.status_code == 201, made.text
    got = client.get(f"{API}/skills/{made.json()['id']}/export", headers=alice)
    assert got.status_code == 200
    disposition = got.headers["content-disposition"]
    assert 'filename="cash-check.md"' in disposition and ".md.md" not in disposition


def test_a_quote_in_a_file_name_never_breaks_the_header():
    from stonks.api.routers.assistant_chat import attachment_disposition

    got = attachment_disposition('a"; filename="evil.html')
    assert got.startswith('attachment; filename="a__ filename=_evil.html"; ')
    assert got.count('"') == 2
