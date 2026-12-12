"""Options backtests belong to the person who ran them (REQ-ADV-OPTBT-13):
another trader cannot see, list, read the result of or cancel one, and an
admin sees every one."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.services import Services
from tests.integration.app.test_api_options import seed_option_lake

BODY = {
    "strategy": "cash_secured_put",
    "underlyings": ["UP.US"],
    "start": "2026-01-02",
    "end": "2026-03-31",
    "validation": False,
}


@pytest.fixture
def app(settings, seeded, fake_source, auth):
    """The shared multi-user app over a lake with synthetic option chains."""
    seed_option_lake(settings.lake.path)
    settings.api.allowed_hosts = ["testserver"]
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    application = create_app(settings, services=svc)
    application.state.auth = auth
    return application


def _wait(client: TestClient, job_id: str, headers: dict[str, str]) -> dict:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}", headers=headers).json()
        if job["status"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish")


def _kind_ids(client: TestClient, headers: dict[str, str]) -> set[str]:
    page = client.get(
        "/api/jobs", params={"kind": "options_backtest", "limit": 200}, headers=headers
    ).json()
    return {j["id"] for j in page["items"]}


def test_only_the_owner_and_admins_see_an_options_backtest(client, people):
    alice, bob, ada = (people[n]["headers"] for n in ("alice", "bob", "ada"))
    started = client.post("/api/options/backtests", json=BODY, headers=bob)
    assert started.status_code == 202, started.text
    job_id = started.json()["id"]
    assert _wait(client, job_id, bob)["status"] == "succeeded"
    result = f"/api/options/backtests/{job_id}/result"

    # Bob, the owner, reads his result.
    assert client.get(result, headers=bob).status_code == 200
    assert job_id in _kind_ids(client, bob)

    # Alice, another trader: the job and its result read as missing.
    for url in (result, f"/api/jobs/{job_id}"):
        resp = client.get(url, headers=alice)
        assert resp.status_code == 404, (url, resp.text)
        assert "cash_secured_put" not in resp.text
    assert client.post(f"/api/jobs/{job_id}/cancel", headers=alice).status_code == 404
    assert job_id not in _kind_ids(client, alice)

    # Ada, an admin, sees every options backtest and its result.
    assert client.get(result, headers=ada).status_code == 200
    assert job_id in _kind_ids(client, ada)


def test_a_traders_own_options_backtests_are_listed_apart_from_others(client, people):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    mine = client.post("/api/options/backtests", json=BODY, headers=alice).json()["id"]
    theirs = client.post("/api/options/backtests", json=BODY, headers=bob).json()["id"]
    _wait(client, mine, alice)
    _wait(client, theirs, bob)
    assert _kind_ids(client, alice) == {mine}
    assert _kind_ids(client, bob) == {theirs}
