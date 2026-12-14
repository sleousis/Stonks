"""What's new over the API (REQ-UX-NEWS-3, -4): notes for admins stay with
admins, and what you have seen follows your account, not your device."""

from __future__ import annotations

from datetime import datetime

import pytest

from stonks.accounts.erasure import AccountErasure
from stonks.store.state import SqliteState
from stonks.whats_new import LocalizedText, Note

URL = "/api/whats-new"


def _note(note_id: str, audience: str = "everyone", **more) -> Note:
    text = LocalizedText(en="Text", el="Κείμενο")
    day = datetime.fromisoformat(note_id[:10]).date()
    return Note(id=note_id, date=day, kind="new", title=text, body=text, audience=audience, **more)


NOTES = (
    _note("2026-12-08-for-all", link="/orders"),
    _note("2026-12-07-admins", audience="admins"),
    _note("2026-12-05-welcome", version="1.0.0"),
)


@pytest.fixture(autouse=True)
def notes(monkeypatch):
    shipped = list(NOTES)
    monkeypatch.setattr("stonks.app.whats_new.shipped_notes", lambda: shipped)
    return shipped


def _unseen(client, headers) -> int:
    got = client.get(f"{URL}/unseen", headers=headers)
    assert got.status_code == 200, got.text
    return got.json()["unseen"]


def _see(client, headers, *ids: str):
    return client.post(f"{URL}/seen", json={"ids": list(ids)}, headers=headers)


def test_everyone_signed_in_reads_the_notes_in_both_languages(client, people):
    for who in ("alice", "vic"):
        body = client.get(URL, headers=people[who]["headers"]).json()
        assert [n["id"] for n in body["notes"]] == ["2026-12-08-for-all", "2026-12-05-welcome"]
        assert body["unseen"] == 2
    first, welcome = body["notes"]
    assert first["title"] == {"en": "Text", "el": "Κείμενο"}
    assert (first["date"], first["link"], first["version"]) == ("2026-12-08", "/orders", None)
    assert welcome["version"] == "1.0.0"
    assert client.get(URL).status_code == 401


def test_notes_for_admins_reach_admins_only(client, people):
    ada = people["ada"]["headers"]
    audiences = {n["id"]: n["audience"] for n in client.get(URL, headers=ada).json()["notes"]}
    assert audiences["2026-12-07-admins"] == "admins"
    assert _unseen(client, ada) == 3
    alice = people["alice"]["headers"]
    assert "admins" not in client.get(URL, headers=alice).text
    # Naming the hidden note neither works nor says it exists.
    assert _see(client, alice, "2026-12-07-admins").json() == {"unseen": 2}


def test_what_you_have_seen_is_yours_and_follows_the_account(client, people):
    alice, vic = people["alice"]["headers"], people["vic"]["headers"]
    ids = ["2026-12-08-for-all", "2026-12-05-welcome"]
    assert _see(client, alice, *ids).json() == {"unseen": 0}
    assert _see(client, alice, *ids).json() == {"unseen": 0}  # twice is fine
    assert _unseen(client, alice) == 0
    assert all(n["seen"] for n in client.get(URL, headers=alice).json()["notes"])
    assert _unseen(client, vic) == 2
    assert _see(client, vic, *ids).json() == {"unseen": 0}  # a viewer may clear theirs


def test_a_note_that_arrives_late_with_an_older_day_is_unseen(client, people, notes):
    alice = people["alice"]["headers"]
    _see(client, alice, "2026-12-08-for-all", "2026-12-05-welcome")
    notes.append(_note("2026-12-06-late"))
    assert _unseen(client, alice) == 1


def test_only_the_notes_on_screen_are_marked(client, people):
    alice = people["alice"]["headers"]
    assert _see(client, alice, "2026-12-05-welcome", "gone-in-this-build").json() == {"unseen": 1}


@pytest.mark.parametrize("body", [{}, {"ids": "all"}, {"ids": ["x"] * 1001}, {"ids": [], "a": 1}])
def test_a_wrong_body_is_refused(client, people, body):
    got = client.post(f"{URL}/seen", json=body, headers=people["alice"]["headers"])
    assert got.status_code == 422


def test_deleting_the_account_deletes_what_it_had_seen(client, people, settings):
    _see(client, people["alice"]["headers"], "2026-12-05-welcome")
    _see(client, people["vic"]["headers"], "2026-12-05-welcome")
    with SqliteState(settings.state.path) as state:
        alice = client.get("/api/auth/me", headers=people["alice"]["headers"]).json()["user_id"]
        AccountErasure(state).erase(alice, actor=f"user:{alice}", by="self")
        left = [r["user_id"] for r in state.sql("SELECT user_id FROM whats_new_seen")]
    assert len(left) == 1 and alice not in left
