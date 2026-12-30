"""AS-17: every list route answers one shape, ``{items, total, limit, offset}``,
and takes ``limit`` and ``offset``. Only fixed catalogs (a handful of
entries that never grow with use) stay plain lists."""

from __future__ import annotations

import json

import pytest

from stonks.api.openapi import render_openapi
from tests.integration.app.test_api import AUTH

#: Reference lists whose size is set by the code, not by use.
CATALOGS = {
    # One row per block of one draft with a newer version, at most 100 blocks.
    "/api/studio/drafts/{draft_id}/upgrades",
    "/api/catalog/strategies",
    "/api/catalog/intervals",
    "/api/catalog/asset-classes",
    "/api/connections/providers",
    # The IB Gateways in the admin's settings: a handful, set by the deploy.
    "/api/connections/gateways",
    "/api/lab/survival-tests",
    "/api/lab/survival-presets",
    "/api/lab/cost-models",
    "/api/lab/objectives",
    "/api/lab/tuners",
    "/api/sources",
    "/api/studio/templates",
    "/api/calendars/alert-kinds",
    "/api/screener/metrics",
    "/api/screener/presets",
    "/api/options/strategies",
    "/api/options/structures",
    "/api/statement-imports/presets",
    "/api/market/indices",
    # assistant: code-set starters, and lists the service caps (skills per
    # person, newest skill versions, newest eval cases)
    "/api/assistant/starters",
    "/api/assistant/skills",
    "/api/assistant/skills/{skill_id}/versions",
    "/api/assistant/admin/cases",
    # The suggested orders of one chat, read whole by the open chat every
    # few seconds (CHAT-GENUI-19). Bounded by that chat, whose detail route
    # also answers its messages whole.
    "/api/assistant/conversations/{conversation_id}/suggested-orders",
    # A lookup the alerts, drafts, jobs and watchlists pages read whole to
    # mark what a chat created (CHAT-TOOL-10). The service caps it at 1000.
    "/api/assistant/created-objects",
    # The person's saved memories, capped per person (CHAT-MEM-12).
    "/api/assistant/memories",
    # One row per quota kind and per notice: set by the code, not by use.
    "/api/account/quotas",
    "/api/auth/consents",
    # One row per push provider and per forecaster module: set by the code.
    "/api/calendars/push",
    "/api/charts/forecast-models",
    "/api/lab/forecasters",
    # The calendars the person can write to at Google: a short list Google
    # returns whole, never paged.
    "/api/calendars/push/calendars",
    # One row per channel that sent the person something: set by the code.
    "/api/notifications/channels/health",
    # One row per scheduled job that fills the lake: set by the config.
    "/api/data/jobs",
    # One row per retention rule: set by the code (docs/retention.md).
    "/api/ops/retention",
    # At most 3 screenshots per trade review (a trigger caps them), and at
    # most one day note per trading day, asked for by month.
    "/api/journal/trades/{trade_id}/images",
    "/api/journal/days",
    # At most 2000 notes on tickers and playbooks per person (the store caps
    # them), filtered by subject in the console (CHAT-MSG-10).
    "/api/journal/notes",
    # One recorded eval per model, for the admin picking a default model.
    "/api/assistant/admin/eval-candidates",
    # At most 50 saved column mappings per person (the service caps them).
    "/api/statement-imports/mappings",
    # One row per day of the asked window, at most 366 (the route caps it).
    "/api/data/quality/days",
    # The newest check of each built-in idea: one row per idea, set by the code.
    "/api/ideas/checks",
}

#: Record lists that were plain lists before AS-17 (a route with no id in
#: its path, readable by the default admin with no setup).
PAGED = [
    "/api/auth/tokens",
    "/api/auth/users",
    "/api/backups",
    "/api/connections",
    "/api/halts",
    "/api/push/subscriptions",
    "/api/portfolios",
    "/api/portfolios/trading-modes",
    "/api/retirement-choices",
    "/api/subscriptions",
    "/api/universes",
    "/api/universes/exchanges",
]


def _list_routes() -> dict[str, dict]:
    spec = json.loads(render_openapi())
    out = {}
    for path, ops in spec["paths"].items():
        get = ops.get("get")
        if not get:
            continue
        schema = get["responses"].get("200", {}).get("content", {})
        schema = schema.get("application/json", {}).get("schema", {})
        out[path] = {"schema": schema, "params": {p["name"] for p in get.get("parameters", [])}}
    return out


def test_only_catalogs_answer_a_plain_list():
    plain = {p for p, r in _list_routes().items() if r["schema"].get("type") == "array"}
    assert plain == CATALOGS


def test_every_paged_route_takes_limit_and_offset():
    spec = json.loads(render_openapi())
    for path, route in _list_routes().items():
        ref = route["schema"].get("$ref", "")
        if not ref.split("/")[-1].startswith("Page_"):
            continue
        props = spec["components"]["schemas"][ref.split("/")[-1]]["properties"]
        assert set(props) >= {"items", "total", "limit", "offset"}, path
        assert {"limit", "offset"} <= route["params"], path


@pytest.mark.parametrize("path", PAGED)
def test_record_lists_answer_a_page(client, path):
    resp = client.get(path, headers=AUTH, params={"limit": 1, "offset": 0})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"items", "total", "limit", "offset"}
    assert body["limit"] == 1 and body["offset"] == 0
    assert len(body["items"]) <= 1 and body["total"] >= len(body["items"])


def test_strategy_history_answers_a_page(client, seeded):
    sid = next(iter(client.get("/api/strategies", headers=AUTH).json()["items"]))["id"]
    body = client.get(f"/api/strategies/{sid}/history", headers=AUTH).json()
    assert set(body) == {"items", "total", "limit", "offset"}


def test_a_page_slices_and_counts_the_whole_list(client):
    for name in ("one", "two", "three"):
        created = client.post(
            "/api/universes",
            json={"id": f"pg-{name}", "kind": "list", "spec": {"tickers": ["AAPL.US"]}},
            headers=AUTH,
        )
        assert created.status_code in (200, 201), created.text
    first = client.get("/api/universes", headers=AUTH, params={"limit": 2}).json()
    rest = client.get("/api/universes", headers=AUTH, params={"limit": 2, "offset": 2}).json()
    assert first["total"] == rest["total"] >= 3
    ids = [u["id"] for u in first["items"] + rest["items"]]
    assert len(ids) == len(set(ids)) and {"pg-one", "pg-two", "pg-three"} <= set(ids)


@pytest.mark.parametrize(
    "path",
    [
        "/api/statement-imports",
        "/api/portfolios/pf_default/cash-flows",
        "/api/tca/journal",
        "/api/journal/trades",
        "/api/jobs",
    ],
)
def test_a_page_above_the_cap_is_clamped_not_refused(client, settings, path):
    """REQ-BOOKS-LIM-3: a list pages at ``max_page_size`` (500) at most, and
    a bigger request gets the capped page instead of an error."""
    cap = settings.api.max_page_size
    resp = client.get(path, headers=AUTH, params={"limit": cap * 20})
    assert resp.status_code == 200, resp.text
    assert resp.json()["limit"] == cap
