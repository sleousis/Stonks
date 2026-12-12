"""Audit rows for hand-made data changes (REQ-DATA-UNI-10, REQ-DATA-GOV-3,
REQ-UNIV-IDX-9, P41): a universe refresh and an index import name the actor
and the members added and removed, and symbol change rows are kept by
admins with a reason."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.conftest import BASE
from tests.integration.app.test_api import REMOTE


@pytest.fixture
def client(settings, seeded, fake_source, auth):
    settings.api.allowed_hosts = ["testserver"]
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    application = create_app(settings, services=svc)
    application.state.auth = auth
    with TestClient(application, client=REMOTE, base_url=BASE) as c:
        yield c


def _wait(client: TestClient, job_id: str, headers: dict, timeout: float = 60) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}", headers=headers).json()
        if job["status"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish")


def _audit(settings, action: str) -> list[dict]:
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT actor, target_kind, target_id, details_json FROM audit_log"
            " WHERE action = ? ORDER BY id",
            [action],
        )
    return [{**r, "details": json.loads(r["details_json"])} for r in rows]


def _refresh(client, universe_id: str, headers: dict) -> None:
    job = client.post(f"/api/universes/{universe_id}/refresh", headers=headers)
    assert job.status_code == 202, job.text
    done = _wait(client, job.json()["id"], headers)
    assert done["status"] == "succeeded", done.get("error")


def test_a_refresh_audits_the_actor_and_the_members_added_and_removed(client, people, settings):
    alice = people["alice"]["headers"]
    body = {"id": "mine", "kind": "list", "spec": {"tickers": ["UP.US", "FLAT.US"]}}
    assert client.post("/api/universes", json=body, headers=alice).status_code == 201
    _refresh(client, "mine", alice)
    change = {"kind": "list", "spec": {"tickers": ["UP.US", "DOWN.US"]}}
    assert client.put("/api/universes/mine", json=change, headers=alice).status_code == 200
    _refresh(client, "mine", alice)

    first, second = _audit(settings, "universe.refreshed")
    actor = f"user:{people['alice']['id']}"
    assert (first["actor"], first["target_kind"], first["target_id"]) == (actor, "universe", "mine")
    assert first["details"]["added"] == ["FLAT.US", "UP.US"]
    assert first["details"]["removed"] == []
    assert second["details"]["added"] == ["DOWN.US"]
    assert second["details"]["removed"] == ["FLAT.US"]
    assert second["details"]["added_count"] == 1
    assert second["details"]["truncated"] is False


def test_an_index_import_audits_the_actor_and_the_constituent_changes(client, people, settings):
    alice = people["alice"]["headers"]

    def send(content: str) -> None:
        resp = client.post(
            "/api/universes/index-history",
            json={"index_id": "toy", "format": "csv", "content": content, "reason": "new list"},
            headers=alice,
        )
        assert resp.status_code == 200, resp.text

    send("date,ticker,action\n2026-01-02,UP.US,member\n2026-01-02,FLAT.US,member\n")
    send("date,ticker,action\n2026-02-02,UP.US,member\n2026-02-02,DOWN.US,member\n")
    first, second = _audit(settings, "universe.index_imported")
    assert first["actor"] == f"user:{people['alice']['id']}"
    assert first["target_id"] == "toy"
    assert first["details"]["added"] == ["FLAT.US", "UP.US"]
    assert second["details"]["added"] == ["DOWN.US"]
    assert second["details"]["removed"] == ["FLAT.US"]
    assert second["details"]["reason"] == "new list"


def test_only_admins_keep_symbol_change_rows_and_each_change_is_audited(client, people, settings):
    ada, alice = people["ada"]["headers"], people["alice"]["headers"]
    row = {
        "old_symbol": "OLDCO.US",
        "new_symbol": "NEWCO.US",
        "valid_to": "2024-03-04",
        "reason": "renamed on the exchange",
    }
    assert client.post("/api/symbol-changes", json=row, headers=alice).status_code == 403
    assert client.get("/api/symbol-changes", headers=alice).status_code == 403
    no_reason = {**row, "reason": ""}
    assert client.post("/api/symbol-changes", json=no_reason, headers=ada).status_code == 422
    same = {**row, "new_symbol": "OLDCO.US"}
    assert client.post("/api/symbol-changes", json=same, headers=ada).status_code == 422

    made = client.post("/api/symbol-changes", json=row, headers=ada)
    assert made.status_code == 201, made.text
    view = made.json()
    assert view["source"] == "operator" and view["removable"] is True
    assert view["note"] == "renamed on the exchange"
    assert view["added_by"] == f"user:{people['ada']['id']}"

    listed = client.get("/api/symbol-changes", headers=ada)
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    mine = [i for i in items if i["old_symbol"] == "OLDCO.US"]
    assert len(mine) == 1 and mine[0]["added_by"] == view["added_by"]
    bundled = [i for i in items if i["source"] == "bundled"]
    assert bundled and all(not i["removable"] for i in bundled)

    gone = client.request(
        "DELETE",
        "/api/symbol-changes",
        json={
            "old_symbol": "OLDCO.US",
            "valid_to": "2024-03-04",
            "source": "operator",
            "reason": "typed the wrong day",
        },
        headers=ada,
    )
    assert gone.status_code == 200, gone.text
    missing = client.request(
        "DELETE",
        "/api/symbol-changes",
        json={
            "old_symbol": "OLDCO.US",
            "valid_to": "2024-03-04",
            "source": "operator",
            "reason": "again",
        },
        headers=ada,
    )
    assert missing.status_code == 404
    assert not [
        i
        for i in client.get("/api/symbol-changes", headers=ada).json()["items"]
        if i["old_symbol"] == "OLDCO.US"
    ]

    added = _audit(settings, "symbol_change.added")
    removed = _audit(settings, "symbol_change.removed")
    assert len(added) == 1 and len(removed) == 1
    assert added[0]["actor"] == f"user:{people['ada']['id']}"
    assert added[0]["target_kind"] == "symbol_change"
    assert added[0]["details"]["reason"] == "renamed on the exchange"
    assert added[0]["details"]["new_symbol"] == "NEWCO.US"
    assert removed[0]["details"]["reason"] == "typed the wrong day"
