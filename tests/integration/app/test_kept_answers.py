"""What the store behind ``Idempotency-Key`` keeps (REQ-API-WRITE-2): never
an answer that shows a secret once, and never a plain hash of a request."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from stonks.api.deps import SHOWN_ONCE
from stonks.app.idempotency import IdempotencyStore, Stored, fingerprint
from stonks.store.state import SqliteState
from tests.integration.app.test_api_auth import (  # noqa: F401 - fixtures
    _client,
    _sign_in,
    app,
    auth,
    box,
)
from tests.integration.app.test_api_permissions import _api_routes
from tests.integration.auth.helpers import PASSWORD

#: Fields that hold a secret in an answer.
SECRET_FIELDS = {"token", "secret", "otpauth_uri", "recovery_codes", "csrf_token", "events_url"}
#: Answers whose secret is inside a link or a code with a plain field name.
SECRET_LINKS = {
    "createCalendarFeed",
    "startCalendarPush",
    "startConnectionPortal",
    "createTelegramLinkCode",
    "inviteUser",
    "reinviteUser",
    "sendDraftCopy",
}


@pytest.fixture
def owner(app, auth) -> Iterator[Any]:  # noqa: F811
    auth.bootstrap_admin("owner@example.com", PASSWORD)
    with _client(app) as c:
        c.headers.update(_sign_in(c, "owner@example.com")["csrf"])
        yield c


def _kept(settings) -> str:
    """Every kept answer, as one text."""
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT body FROM idempotency_keys WHERE body IS NOT NULL")
    return b" ".join(bytes(r["body"]) for r in rows).decode()


def test_a_secret_shown_once_is_never_kept(settings, owner):
    def post(path, key, body=None):
        return owner.post(path, json=body, headers={"Idempotency-Key": key})

    wanted = {"name": "t", "scopes": ["read"]}
    token = post("/api/auth/tokens", "token-1", wanted)
    codes = post("/api/auth/recovery-codes", "codes-1")
    feed = post("/api/calendars/feed", "feed-1")
    for r in (token, codes, feed):
        assert r.is_success, r.text
        assert r.headers["Cache-Control"] == "no-store"
    kept = _kept(settings)
    assert token.json()["token"] not in kept
    assert feed.json()["path"].rsplit("/", 1)[-1] not in kept
    assert not any(code in kept for code in codes.json()["recovery_codes"])

    # A repeat still acts only once, and says so.
    repeat = post("/api/auth/tokens", "token-1", wanted)
    assert repeat.status_code == 409 and repeat.json()["code"] == "conflict"
    assert len(owner.get("/api/auth/tokens").json()["items"]) == 1
    outcome = owner.get("/api/requests/token-1").json()
    assert (outcome["state"], outcome["status"], outcome["body"]) == ("done", 201, None)

    # A refusal holds no secret: it is kept and answered as before.
    refused = post("/api/auth/tokens", "token-2", {"name": "t", "scopes": ["nope"]})
    assert refused.status_code == 422
    again = post("/api/auth/tokens", "token-2", {"name": "t", "scopes": ["nope"]})
    assert again.json() == refused.json() and again.headers["Idempotent-Replayed"] == "true"


def _fields(schema: dict[str, Any], schemas: dict[str, Any], seen: frozenset[str]) -> set[str]:
    if ref := schema.get("$ref"):
        name = ref.rsplit("/", 1)[-1]
        return set() if name in seen else _fields(schemas[name], schemas, seen | {name})
    out = set(schema.get("properties", {}))
    parts = [*schema.get("properties", {}).values()]
    if "items" in schema:
        parts.append(schema["items"])
    for key in ("anyOf", "allOf", "oneOf"):
        parts += schema.get(key, [])
    for part in parts:
        out |= _fields(part, schemas, seen)
    return out


def test_every_post_that_answers_with_a_secret_is_marked(app):  # noqa: F811
    spec = app.openapi()
    showing = set()
    for operations in spec["paths"].values():
        operation = operations.get("post")
        if operation is None:
            continue
        for status, answer in operation["responses"].items():
            schema = answer.get("content", {}).get("application/json", {}).get("schema", {})
            found = _fields(schema, spec["components"]["schemas"], frozenset())
            if status.startswith("2") and found & SECRET_FIELDS:
                showing.add(operation["operationId"])
    marked = {
        route.operation_id
        for route in _api_routes(app.routes)
        if any(dep.call is SHOWN_ONCE.dependency for dep in route.dependant.dependencies)
    }
    assert "createApiToken" in showing
    assert showing | SECRET_LINKS == marked


# ---- the fingerprint ------------------------------------------------------------------


@pytest.fixture
def store(state, tmp_path) -> IdempotencyStore:
    return IdempotencyStore(lambda: tmp_path / "state.sqlite", hours=lambda: 24)


def _fingerprints(state) -> list[str]:
    return [r["fingerprint"] for r in state.sql("SELECT fingerprint FROM idempotency_keys")]


def test_the_stored_fingerprint_is_salted_and_still_tells_requests_apart(store, state):
    fp = fingerprint("POST", "/api/auth/password?", b'{"new_password": "hunter2"}')
    for user in ("a", "b"):
        assert store.claim(user, "k", fp) == "new"
        store.finish(user, "k", 200, "application/json", b"{}")
    stored = _fingerprints(state)
    assert len(set(stored)) == 2  # the same request, two salts
    assert not any(fp in kept for kept in stored)
    assert isinstance(store.claim("a", "k", fp), Stored)
    assert store.claim("a", "k", fingerprint("POST", "/x?", b"")) == "mismatch"
