"""Cash flows and statement imports are all or nothing, and a repeat is safe
(REQ-BOOKS-CF-9, CF-10, FAIL-4, FAIL-5, IMP-14, IMP-15, REQ-API-ERR-11)."""

from __future__ import annotations

import contextlib
import hashlib
import json

import anyio
import pytest
from fastapi.testclient import TestClient

import stonks.app.statement_imports as statement_imports
from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.conftest import BASE
from tests.integration.app.multiuser.test_degiro_imports_api import ABI, _file
from tests.integration.app.multiuser.test_degiro_imports_api import (
    isins as isins,
)
from tests.integration.app.multiuser.test_statement_imports_api import CSV, _body
from tests.integration.app.test_api import REMOTE


def _book(settings, user_id: str, kind: str = "simulated") -> str:
    with SqliteState(settings.state.path) as state:
        return (
            PortfolioRepository(state)
            .create(
                Scope(user_id=user_id, role=Role.TRADER),
                name=f"Book {kind}",
                kind=kind,  # type: ignore[arg-type]
                initial_cash=10_000.0,
            )
            .id
        )


def _flow(client, pid, headers, **body):
    return client.post(f"/api/portfolios/{pid}/cash-flows", json=body, headers=headers)


def _flows(settings, pid: str) -> int:
    with SqliteState(settings.state.path) as state:
        return int(
            state.sql("SELECT COUNT(*) FROM portfolio_cash_flows WHERE portfolio_id = ?", [pid])[0][
                0
            ]
        )


# ---- cash flows ---------------------------------------------------------------------------


def test_the_same_flow_sent_twice_with_one_key_writes_one_flow(client, people, settings):
    """CF-9: a double click or a retried request carries the same key."""
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    headers = {**alice["headers"], "Idempotency-Key": "deposit-once-1"}
    body = {"kind": "deposit", "amount": 500, "flow_date": "2026-03-02"}
    first = _flow(client, pid, headers, **body)
    assert first.status_code == 201, first.text
    again = _flow(client, pid, headers, **body)
    assert again.status_code == 201
    assert again.json() == first.json()
    assert again.headers["Idempotent-Replayed"] == "true"
    assert _flows(settings, pid) == 1


def _make_live(settings, pid: str, stage: str) -> None:
    with SqliteState(settings.state.path) as state, state.transaction():
        state.execute(
            "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction,"
            " actor, reason, gate_report_json, created_at)"
            " VALUES (?, 'sim_paper', ?, 'promote', 'test', 'test', '{}', '2026-03-01')",
            [pid, stage],
        )
        state.execute("UPDATE portfolios SET live_stage = ? WHERE id = ?", [stage, pid])


@pytest.mark.parametrize("stage", ["live_small", "live_scale"])
def test_a_live_book_takes_flows_only_from_the_sync(client, people, settings, stage):
    """CF-10: refused by hand, and the refusal names the sync page."""
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    _make_live(settings, pid, stage)
    r = _flow(client, pid, alice["headers"], kind="deposit", amount=100)
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert "broker sync" in detail and "Connections page" in detail
    assert _flows(settings, pid) == 0


def test_a_broker_book_refusal_names_the_sync_page(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"], kind="broker")
    r = _flow(client, pid, alice["headers"], kind="deposit", amount=100)
    assert r.status_code == 409
    assert "Connections page" in r.json()["detail"]


def test_a_flow_refused_for_a_running_tick_says_when_to_retry(client, people, settings):
    """FAIL-4: the refusal carries Retry-After and a plain hint, writes
    nothing, and the same request with the same key goes through once the
    tick has finished (the refusal is not kept against the key)."""
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO tick_runs (id, started_at, status) VALUES ('t1', '2026-03-02T20:00', 'running')"
        )
    headers = {**alice["headers"], "Idempotency-Key": "deposit-after-tick"}
    body = {"kind": "deposit", "amount": 250, "flow_date": "2026-03-02"}
    refused = _flow(client, pid, headers, **body)
    assert refused.status_code == 409
    assert refused.headers["Retry-After"] == "60"
    assert "try again in about a minute" in refused.json()["detail"]
    assert "Nothing was recorded" in refused.json()["detail"]
    assert _flows(settings, pid) == 0

    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE tick_runs SET status = 'ok', finished_at = started_at")
    retried = _flow(client, pid, headers, **body)
    assert retried.status_code == 201, retried.text
    assert "Idempotent-Replayed" not in retried.headers
    assert _flows(settings, pid) == 1


# ---- a client that goes away mid-write (REQ-API-ERR-11) ------------------------------------


def _asgi_post(app, path: str, headers: dict[str, str], body: dict) -> list[dict]:
    """POST through the ASGI app with a client that is gone when the answer
    comes: every send fails, like a closed socket."""
    raw = json.dumps(body).encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", b"application/json"),
            (b"content-length", str(len(raw)).encode()),
            *((k.lower().encode(), v.encode()) for k, v in headers.items()),
        ],
        "client": ("203.0.113.9", 5000),
        "server": ("testserver", 443),
        "state": {},
    }
    sent: list[dict] = []
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": raw, "more_body": False}
        await anyio.sleep_forever()
        return None

    async def send(message):
        sent.append(message)
        raise OSError("the client went away")

    async def run():
        with contextlib.suppress(OSError):
            await app(scope, receive, send)

    anyio.run(run)
    return sent


def test_a_client_that_disconnects_gets_the_kept_answer_on_retry(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    headers = {**alice["headers"], "Idempotency-Key": "deposit-lost-answer"}
    body = {"kind": "deposit", "amount": 700, "flow_date": "2026-03-02"}
    _asgi_post(client.app, f"/api/portfolios/{pid}/cash-flows", headers, body)
    assert _flows(settings, pid) == 1  # the whole write landed

    # The same bytes again, as a client's retry sends them.
    again = client.post(
        f"/api/portfolios/{pid}/cash-flows",
        content=json.dumps(body).encode(),
        headers={**headers, "Content-Type": "application/json"},
    )
    assert again.status_code == 201, again.text
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json()["amount"] == 700
    assert _flows(settings, pid) == 1


# ---- statement imports ---------------------------------------------------------------------


def _import_counts(settings, user_id: str) -> tuple[int, int, int]:
    with SqliteState(settings.state.path) as state:
        return (
            int(state.sql("SELECT COUNT(*) FROM statement_imports")[0][0]),
            int(state.sql("SELECT COUNT(*) FROM broker_activities")[0][0]),
            int(
                state.sql(
                    "SELECT COUNT(*) FROM portfolios WHERE owner_id = ? AND name = 'Old broker'",
                    [user_id],
                )[0][0]
            ),
        )


def test_a_crash_during_an_import_commit_leaves_nothing_and_a_retry_is_safe(
    client, people, settings, monkeypatch
):
    """FAIL-5: the rows, the import record and the new portfolio are written
    in one transaction. A failure after the rows are written rolls all of
    it back, the console is told it failed, and the same request again
    imports the file once."""
    alice = people["alice"]
    real = statement_imports._rebuild_holdings

    def crash(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError("power cut")

    monkeypatch.setattr(statement_imports, "_rebuild_holdings", crash)
    quiet = TestClient(client.app, client=REMOTE, base_url=BASE, raise_server_exceptions=False)
    failed = quiet.post(
        "/api/statement-imports", json=_body(new_portfolio="Old broker"), headers=alice["headers"]
    )
    assert failed.status_code == 500
    assert _import_counts(settings, alice["id"]) == (0, 0, 0)

    monkeypatch.setattr(statement_imports, "_rebuild_holdings", real)
    retried = client.post(
        "/api/statement-imports", json=_body(new_portfolio="Old broker"), headers=alice["headers"]
    )
    assert retried.status_code == 201, retried.text
    assert retried.json()["rows_added"] == 4
    assert _import_counts(settings, alice["id"]) == (1, 4, 1)
    again = client.post(
        "/api/statement-imports",
        json=_body(portfolio_id=retried.json()["portfolio_id"]),
        headers=alice["headers"],
    )
    assert again.status_code == 409  # all duplicates: nothing twice
    assert _import_counts(settings, alice["id"]) == (1, 4, 1)


def test_only_a_hash_of_the_file_is_kept(client, people, settings):
    """IMP-15: the file's SHA-256 is stored, the file itself never is."""
    alice = people["alice"]
    made = client.post(
        "/api/statement-imports", json=_body(new_portfolio="Old broker"), headers=alice["headers"]
    )
    assert made.status_code == 201, made.text
    digest = hashlib.sha256(CSV.encode("utf-8")).hexdigest()
    assert made.json()["content_sha256"] == digest
    with SqliteState(settings.state.path) as state:
        cols = [r["name"] for r in state.sql("PRAGMA table_info(statement_imports)")]
        row = dict(state.sql("SELECT * FROM statement_imports")[0])
    assert "content" not in cols
    assert row["content_sha256"] == digest
    assert not any(isinstance(v, str) and "2026-01-05,BUY,AAPL" in v for v in row.values())


def test_an_unmapped_instrument_keeps_its_value_and_is_mapped_later(
    client,
    people,
    settings,
    isins,
):
    """IMP-14: AB InBev maps to no ticker. It is kept by its ISIN with its
    value, listed in the preview, and mapped by hand later without
    importing the file again."""
    alice = people["alice"]["headers"]
    body = {"content": _file("transactions_en.csv"), "new_portfolio": "DEGIRO", "currency": "EUR"}
    preview = client.post("/api/statement-imports/preview", json=body, headers=alice).json()
    assert preview["unmapped"] == [f"{ABI} (ANHEUSER-BUSCH INBEV)"]
    made = client.post("/api/statement-imports", json=body, headers=alice)
    assert made.status_code == 201, made.text
    pid = made.json()["portfolio_id"]

    with SqliteState(settings.state.path) as state:
        [held] = state.sql(
            "SELECT ticker, quantity, market_value FROM broker_positions"
            " WHERE portfolio_id = ? AND raw_symbol = ?",
            [pid, ABI],
        )
        total_before = float(
            state.sql(
                "SELECT total_value FROM portfolio_snapshots WHERE portfolio_id = ?"
                " AND source = 'sync'",
                [pid],
            )[0][0]
        )
    assert held["ticker"] is None and held["market_value"] and held["market_value"] > 0
    view = client.get("/api/insights", params={"portfolio_id": pid}, headers=alice).json()
    assert view["uncovered"] == [ABI]

    # a person who cannot manage portfolios, or a bad ticker, is refused
    viewer = people["vic"]["headers"]
    mapping = {"raw_symbol": ABI, "ticker": "ABI.BR"}
    assert (
        client.post("/api/statement-imports/symbols", json=mapping, headers=viewer).status_code
        == 403
    )
    bad = {"raw_symbol": ABI, "ticker": "not a ticker"}
    assert client.post("/api/statement-imports/symbols", json=bad, headers=alice).status_code == 422
    unknown = {"raw_symbol": "XX0000000000", "ticker": "ABI.BR"}
    assert (
        client.post("/api/statement-imports/symbols", json=unknown, headers=alice).status_code
        == 404
    )

    mapped = client.post("/api/statement-imports/symbols", json=mapping, headers=alice)
    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["rows_mapped"] >= 1 and mapped.json()["portfolio_ids"] == [pid]
    with SqliteState(settings.state.path) as state:
        tickers = {
            r[0]
            for r in state.sql(
                "SELECT ticker FROM broker_activities WHERE portfolio_id = ? AND raw_symbol = ?",
                [pid, ABI],
            )
        }
        total_after = float(
            state.sql(
                "SELECT total_value FROM portfolio_snapshots WHERE portfolio_id = ?"
                " AND source = 'sync'",
                [pid],
            )[0][0]
        )
        audit = state.sql("SELECT action FROM audit_log WHERE action = 'statement.map_symbol'")
    assert tickers == {"ABI.BR"}
    assert total_after == pytest.approx(total_before)
    assert audit
    view = client.get("/api/insights", params={"portfolio_id": pid}, headers=alice).json()
    assert view["uncovered"] == []
    # another person's rows are never touched
    other = client.post(
        "/api/statement-imports/symbols", json=mapping, headers=people["bob"]["headers"]
    )
    assert other.status_code == 404
