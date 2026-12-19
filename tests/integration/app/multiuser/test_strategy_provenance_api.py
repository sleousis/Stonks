"""Who made a strategy and the code it was registered with, over the API
(REQ-STRAT-REG-16, REQ-STRAT-REG-17)."""

from __future__ import annotations

import hashlib
import sys

import pytest

from stonks.app.studio import USER_MODULE_PREFIX
from tests.integration.app.test_studio import GOOD_CODE, TREND


@pytest.fixture(autouse=True)
def _forget_user_modules():
    yield
    for name in [m for m in sys.modules if m.startswith(USER_MODULE_PREFIX)]:
        del sys.modules[name]


def _register(client, who, body: dict) -> str:
    made = client.post("/api/studio/drafts", json=body, headers=who["headers"])
    assert made.status_code == 201, made.text
    done = client.post(
        f"/api/studio/drafts/{made.json()['id']}/register", json={}, headers=who["headers"]
    )
    assert done.status_code == 200, done.text
    return done.json()["registered_strategy_id"]


def test_a_studio_strategy_names_its_maker_and_the_list_filters_by_maker(client, people):
    alice, bob = people["alice"], people["bob"]
    mine = _register(client, alice, {"name": "alice trend", "spec": TREND})
    theirs = _register(client, bob, {"name": "bob trend", "spec": TREND})

    detail = client.get(f"/api/strategies/{mine}", headers=alice["headers"]).json()
    assert detail["created_by"] == alice["id"]
    identity = detail["code_identity"]
    assert identity["kind"] == "package"
    assert identity["recorded_from"] == "registration"
    assert identity["source_hash"]

    listed = client.get(f"/api/strategies?created_by={alice['id']}", headers=bob["headers"]).json()
    assert [s["id"] for s in listed["items"]] == [mine]
    assert listed["total"] == 1
    starters = client.get("/api/strategies?created_by=starter", headers=bob["headers"]).json()
    assert theirs not in [s["id"] for s in starters["items"]]


def test_a_code_strategy_records_the_hash_of_its_code(client, people, settings):
    settings.api.allow_code_strategies = True
    alice = people["alice"]
    sid = _register(
        client,
        alice,
        {"name": "code up", "kind": "code", "source_code": GOOD_CODE, "spec": {"edge": 0.02}},
    )
    detail = client.get(f"/api/strategies/{sid}", headers=alice["headers"]).json()
    assert detail["created_by"] == alice["id"]
    module = detail["class_path"].split(":", 1)[0]
    stem = module.removeprefix(USER_MODULE_PREFIX + ".")
    from stonks.app.user_strategies import user_strategies_dir

    code = (user_strategies_dir(settings) / f"{stem}.py").read_bytes()
    assert detail["code_identity"] == {
        "kind": "user_code",
        "code_sha256": hashlib.sha256(code.replace(b"\r\n", b"\n")).hexdigest(),
    }
