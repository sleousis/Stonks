"""Deprecated routes and fields: marked in the contract, answered with the
``Deprecation`` and ``Sunset`` headers, kept for a minor release
(REQ-API-CONTRACT-6)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from stonks.api.openapi import render_openapi
from stonks.app.deprecation import DEPRECATED_FIELDS, DEPRECATED_OPERATIONS
from tests.integration.app.conftest import AUTH, REMOTE


@pytest.fixture
def api(app):
    with TestClient(app, client=REMOTE) as c:
        yield c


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


def test_a_deprecated_route_answers_with_the_headers(api):
    resp = api.post(
        "/api/assistant/conversations/c_missing/actions/a_missing",
        json={"approve": False},
        headers=AUTH,
    )
    # Whatever the answer, the route is deprecated and says so.
    since = DEPRECATED_OPERATIONS["decideAssistantAction"].since
    expected = int(datetime(since.year, since.month, since.day, tzinfo=UTC).timestamp())
    assert resp.headers["Deprecation"] == f"@{expected}"
    assert resp.headers["Sunset"] == "Wed, 30 Jun 2027 00:00:00 GMT"
    assert 'rel="successor-version"' in resp.headers["Link"]


def test_a_current_route_has_no_deprecation_header(api):
    resp = api.get("/api/strategies", headers=AUTH)
    assert resp.status_code == 200
    assert "Deprecation" not in resp.headers
    assert "Sunset" not in resp.headers


def test_sending_a_deprecated_field_answers_with_the_headers(api):
    old = api.post(
        "/api/halts/kill",
        json={"scope": "user", "flatten": True, "reason": "old client"},
        headers=AUTH,
    )
    assert old.status_code == 201, old.text
    assert old.json()["buys_only"] is True
    assert old.headers["Deprecation"].startswith("@")
    assert "Sunset" in old.headers
    assert "Link" not in old.headers  # the successor is a field, not a path
    new = api.post(
        "/api/halts/kill",
        json={"scope": "user", "buys_only": True, "reason": "new client"},
        headers=AUTH,
    )
    assert new.status_code == 201, new.text
    assert "Deprecation" not in new.headers
