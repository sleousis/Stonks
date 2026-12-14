"""A trader puts a lab result on trial without an admin, and is its author
(Owner S10: REQ-LAB-ROLE-2, REQ-STRAT-STUDIO-9, REQ-LAB-XAREA-7)."""

from __future__ import annotations

import pytest

from tests.integration.app.test_lab_run_options import _FixedTest, _request
from tests.integration.app.test_studio import TREND


@pytest.fixture(autouse=True)
def passing(monkeypatch):
    import stonks.app.lab as lab_module

    monkeypatch.setattr(
        lab_module, "build_survival_test", lambda name, options=None, **_: _FixedTest(name, True)
    )


def _finished(app, job: dict) -> dict:
    done = app.state.services.jobs.wait(job["id"], timeout=120)
    assert done.status == "succeeded", done.error
    return done.result


def test_a_trader_registers_a_lab_run_and_owns_the_result(app, client, people):
    body = _request(register_strategy=True).model_dump(mode="json")
    vic = client.post("/api/lab/runs", json=body, headers=people["vic"]["headers"])
    assert vic.status_code == 403

    alice = people["alice"]["headers"]
    job = client.post("/api/lab/runs", json=body, headers=alice)
    assert job.status_code == 202, job.text
    sid = _finished(app, job.json())["registered_strategy_id"]
    url = f"/api/strategies/{sid}"
    mine = client.get(url, headers=alice).json()
    assert (mine["status"], mine["author"], mine["can_manage"]) == ("shadow", "alice", True)
    assert client.get(url, headers=people["bob"]["headers"]).json()["can_manage"] is False


def test_a_trader_registers_from_a_studio_lab_run(app, client, people):
    alice = people["alice"]["headers"]
    draft = client.post(
        "/api/studio/drafts", json={"name": "Trend", "spec": TREND}, headers=alice
    ).json()
    body = _request(register_strategy=True).model_dump(mode="json", exclude={"strategy"})
    job = client.post(f"/api/studio/drafts/{draft['id']}/lab-runs", json=body, headers=alice)
    assert job.status_code == 202, job.text
    sid = _finished(app, job.json())["registered_strategy_id"]
    assert client.get(f"/api/strategies/{sid}", headers=alice).json()["can_manage"] is True
