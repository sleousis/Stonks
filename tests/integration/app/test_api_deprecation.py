"""Deprecated routes and fields: marked in the contract, answered with the
``Deprecation`` and ``Sunset`` headers, kept for a minor release
(REQ-API-CONTRACT-6)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import Role
from stonks.api.openapi import render_openapi
from stonks.app.deprecation import DEPRECATED_FIELDS, DEPRECATED_OPERATIONS
from stonks.security import KeyRing, SecretBox, generate_key
from tests.integration.app.conftest import AUTH, REMOTE
from tests.integration.auth.helpers import add_user, make_service, session_principal


@pytest.fixture
def api(app):
    with TestClient(app, client=REMOTE) as c:
        yield c


@pytest.fixture
def personal(api, app, settings) -> dict[str, str]:
    """A personal token: the shared ``STONKS_API_TOKEN`` is deprecated
    itself, so every answer to it has a ``Deprecation`` header."""
    auth = make_service(
        settings.state.path,
        legacy=AUTH["Authorization"].removeprefix("Bearer "),
        box=SecretBox(KeyRing.parse(f"k1:{generate_key()}")),
        clock=lambda: datetime.now(UTC),
    )
    app.state.auth = auth
    uid = add_user(settings.state.path, "trader@example.com", Role.TRADER)
    _, token = auth.create_token(
        session_principal(uid, Role.TRADER), name="t", scopes=["read", "trade"]
    )
    return {"Authorization": f"Bearer {token}"}


def _contract() -> tuple[set[str], set[str]]:
    spec = json.loads(render_openapi())
    operations = {
        op["operationId"]
        for item in spec["paths"].values()
        for op in item.values()
        if isinstance(op, dict) and op.get("deprecated")
    }
    fields = {
        name
        for schema in spec["components"]["schemas"].values()
        for name, prop in (schema.get("properties") or {}).items()
        if isinstance(prop, dict) and prop.get("deprecated")
    }
    return operations, fields


def test_every_deprecation_in_the_contract_has_a_row_and_back():
    operations, fields = _contract()
    assert operations == set(DEPRECATED_OPERATIONS)
    assert fields == set(DEPRECATED_FIELDS)


def _minor(version: str) -> tuple[int, int]:
    major, minor, *_ = (int(x) for x in version.split("."))
    return major, minor


@pytest.mark.parametrize(
    ("name", "row"), [*DEPRECATED_OPERATIONS.items(), *DEPRECATED_FIELDS.items()]
)
def test_a_deprecation_stays_for_at_least_one_minor_release(name, row):
    since, remove = _minor(row.since_version), _minor(row.remove_in)
    assert remove > since, f"{name}: remove_in must be a later minor release"
    assert row.sunset > row.since, name


@pytest.mark.parametrize("credential", ["shared", "personal"])
def test_a_deprecated_route_answers_with_the_headers(api, personal, credential):
    resp = api.post(
        "/api/assistant/conversations/c_missing/actions/a_missing",
        json={"approve": False},
        headers=AUTH if credential == "shared" else personal,
    )
    # Whatever the answer, the route is deprecated and says so.
    since = DEPRECATED_OPERATIONS["decideAssistantAction"].since
    expected = int(datetime(since.year, since.month, since.day, tzinfo=UTC).timestamp())
    assert resp.headers["Deprecation"] == f"@{expected}"
    assert resp.headers["Sunset"] == "Wed, 30 Jun 2027 00:00:00 GMT"
    assert 'rel="successor-version"' in resp.headers["Link"]


def test_a_current_route_has_no_deprecation_header(api, personal):
    resp = api.get("/api/strategies", headers=personal)
    assert resp.status_code == 200
    assert "Deprecation" not in resp.headers
    assert "Sunset" not in resp.headers


def test_sending_a_deprecated_field_answers_with_the_headers(api, personal):
    old = api.post(
        "/api/halts/kill",
        json={"scope": "user", "flatten": True, "reason": "old client"},
        headers=personal,
    )
    assert old.status_code == 201, old.text
    assert old.json()["halt"] == "buys"
    assert old.headers["Deprecation"].startswith("@")
    assert "Sunset" in old.headers
    assert "Link" not in old.headers  # the successor is a field, not a path
    new = api.post(
        "/api/halts/kill",
        json={"scope": "user", "buys_only": True, "reason": "new client"},
        headers=personal,
    )
    assert new.status_code == 201, new.text
    assert "Deprecation" not in new.headers
