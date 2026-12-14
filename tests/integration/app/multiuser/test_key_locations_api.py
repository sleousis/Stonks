"""Where the keys are kept, over the API (REQ-OPS-ABS-4): admins only, and
neither an answer, the audit log nor an error repeats a pasted key."""

from __future__ import annotations

from stonks.store.state import SqliteState

URL = "/api/key-locations"
# Made up for this test.
KEY = "b1:3q2+7wAAqlE9c0Zr5xT1uYp8VbNn4MkLjHgFdSaQwEo="


def _body(**over):
    one = {"place": "The family password manager", "who_else": "The deputy"}
    return {"backup_keys": one, "secret_keys": one, "bucket_access": one, **over}


def _audit(settings):
    with SqliteState(settings.state.path) as state:
        return state.sql("SELECT * FROM audit_log WHERE action = 'key_locations.confirm'")


def test_only_admins_read_and_confirm(client, people):
    alice = people["alice"]["headers"]
    assert client.get(URL, headers=alice).status_code == 403
    assert client.post(f"{URL}/confirm", json=_body(), headers=alice).status_code == 403


def test_an_admin_records_the_places(client, settings, people):
    ada = people["ada"]["headers"]
    first = client.get(URL, headers=ada)
    assert first.status_code == 200, first.text
    assert first.json()["due"] is True
    assert [k["key"] for k in first.json()["keys"]] == [
        "backup_keys",
        "secret_keys",
        "bucket_access",
    ]
    assert first.json()["keys"][0]["place"] is None
    done = client.post(f"{URL}/confirm", json=_body(), headers=ada)
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["due"] is False and body["confirm_by"]
    assert body["keys"][2]["who_else"] == "The deputy"
    (row,) = _audit(settings)
    assert "password manager" not in str(dict(row))


def test_a_pasted_key_is_refused_and_never_repeated(client, settings, people):
    ada = people["ada"]["headers"]
    bad = _body(bucket_access={"place": KEY, "who_else": "Nobody"})
    refused = client.post(f"{URL}/confirm", json=bad, headers=ada)
    assert refused.status_code == 422
    assert KEY not in refused.text
    assert refused.json()["errors"][0]["field"] == "bucket_access.place"
    assert client.get(URL, headers=ada).json()["due"] is True
    assert _audit(settings) == []
