"""Did a write reach Stonks? (REQ-UX-RESIL-9)

After a POST fails with a network error the console never sends it again on
its own. It reads ``GET /api/requests/{key}`` instead: the kept answer of
the POST that carried that ``Idempotency-Key``, ``running`` while it runs,
or ``unknown`` when Stonks never got it (or it failed and changed nothing).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.integration.app.conftest import AUTH, REMOTE


@pytest.fixture
def api(app):
    with TestClient(app, client=REMOTE) as c:
        yield c


def test_a_write_that_went_through_reads_back_its_answer(api):
    headers = {**AUTH, "Idempotency-Key": "outcome-1"}
    first = api.post("/api/portfolios", json={"name": "Reached"}, headers=headers)
    assert first.status_code == 201, first.text

    r = api.get("/api/requests/outcome-1", headers=AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "done"
    assert body["status"] == 201
    assert body["body"] == first.json()


def test_a_key_stonks_never_saw_is_unknown(api):
    r = api.get("/api/requests/never-sent", headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"state": "unknown", "status": None, "body": None}


def test_a_refused_write_reads_back_as_done_with_its_refusal(api):
    headers = {**AUTH, "Idempotency-Key": "outcome-2"}
    refused = api.post("/api/portfolios", json={}, headers=headers)
    assert refused.status_code == 422
    body = api.get("/api/requests/outcome-2", headers=AUTH).json()
    assert body["state"] == "done"
    assert body["status"] == 422


def test_a_running_write_reads_as_running(api, app):
    store = app.state.idempotency
    # The bootstrap admin behind AUTH claims a key, as a POST still running would.
    user_id = api.get("/api/auth/me", headers=AUTH).json()["user_id"]
    assert store.claim(user_id, "outcome-3", "fp") == "new"
    body = api.get("/api/requests/outcome-3", headers=AUTH).json()
    assert body == {"state": "running", "status": None, "body": None}


def test_another_persons_key_is_unknown(api, app):
    store = app.state.idempotency
    assert store.claim("usr_someone_else", "outcome-4", "fp") == "new"
    store.finish("usr_someone_else", "outcome-4", 201, "application/json", b"{}")
    body = api.get("/api/requests/outcome-4", headers=AUTH).json()
    assert body["state"] == "unknown"


def test_a_bad_key_is_400(api):
    r = api.get("/api/requests/" + "x" * 300, headers=AUTH)
    assert r.status_code == 400
