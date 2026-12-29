"""Sealed records over the API (docs/requirements/lead.md, Gap 1): your own
only, published by nobody but the portfolio's owner in a signed-in browser
(REQ-LEAD-PUB-1), and publishing opens nothing here (REQ-LEAD-PUB-3)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import PortfolioRepository, Scope
from stonks.api.deps import current_principal, require_token
from stonks.core.clock import FixedClock
from stonks.records import declare_record, list_entries, seal_due
from stonks.records.timestamps import set_outside_timestamps
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import session_principal

LABEL = "Slow trend"
TODAY = datetime.now(UTC).date()


@pytest.fixture(autouse=True)
def public_dir(tmp_path, settings):
    folder = tmp_path / "public"
    folder.mkdir()
    settings.records.publish.folder = str(folder)
    settings.records.publish.base_url = "https://records.example.org"
    return folder


@pytest.fixture
def record(settings, people):
    """Alice's record: five sessions, sealed and stamped."""
    start = TODAY - timedelta(days=9)
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=people["alice"]["id"], role=people["alice"]["role"])
        pid = PortfolioRepository(state).create(scope, name="House", kind="broker").id
        for i in range(-1, 5):
            day = (start + timedelta(days=i)).isoformat()
            state.execute(
                "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
                " total_value, portfolio_id, source) VALUES (NULL, ?, ?, ?, '{}', ?, ?, 'tick')",
                [day, f"{day}T21:00:00Z", 5000.0 + i, 5000.0 + i, pid],
            )
        at = datetime.combine(start - timedelta(days=1), datetime.min.time(), UTC)
        found = declare_record(
            state, portfolio_id=pid, name="Secret name", benchmark="UP.US", start_date=start,
            versions={"bah_active": "v1"}, rules={}, actor="user:t", clock=FixedClock(at),
        )  # fmt: skip
        seal_due(state, found.id, start + timedelta(days=4))
        set_outside_timestamps(state, found.id, on=True, actor="user:t")
        newest = list_entries(state, found.id)[-1]
        state.execute(
            "INSERT INTO record_timestamps (record_id, seq, public_hash, service, ok, receipt,"
            " attempted_at) VALUES (?, ?, ?, 'opentimestamps', 1, 'QUJD', ?)",
            [found.id, newest.seq, newest.public_hash, datetime.now(UTC).isoformat()],
        )
    return found


def _as(client: TestClient, person: dict, **kw) -> TestClient:
    """The client as this person in a browser session, with a fresh second
    factor by default."""
    who = session_principal(person["id"], person["role"], **kw)
    client.app.dependency_overrides[current_principal] = lambda: who
    client.app.dependency_overrides[require_token] = lambda: None
    return client


def _signed_out(client: TestClient) -> TestClient:
    client.app.dependency_overrides.clear()
    return client


def _open_gate(client, people):
    ada = _as(client, people["ada"])
    check = {"kind": "legal_check", "done_on": TODAY.isoformat(), "passed": True, "note": "n"}
    assert ada.post("/api/records/publishing/checks", json=check).status_code == 200
    on = ada.put("/api/records/publishing/switch", json={"on": True})
    assert on.status_code == 200, on.text
    assert on.json()["open"] is True


def _files(client, record):
    return client.get(f"/api/records/{record.id}/public-files", params={"label": LABEL})


def _publish(client, record, files_hash):
    return client.post(
        f"/api/records/{record.id}/publish", json={"label": LABEL, "files_hash": files_hash}
    )


def test_the_owner_reads_the_record_and_nobody_else(client, people, record):
    url = f"/api/portfolios/{record.portfolio_id}/records"
    [view] = client.get(url, headers=people["alice"]["headers"]).json()["items"]
    assert view["id"] == record.id and view["sessions"] == 5
    assert view["reports_after_sessions"] == [20, 60, 120, 252]
    assert view["progress"]["sessions_needed"] == 252 and view["progress"]["full"] is False
    assert view["timestamps"]["on"] is True and view["publication"] is None
    for other in ("bob", "vic", "ada"):
        headers = people[other]["headers"]
        assert client.get(url, headers=headers).status_code == 404
        got = client.get(f"/api/records/{record.id}/public-files", params={"label": LABEL},
                         headers=headers)  # fmt: skip
        assert got.status_code == 404
        off = client.put(f"/api/records/{record.id}/timestamps", json={"on": False},
                         headers=headers)  # fmt: skip
        assert off.status_code == (403 if other == "vic" else 404)


def test_the_owner_publishes_exactly_the_files_shown(client, people, record, public_dir):
    alice = _as(client, people["alice"])
    shown = _files(alice, record)
    assert shown.status_code == 200, shown.text
    assert list(public_dir.iterdir()) == []
    off = _publish(alice, record, shown.json()["files_hash"])
    assert off.status_code == 409 and "publishing is off" in off.text

    _open_gate(client, people)
    alice = _as(client, people["alice"])
    stale = _publish(alice, record, "0" * 64)
    assert stale.status_code == 409 and "changed since you looked" in stale.text
    done = _publish(alice, record, shown.json()["files_hash"])
    assert done.status_code == 200, done.text
    view = done.json()["publication"]
    assert view["public"] and view["address"] == f"https://records.example.org/{record.id}/"
    on_disk = {p.name: p.read_text("utf-8") for p in (public_dir / record.id).iterdir()}
    [person] = public_dir.glob("person_*")
    on_disk |= {f"person/{p.name}": p.read_text("utf-8") for p in person.iterdir()}
    assert on_disk == {f["name"]: f["content"] for f in shown.json()["files"]}

    gone = alice.post(f"/api/records/{record.id}/withdraw")
    assert gone.status_code == 200 and gone.json()["publication"]["public"] is False
    assert {p.name for p in (public_dir / record.id).iterdir()} == {"index.html", "index.el.html"}


def test_nobody_but_the_owner_in_a_browser_publishes(client, people, record, public_dir):
    _open_gate(client, people)
    files_hash = _files(_as(client, people["alice"]), record).json()["files_hash"]
    for other in ("bob", "ada"):
        assert _publish(_as(client, people[other]), record, files_hash).status_code == 404
    assert _publish(_as(client, people["vic"]), record, files_hash).status_code == 403
    stale = _publish(_as(client, people["alice"], mfa_fresh=False), record, files_hash)
    assert stale.status_code in {401, 403}
    _signed_out(client)
    for headers in (people["alice"]["headers"], people["ada"]["headers"]):  # API tokens
        got = client.post(f"/api/records/{record.id}/publish", headers=headers,
                          json={"label": LABEL, "files_hash": files_hash})  # fmt: skip
        assert got.status_code == 403
    assert list(public_dir.iterdir()) == []


def test_only_an_admin_with_a_fresh_factor_holds_the_gate(client, people, record):
    check = {"kind": "legal_check", "done_on": TODAY.isoformat(), "passed": True, "note": "secret"}
    alice = _as(client, people["alice"])
    assert alice.post("/api/records/publishing/checks", json=check).status_code == 403
    assert alice.put("/api/records/publishing/switch", json={"on": True}).status_code == 403
    ada = _as(client, people["ada"])
    refused = ada.put("/api/records/publishing/switch", json={"on": True})
    assert refused.status_code == 409 and "legal check" in refused.text
    assert ada.post("/api/records/publishing/checks", json=check).status_code == 200
    assert ada.get("/api/records/publishing").json()["legal_check"]["note"] == "secret"
    seen = _as(client, people["alice"]).get("/api/records/publishing").json()
    assert seen["legal_check"]["passed"] is True and seen["legal_check"]["note"] is None


def test_a_label_that_says_too_much_is_refused(client, people, record):
    alice = _as(client, people["alice"])
    got = alice.get(f"/api/records/{record.id}/public-files", params={"label": "EUR 5,000 start"})
    assert got.status_code == 422


def test_a_public_record_opens_nothing_in_stonks(client, people, record):
    """REQ-LEAD-PUB-3: every records route asks for sign-in, before and after."""
    _open_gate(client, people)
    alice = _as(client, people["alice"])
    assert _publish(alice, record, _files(alice, record).json()["files_hash"]).status_code == 200
    nobody = _signed_out(client)
    for path in (
        f"/api/portfolios/{record.portfolio_id}/records",
        f"/api/records/{record.id}/public-files?label=x",
        "/api/records/publishing",
    ):
        assert nobody.get(path).status_code == 401
    for path in (f"/{record.id}/", f"/{record.id}/record.json", f"/records/{record.id}"):
        assert LABEL not in nobody.get(path).text


def test_the_index_line_waits_for_the_data_vendor(client, people, record):
    alice = _as(client, people["alice"])
    assert _files(alice, record).json()["index_shown"] is False
    ada = _as(client, people["ada"])
    agreed = {"kind": "data_agreement", "done_on": TODAY.isoformat(), "passed": True, "note": "n"}
    assert ada.post("/api/records/publishing/checks", json=agreed).json()["index_allowed"] is True
    assert _files(_as(client, people["alice"]), record).json()["index_shown"] is True


def test_the_owner_says_a_deposit_is_not_the_portfolios(client, people, record, settings):
    """REQ-LEAD-SEAL-7: the month differs until its owner answers."""
    month = f"{record.start_date:%Y-%m}"
    item = {"kind": "cash_flow", "key": f"statement:{month}-20:250.00:USD", "ours": None,
            "broker": 250.0, "detail": "d"}  # fmt: skip
    fee = {"kind": "fee", "key": "e1", "ours": 1.0, "broker": 1.5, "detail": "d"}
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO broker_month_checks (portfolio_id, month, status, differences, pending,"
            " compared_json, items_json, checked_at) VALUES (?, ?, 'differs', 2, 0, '{}', ?, 'x')",
            [record.portfolio_id, month, json.dumps([item, fee])],
        )
    alice = people["alice"]["headers"]
    [view] = client.get(f"/api/portfolios/{record.portfolio_id}/records", headers=alice).json()[
        "items"
    ]
    [shown] = view["broker_months"]
    assert (shown["month"], shown["status"]) == (month, "differs")
    assert [d["can_answer"] for d in shown["differences"]] == [True, False]
    url = f"/api/records/{record.id}/broker-months/not-mine"
    body = {"month": month, "key": item["key"]}
    assert client.post(url, json=body, headers=people["bob"]["headers"]).status_code == 404
    wrong = client.post(url, json={**body, "key": "e1"}, headers=alice)
    assert wrong.status_code == 409  # a fee is never somebody else's
    done = client.post(url, json=body, headers=alice)
    assert done.status_code == 200, done.text
    [after] = done.json()["broker_months"]
    assert after["status"] == "differs" and [d["key"] for d in after["differences"]] == ["e1"]
    assert client.post(url, json=body, headers=alice).status_code == 409


def test_only_an_operator_starts_the_monthly_update_and_it_makes_nothing_public(
    client, people, record, public_dir
):
    url = "/api/health/public-records/run"
    assert client.post(url, headers=people["alice"]["headers"]).status_code == 403
    run = client.post(url, headers=people["ada"]["headers"])
    assert run.status_code == 200, run.text
    assert run.json() == {"updated": 0, "failed": 0, "taken_down": 0, "waiting": 0, "reason": None}
    assert list(public_dir.iterdir()) == []
