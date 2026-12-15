"""Error answers across the API: the code catalog in OpenAPI (REQ-API-ERR-6,
REQ-API-DOCS-9), the busy lake (REQ-API-ERR-9), the request time budget
(REQ-API-JOBS-9), idempotent deletes (REQ-API-WRITE-8) and refused writes
in the audit log (REQ-API-WRITE-11)."""

from __future__ import annotations

import asyncio
import json
import time

import duckdb
from fastapi.responses import StreamingResponse
from fastapi.routing import APIRoute

from stonks.app.error_codes import catalog
from stonks.store.lake import LakeLocked
from stonks.store.state import SqliteState

API = "/api/assistant/conversations"


def _route(app, path: str, endpoint, methods: tuple[str, ...] = ("GET",)) -> None:
    """A test-only route, ahead of the console's catch-all."""
    app.router.routes.insert(0, APIRoute(path, endpoint, methods=list(methods)))


def _refusals(settings) -> list[dict]:
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT * FROM audit_log WHERE action = 'request.refused' ORDER BY id")
    return [dict(r) for r in rows]


# ---- the catalog (REQ-API-ERR-6, REQ-API-DOCS-9) ----------------------------------


def test_openapi_carries_every_error_code(app):
    spec = app.openapi()
    assert spec["x-error-codes"] == catalog()
    codes = {row["code"] for row in spec["x-error-codes"]}
    assert {"lake_busy", "timeout", "already_finished", "step_up_required"} <= codes


# ---- a busy lake is 503, never 500 (REQ-API-ERR-9) --------------------------------


def test_the_lake_writer_lock_answers_503_with_retry_after(app, tmp_path):
    from fastapi.testclient import TestClient

    def held() -> None:
        raise duckdb.IOException(
            'IO Error: Could not set lock on file "lake.duckdb": Conflicting lock is held'
        )

    def locked() -> None:
        raise LakeLocked(tmp_path / "lake.duckdb")

    def wrapped() -> None:
        try:
            held()
        except duckdb.IOException as exc:
            raise RuntimeError("ingest failed") from exc

    _route(app, "/api/_test/held", held)
    _route(app, "/api/_test/locked", locked)
    _route(app, "/api/_test/wrapped", wrapped)
    with TestClient(app, raise_server_exceptions=False, base_url="https://testserver") as c:
        answers = {
            p: c.get(p) for p in ("/api/_test/held", "/api/_test/locked", "/api/_test/wrapped")
        }
    for path, resp in answers.items():
        assert resp.status_code == 503, path
        assert resp.json()["code"] == "lake_busy"
        assert resp.headers["Retry-After"] == "5"
        assert resp.headers["content-type"].startswith("application/problem+json")


def test_another_duckdb_io_error_is_still_a_500(app):
    from fastapi.testclient import TestClient

    def broken() -> None:
        raise duckdb.IOException("IO Error: disk full")

    _route(app, "/api/_test/broken", broken)
    with TestClient(app, raise_server_exceptions=False, base_url="https://testserver") as c:
        resp = c.get("/api/_test/broken")
    assert resp.status_code == 500
    assert resp.json()["code"] == "internal_error"


# ---- the request time budget (REQ-API-JOBS-9) -------------------------------------


def test_a_slow_route_answers_503_timeout_within_the_budget(app, client, settings):
    settings.api.request_budget_seconds = 0.3

    def slow_sync() -> dict:
        time.sleep(1.5)
        return {"ok": True}

    async def slow_async() -> dict:
        await asyncio.sleep(1)
        return {"ok": True}

    _route(app, "/api/_test/slow", slow_sync)
    _route(app, "/api/_test/slow-async", slow_async)
    for path in ("/api/_test/slow", "/api/_test/slow-async"):
        started = time.perf_counter()
        resp = client.get(path)
        assert time.perf_counter() - started < 1.2, path
        assert resp.status_code == 503
        body = resp.json()
        assert body["code"] == "timeout" and body["status"] == 503
        assert resp.headers["Retry-After"] == "5"
        assert resp.headers["content-type"].startswith("application/problem+json")


def test_a_late_write_still_keeps_its_answer_for_a_retry(app, client, people, settings):
    # The route is not stopped: it finishes, and the same Idempotency-Key
    # gets its answer instead of running it twice.
    settings.api.request_budget_seconds = 0.3
    runs: list[int] = []

    def slow_write() -> dict:
        time.sleep(0.8)
        runs.append(1)
        return {"done": len(runs)}

    _route(app, "/api/_test/slow-write", slow_write, methods=("POST",))
    headers = {**people["alice"]["headers"], "Idempotency-Key": "late-1"}
    first = client.post("/api/_test/slow-write", headers=headers)
    assert first.status_code == 503 and first.json()["code"] == "timeout"
    # still counted for a drain until it ends (REQ-OPS-CD-45)
    assert [p for p, _ in app.state.services.requests.in_progress()] == ["/api/_test/slow-write"]
    deadline = time.monotonic() + 10
    while True:
        again = client.post("/api/_test/slow-write", headers=headers)
        if again.status_code != 409 or time.monotonic() > deadline:
            break
        time.sleep(0.1)
    assert again.status_code == 200, again.text
    assert again.json() == {"done": 1}
    assert runs == [1]


def test_a_started_stream_is_never_cut(app, client, settings):
    settings.api.request_budget_seconds = 0.3

    async def chunks():
        for i in range(3):
            yield f"{i}\n".encode()
            await asyncio.sleep(0.2)

    def stream() -> StreamingResponse:
        return StreamingResponse(chunks(), media_type="text/plain")

    _route(app, "/api/_test/stream", stream)
    resp = client.get("/api/_test/stream")
    assert resp.status_code == 200
    assert resp.text == "0\n1\n2\n"


def test_a_zero_budget_turns_the_deadline_off(app, client, settings):
    settings.api.request_budget_seconds = 0

    def slowish() -> dict:
        time.sleep(0.3)
        return {"ok": True}

    _route(app, "/api/_test/slowish", slowish)
    assert client.get("/api/_test/slowish").json() == {"ok": True}


# ---- idempotent deletes (REQ-API-WRITE-8) ------------------------------------------


def _twice(client, path: str, headers: dict) -> tuple[int, int]:
    first = client.delete(path, headers=headers)
    second = client.delete(path, headers=headers)
    return first.status_code, second.status_code


def test_a_second_delete_is_204_or_404_never_500(app, client, people, auth):
    alice = people["alice"]
    ada = people["ada"]
    # a universe (admin)
    body = {"id": "gone_u", "kind": "list", "spec": {"tickers": ["UP.US"]}}
    assert client.post("/api/universes", json=body, headers=ada["headers"]).status_code == 201
    first, second = _twice(client, "/api/universes/gone_u", ada["headers"])
    assert first == 204 and second == 404
    # an API token
    from stonks.accounts import Role
    from tests.integration.auth.helpers import session_principal

    record, _ = auth.create_token(
        session_principal(alice["id"], Role.TRADER), name="spare", scopes=["read"]
    )
    first, second = _twice(client, f"/api/auth/tokens/{record.id}", alice["headers"])
    assert first == 204 and second in (204, 404)
    # a conversation
    created = client.post(API, json={}, headers=alice["headers"])
    assert created.status_code == 201, created.text
    first, second = _twice(client, f"{API}/{created.json()['id']}", alice["headers"])
    assert first == 204 and second in (204, 404)


def test_a_portfolio_delete_closes_it_once_and_answers_204_again(client, people):
    alice = people["alice"]
    made = client.post(
        "/api/portfolios", json={"name": "Spare", "initial_cash": 1000}, headers=alice["headers"]
    )
    assert made.status_code == 201, made.text
    path = f"/api/portfolios/{made.json()['id']}"
    # someone else's portfolio is not found, and stays open
    assert client.delete(path, headers=people["bob"]["headers"]).status_code == 404
    first, second = _twice(client, path, alice["headers"])
    assert (first, second) == (204, 204)
    mine = client.get("/api/portfolios", headers=alice["headers"]).json()["items"]
    [closed] = [p for p in mine if p["id"] == made.json()["id"]]
    # closed, not erased: its history stays for tax and the audit log
    assert closed["status"] == "archived"
    assert client.delete("/api/portfolios/pf_nope", headers=alice["headers"]).status_code == 404


def test_a_portfolio_with_open_business_is_not_closed(client, people, monkeypatch):
    """REQ-EXEC-X-11: no working orders, waiting tickets or live stage left
    behind with no page to see them."""
    alice = people["alice"]
    made = client.post("/api/portfolios", json={"name": "Busy"}, headers=alice["headers"])
    pid = made.json()["id"]
    monkeypatch.setattr(
        "stonks.connections.unlink_guard.unlink_blockers",
        lambda state, ids: ["portfolio 'Busy' has 1 waiting ticket (approve or reject it first)"],
    )
    refused = client.delete(f"/api/portfolios/{pid}", headers=alice["headers"])
    assert refused.status_code == 409 and "waiting ticket" in refused.json()["detail"]
    mine = client.get("/api/portfolios", headers=alice["headers"]).json()["items"]
    assert [p["status"] for p in mine if p["id"] == pid] == ["active"]


# ---- refused writes are audited (REQ-API-WRITE-11) --------------------------------


def test_a_write_refused_by_role_leaves_an_audit_row(client, people, settings):
    vic = people["vic"]
    resp = client.post("/api/portfolios", json={"name": "nope"}, headers=vic["headers"])
    assert resp.status_code == 403
    assert resp.json()["code"] == "forbidden"
    (row,) = _refusals(settings)
    assert row["actor"] == f"user:{vic['id']}"
    assert row["target_kind"] == "route"
    assert row["target_id"] == "POST /api/portfolios"
    assert json.loads(row["details_json"]) == {"code": "forbidden", "status": 403}


def test_reads_and_other_errors_are_not_audited_as_refusals(client, people, settings):
    alice = people["alice"]
    assert client.get("/api/jobs/job_missing", headers=alice["headers"]).status_code == 404
    assert client.post("/api/jobs/job_missing/cancel", headers=alice["headers"]).status_code == 404
    assert _refusals(settings) == []
