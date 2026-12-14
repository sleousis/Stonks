"""REQ-API-DOCS-4: every flow in the REST examples works as written."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest

from stonks.api.examples import FLOWS, Flow
from stonks.app.manual_orders import ManualOrdersService
from tests.integration.app.multiuser.conftest import bearer
from tests.integration.app.multiuser.test_manual_orders_api import _book

#: The sample tickers stand in for two names the test lake holds.
TICKERS = {"AAPL.US": "UP.US", "MSFT.US": "FLAT.US"}


def _local(value):
    if isinstance(value, dict):
        return {k: _local(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_local(v) for v in value]
    return TICKERS.get(value, value) if isinstance(value, str) else value


@pytest.mark.parametrize("flow", FLOWS, ids=lambda f: f.slug)
def test_the_flow_works_with_only_the_scopes_it_names(
    app, client, auth, people, settings, flow: Flow
):
    services = app.state.services
    services.manual_orders = ManualOrdersService(
        services.context, clock=lambda: datetime(2026, 4, 2, 15, 0, tzinfo=UTC)
    )
    alice = people["alice"]
    _book(settings, alice["id"])
    headers = bearer(auth, alice["id"], alice["role"], list(flow.scopes))
    names: dict[str, str] = {}
    for step in flow.steps:
        path = step.path.format(**names)
        for _ in range(300):
            answer = client.request(
                step.method,
                path,
                params=step.query,
                json=_local(step.body) if step.body else None,
                headers=headers,
            )
            assert answer.is_success, f"{step.method} {path}: {answer.text}"
            seen = answer.json()
            # "Repeat every few seconds" until the job ends.
            if step.path != "/api/jobs/{job_id}" or seen["status"] not in ("queued", "running"):
                break
            time.sleep(0.1)
        assert set(step.fields) <= set(seen), path
        if step.path == "/api/lab/backtests":
            names["job_id"] = seen["id"]
        if step.path == "/api/jobs/{job_id}":
            assert seen["status"] == "succeeded", seen["error"]
        if step.path.startswith("/api/orders/manual"):
            assert seen["live"] is False
            assert seen["status"] in ("preview", "filled"), seen
    if flow.slug == "place-a-paper-order":
        assert len(seen["items"]) == 1
