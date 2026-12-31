"""A strategy, its versions, previews and checks belong to one person
(REQ-FLOW-SAFE-2): on every route of a draft, another person gets a 404
before anything is read, kept or changed."""

from __future__ import annotations

from typing import Any

import pytest

from stonks.app.studio_values import StudioValues
from tests.integration.app.multiuser.test_studio_flow_api import DRAFTS, WINDOW, _Caller, _stored
from tests.integration.app.stepup import allow_step_up

DAY = {"own": ["UP.US"], "ticker": "UP.US", "day": "2026-03-31"}

#: A body each writing route takes. A new route of a draft fails the test
#: below until it is here, so none is added without this check.
BODIES: dict[tuple[str, str], dict[str, Any]] = {
    ("patch", "/{draft_id}"): {"name": "Mine now"},
    ("post", "/{draft_id}/duplicate"): {},
    ("post", "/{draft_id}/revisions/{number}/restore"): {},
    ("post", "/{draft_id}/flow/edits"): {
        "revision": "x",
        "edits": [{"op": "set_text", "name": "Mine now"}],
    },
    ("post", "/{draft_id}/flow/values"): DAY,
    ("post", "/{draft_id}/flow/values/fetch"): {"tickers": ["UP.US"]},
    ("post", "/{draft_id}/estimate"): WINDOW,
    ("post", "/{draft_id}/validate"): {},
    ("post", "/{draft_id}/backtests"): WINDOW,
    ("post", "/{draft_id}/quick-test"): {"own": []},
    ("post", "/{draft_id}/practice-end"): {"practice_end": "2026-01-01"},
    ("post", "/{draft_id}/lab-runs"): {
        **WINDOW,
        "hypothesis": "Winners keep winning for months",
        "premortem": "Chop",
    },
    ("post", "/{draft_id}/register"): {},
    ("post", "/{draft_id}/export"): {},
    ("post", "/{draft_id}/copies"): {},
    ("delete", "/{draft_id}/copies"): {},
    ("post", "/{draft_id}/lockbox"): {"revision": 1, "reason": "because it is mine now"},
    ("post", "/{draft_id}/enable"): {"reason": "because it is mine now"},
    ("post", "/{draft_id}/disable"): {"reason": "because it is mine now"},
    ("delete", "/{draft_id}"): {},
}

#: What a reading route cannot do without.
QUERIES: dict[str, dict[str, Any]] = {"/{draft_id}/compare": {"first": 1, "second": 1}}


def _routes(client: Any) -> list[tuple[str, str]]:
    paths = client.app.openapi()["paths"]
    start = f"{DRAFTS}/{{draft_id}}"
    return [
        (method, path.removeprefix(DRAFTS))
        for path, item in paths.items()
        if path.startswith(start)
        for method in item
    ]


@pytest.fixture
def alice(client, people):
    return _Caller(client, people["alice"]["headers"])


@pytest.fixture
def bob(client, people):
    return _Caller(client, people["bob"]["headers"])


def test_every_route_of_a_draft_is_not_found_for_another_person(alice, bob, client, settings):
    allow_step_up(client.app)  # so the answer is about the draft, not the second factor
    draft_id = alice.draft()
    before = _stored(settings, draft_id)
    routes = _routes(client)
    assert len(routes) > 20
    for method, path in routes:
        if method != "get":
            assert (method, path) in BODIES, f"{method} {path} has no body in BODIES"
        url = DRAFTS + path.format(draft_id=draft_id, number=1)
        body = BODIES.get((method, path))
        resp = client.request(method, url, json=body, params=QUERIES.get(path), headers=bob.headers)
        assert resp.status_code == 404, f"{method} {path}: {resp.status_code} {resp.text}"
        assert before["name"] not in resp.text
    assert _stored(settings, draft_id) == before


def test_an_admin_reads_what_a_person_made(alice, client, people):
    draft_id = alice.draft()
    ada = _Caller(client, people["ada"]["headers"])
    for path in ("", "/flow", "/revisions", "/checks", "/backtests", "/jobs"):
        ada.send("GET", f"{DRAFTS}/{draft_id}{path}")


def test_kept_values_are_never_looked_up_for_another_person(alice, bob, monkeypatch):
    """The answer is in memory for its owner. Another person who asks the same
    is turned away before the names, the prices or the worker are asked."""
    draft_id = alice.draft()
    alice.send("POST", f"{DRAFTS}/{draft_id}/flow/values", **DAY)

    def looked(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("looked for values before asking whose they are")

    for name in ("_choosable", "_lake_if_needed", "_test"):
        monkeypatch.setattr(StudioValues, name, looked)
    bob.send("POST", f"{DRAFTS}/{draft_id}/flow/values", 404, **DAY)


def test_a_copy_takes_nothing_of_another_persons_draft(alice, bob):
    """Bob's own draft of the same rules has his versions and his count."""
    theirs = alice.draft()
    alice.edit(theirs, {"op": "set_fields", "id": "fast", "set": {"period": 7}})
    mine = bob.draft()
    assert bob.send("GET", f"{DRAFTS}/{mine}/revisions")["total"] == 1
    assert bob.send("GET", f"{DRAFTS}/{mine}/checks")["n_checks"] == 0
    listed = {d["id"] for d in bob.send("GET", DRAFTS)["items"]}
    assert listed == {mine}
