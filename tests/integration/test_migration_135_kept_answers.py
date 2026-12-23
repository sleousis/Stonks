"""Migration 135: answers kept for a repeated ``Idempotency-Key`` before
one-time secrets were left out are cleared, and so are the plain hashes of
their requests (REQ-API-WRITE-2)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from stonks.app.idempotency import IdempotencyStore, Stored
from stonks.store import state as state_module
from stonks.store.state import SqliteState


def test_the_migration_clears_kept_answers_and_plain_fingerprints(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite"
    real = state_module.migration_files
    monkeypatch.setattr(
        state_module, "migration_files", lambda d: [f for f in real(d) if f[0] < 135]
    )
    fp = hashlib.sha256(b"x").hexdigest()
    now = datetime.now(UTC).isoformat(timespec="seconds")
    secret = "stk_" + "a1b2" * 12
    rows = [
        ("made", 201, "application/json", b'{"token": "%s"}' % secret.encode()),
        ("refused", 409, "application/problem+json", b'{"code": "conflict"}'),
        ("running", None, None, None),
    ]
    with SqliteState(path) as old:
        old.migrate()
        for key, status, kind, body in rows:
            old.execute(
                "INSERT INTO idempotency_keys (user_id, key, fingerprint, status, content_type,"
                " body, created_at) VALUES ('u', ?, ?, ?, ?, ?, ?)",
                [key, fp, status, kind, body, now],
            )
    monkeypatch.setattr(state_module, "migration_files", real)
    with SqliteState(path) as new:
        new.migrate()
        found = {r["fingerprint"] for r in new.sql("SELECT fingerprint FROM idempotency_keys")}
        assert found == {""}
    assert secret.encode() not in path.read_bytes()  # not in a freed page either

    store = IdempotencyStore(lambda: path, hours=lambda: 24)
    # A request from before the update still never runs twice.
    made = store.claim("u", "made", fp)
    assert isinstance(made, Stored) and made.shown_once and made.status == 201
    refused = store.claim("u", "refused", fp)
    assert isinstance(refused, Stored) and refused.body == b'{"code": "conflict"}'
    assert store.claim("u", "running", fp) == "running"
