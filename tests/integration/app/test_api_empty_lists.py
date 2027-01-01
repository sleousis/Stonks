"""REQ-API-CORE-17: a list with no matches answers 200 with empty ``items``
and ``total`` 0. 404 is only for a missing id. The rule walks the contract:
every paged route without an id in its path is read on a fresh workspace
(empty lake, empty state), where it has nothing to list."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.api.openapi import render_openapi
from tests.integration.app.test_api import AUTH, LOOPBACK

#: Paged routes that list something on a fresh workspace by design, with
#: what. Each still answers 200 with a page whose total counts its items.
NOT_EMPTY_WHEN_FRESH: dict[str, str] = {
    "/api/auth/users": "the owner account",
    "/api/people": "the owner account",
    "/api/auth/toolsets": "the built-in tool sets",
    "/api/portfolios": "the default portfolio",
    "/api/portfolios/trading-modes": "the default portfolio",
    "/api/symbol-changes": "the symbol changes bundled with the app",
}

#: Paged routes this token cannot read on a fresh workspace, with why. Their
#: empty case is read in their own tests.
NOT_READ_HERE: dict[str, str] = {
    "/api/account/exports": "needs a signed-in browser session",
    "/api/audit/me": "needs a signed-in browser session",
    "/api/auth/passkeys": "needs a signed-in browser session",
    "/api/auth/sessions": "needs a signed-in browser session",
    "/api/assistant/model/switches": "needs a configured assistant model",
    # Its empty case: multiuser/test_studio_proposals_api.py.
    "/api/studio/proposals": "needs the draft it asks about",
}


def _paged_routes_without_ids() -> list[str]:
    spec = json.loads(render_openapi())
    schemas = spec["components"]["schemas"]
    out = []
    for path, ops in spec["paths"].items():
        get = ops.get("get")
        if get is None or "{" in path:
            continue
        content = get["responses"].get("200", {}).get("content", {})
        ref = content.get("application/json", {}).get("schema", {}).get("$ref", "")
        name = ref.split("/")[-1]
        if name.startswith("Page_") and {"items", "total"} <= set(schemas[name]["properties"]):
            out.append(path)
    return sorted(out)


PAGED = _paged_routes_without_ids()


@pytest.fixture(scope="module")
def fresh(tmp_path_factory):
    from tests.integration.app.conftest import API_TOKEN, make_fake_source, make_settings

    mp = pytest.MonkeyPatch()
    mp.setenv("STONKS_API_TOKEN", API_TOKEN)  # before the settings read it
    settings = make_settings(tmp_path_factory.mktemp("fresh"))
    settings.api.allowed_hosts = ["testserver"]
    source = make_fake_source()
    app = create_app(settings, source_factory=lambda: source)
    with TestClient(app, client=LOOPBACK) as client:
        yield client
    mp.undo()


def test_the_rule_reads_every_paged_list():
    assert len(PAGED) > 40
    assert set(NOT_EMPTY_WHEN_FRESH) | set(NOT_READ_HERE) <= set(PAGED)


@pytest.mark.parametrize("path", [p for p in PAGED if p not in NOT_READ_HERE])
def test_an_empty_list_answers_200_with_no_items(fresh, path):
    resp = fresh.get(path, headers=AUTH)
    assert resp.status_code == 200, f"{path}: {resp.status_code} {resp.text[:300]}"
    body = resp.json()
    if path in NOT_EMPTY_WHEN_FRESH:
        assert body["total"] == len(body["items"]), path
    else:
        assert body["items"] == [] and body["total"] == 0, f"{path}: {body}"
