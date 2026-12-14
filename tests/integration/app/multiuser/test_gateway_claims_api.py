"""``/api/connections/gateways``: a person takes a spare IB Gateway for their
own IBKR login (REQ-EXEC-CONN-10). Nothing logs in anywhere."""

from __future__ import annotations

import pytest

from stonks.execution.brokers.ibkr.settings import IbkrBrokerConfig
from stonks.store.state import SqliteState
from tests.fixtures.paper import accept_documents
from tests.integration.app.stepup import allow_step_up

URL = "/api/connections/gateways"


@pytest.fixture
def spare(app, settings, people):
    allow_step_up(app)
    settings.brokers.ibkr = IbkrBrokerConfig.model_validate(
        {
            "gateways": {
                "shared": {"host": "gw0", "port": 4004, "mode": "paper"},
                "spare": {"host": "gw1", "port": 4004, "mode": "paper", "claimable": True},
            }
        }
    )
    with SqliteState(settings.state.path) as state:
        for name in ("alice", "bob"):
            accept_documents(state, people[name]["id"])


def test_a_person_takes_a_spare_gateway_and_nobody_else_sees_it(client, spare, people):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    assert client.get(URL).status_code == 401
    [free] = client.get(URL, headers=alice).json()
    assert (free["name"], free["yours"], free["account_mask"]) == ("spare", False, None)

    body = {"gateway": "spare", "account_id": "du1234567"}
    got = client.post(URL, json=body, headers=alice)
    assert got.status_code == 201, got.text
    assert (got.json()["yours"], got.json()["account_mask"]) == (True, "…4567")

    assert client.get(URL, headers=bob).json() == []
    taken = client.post(URL, json={**body, "account_id": "DU7654321"}, headers=bob)
    assert taken.status_code in (409, 422) and "DU1234567" not in taken.text

    def choices(headers) -> list[str]:
        providers = client.get("/api/connections/providers", headers=headers).json()
        return next((p["gateways"] for p in providers if p["name"] == "ibkr"), [])

    assert "spare" not in choices(people["ada"]["headers"])  # an admin may not use it either
    assert client.delete(f"{URL}/spare", headers=bob).status_code == 404
    assert client.delete(f"{URL}/spare", headers=alice).status_code == 204
    assert client.get(URL, headers=alice).json() == []  # an admin clears it first


def test_a_login_never_fits_in_the_request(client, spare, people):
    body = {"gateway": "spare", "account_id": "DU1234567", "password": "hunter2"}
    got = client.post(URL, json=body, headers=people["alice"]["headers"])
    assert got.status_code == 422 and "hunter2" not in got.text


def test_a_viewer_takes_no_gateway(client, spare, people):
    body = {"gateway": "spare", "account_id": "DU1234567"}
    assert client.post(URL, json=body, headers=people["vic"]["headers"]).status_code == 403
