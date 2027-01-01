"""A copy of a strategy for another member (REQ-FLOW-SHARE-2, -3)."""

from __future__ import annotations

import base64
import json
from datetime import timedelta

import pytest

from stonks.app import studio_copies
from stonks.core.clock import SYSTEM_CLOCK
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_studio_files_api import WHY, _audit, _flow, _list
from tests.integration.app.multiuser.test_studio_flow_api import DRAFTS, _Caller
from tests.integration.app.stepup import allow_step_up


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    key = base64.b64encode(b"k" * 32).decode()
    monkeypatch.setenv("STONKS_SECRET_KEYS", f"k1:{key}")


@pytest.fixture
def alice(client, people):
    allow_step_up(client.app)
    return _Caller(client, people["alice"]["headers"])


@pytest.fixture
def bob(client, people):
    allow_step_up(client.app)
    return _Caller(client, people["bob"]["headers"])


def _send(who: _Caller, draft: str, *, notes: bool = False) -> str:
    """The API address of the copy behind the link."""
    sent = who.send("POST", f"{DRAFTS}/{draft}/copies", 201, notes=notes)
    assert sent["path"].startswith("/studio/copy/")
    return "/api/studio/copies/" + sent["path"].rsplit("/", 1)[1]


def _gone(who: _Caller, copy: str) -> None:
    for method in ("GET", "POST"):
        answer = who.client.request(method, copy, headers=who.headers)
        assert 400 <= answer.status_code < 500, answer.text


def test_a_copy_starts_its_own_count_where_the_sender_stood(alice, bob):
    draft = alice.draft(spec={}, flow=_flow("UP.US", "DOWN.US"))
    alice.backtest(draft)
    copy = _send(alice, draft)

    seen = bob.send("GET", copy)
    assert (seen["name"], seen["hypothesis"], seen["n_checks"]) == ("Trend", WHY, 1)
    assert seen["notes"] == "" and not seen["lockbox_opened"]
    mine = bob.send("POST", copy, 201)["draft_id"]

    assert bob.send("GET", f"{DRAFTS}/{mine}")["came_from"] == "member"
    before = alice.send("GET", f"{DRAFTS}/{draft}/checks")
    checks = bob.send("GET", f"{DRAFTS}/{mine}/checks")
    assert (checks["n_checks"], checks["earlier_checks"]) == (0, 1)
    assert checks["practice_end"] == before["practice_end"]

    bob.backtest(mine)
    assert bob.send("GET", f"{DRAFTS}/{mine}/checks")["n_checks"] == 1
    assert alice.send("GET", f"{DRAFTS}/{draft}/checks") == before, "nothing flows back"


def test_the_link_opens_once_and_not_for_the_sender(alice, bob, people, client):
    copy = _send(alice, alice.draft(spec={}, flow=_flow("UP.US")))
    _gone(alice, copy)
    bob.send("GET", copy)
    bob.send("GET", copy)  # looking takes nothing
    bob.send("POST", copy, 201)
    _gone(bob, copy)


def test_the_link_ends_after_a_week_or_when_the_sender_stops_it(alice, bob, monkeypatch):
    draft = alice.draft(spec={}, flow=_flow("UP.US"))
    stopped = _send(alice, draft)
    ended = alice.client.delete(f"{DRAFTS}/{draft}/copies", headers=alice.headers)
    assert ended.is_success, ended.text
    _gone(bob, stopped)

    late = _send(alice, draft)

    class _Later:
        def now(self):
            return SYSTEM_CLOCK.now() + timedelta(days=8)

    monkeypatch.setattr(studio_copies, "SYSTEM_CLOCK", _Later())
    _gone(bob, late)


def test_notes_and_private_names_go_only_as_asked(alice, bob, settings):
    _list(alice)
    draft = alice.draft(spec={}, flow=_flow(universe="mine"))
    copy = _send(alice, draft)
    seen = bob.send("GET", copy)
    assert "UP.US" not in json.dumps(seen) and "my own thoughts" not in json.dumps(seen)
    assert seen["missing_lists"][0]["n_names"] == 1
    with SqliteState(settings.state.path) as state:
        kept = [dict(r) for r in state.sql("SELECT * FROM flow_copies")]
    token = copy.rsplit("/", 1)[1]
    assert token not in json.dumps(kept) and "My picks" not in json.dumps(kept)

    taken = bob.send("POST", copy, 201)
    assert taken["missing_lists"], "the names are asked for again"
    assert "mine" not in json.dumps(bob.flow(taken["draft_id"])["document"])

    with_notes = _send(alice, draft, notes=True)
    assert bob.send("GET", with_notes)["notes"] == "my own thoughts"


def test_only_the_owner_sends_and_the_sender_is_never_told(alice, bob, settings):
    draft = alice.draft(spec={}, flow=_flow("UP.US"))
    bob.send("POST", f"{DRAFTS}/{draft}/copies", 404, notes=False)
    before = alice.send("GET", "/api/notifications") if _has_notifications(alice) else None
    bob.send("POST", _send(alice, draft), 201)
    if before is not None:
        assert alice.send("GET", "/api/notifications") == before
    (row,) = _audit(settings, "studio.copy.sent")
    assert "UP.US" not in json.dumps(row, default=str)


def _has_notifications(who: _Caller) -> bool:
    return who.client.get("/api/notifications", headers=who.headers).status_code == 200


def test_the_words_of_a_copy_are_marked_as_someone_elses(alice, bob):
    mine = bob.send("POST", _send(alice, alice.draft(spec={}, flow=_flow("UP.US"))), 201)
    flow = bob.flow(mine["draft_id"])
    assert flow["came_from"] == "member"
    listed = bob.send("GET", DRAFTS)["items"]
    assert [d["came_from"] for d in listed if d["id"] == mine["draft_id"]] == ["member"]
    again = bob.send("POST", f"{DRAFTS}/{mine['draft_id']}/duplicate", 201)
    assert again["came_from"] == "member", "a duplicate holds the same words"
