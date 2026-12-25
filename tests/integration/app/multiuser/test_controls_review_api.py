"""The quarterly controls review over the API (owner decision PORT8,
REQ-PORT-PRE-12): admins read the checklist and sign it off; traders cannot."""

from __future__ import annotations

from stonks.store.state import SqliteState

URL = "/api/controls-review"


def test_admins_read_and_sign_off_the_quarter(client, settings, people):
    ada = people["ada"]["headers"]
    assert client.get(URL, headers=people["alice"]["headers"]).status_code == 403
    view = client.get(URL, headers=ada)
    assert view.status_code == 200, view.text
    body = view.json()
    assert body["due"] is True and body["signed_off"] is None
    assert any(x["key"] == "production.risk.enabled" for x in body["limits"])
    # REQ-OPS-XC-11: business continuity is part of the same record
    assert body["last_restore"] is None and body["restore_current"] is False
    assert isinstance(body["live_books"], list)
    refused = client.post(f"{URL}/sign-off", json={}, headers=people["alice"]["headers"])
    assert refused.status_code == 403
    done = client.post(f"{URL}/sign-off", json={"notes": "all limits checked"}, headers=ada)
    assert done.status_code == 200, done.text
    signed = done.json()
    assert signed["due"] is False and signed["signed_off"]["notes"] == "all limits checked"
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT action FROM audit_log WHERE action = 'controls_review.sign_off'")
    assert len(rows) == 1


def test_a_past_quarter_reads_and_a_bad_one_is_refused(client, people):
    ada = people["ada"]["headers"]
    assert client.get(f"{URL}?quarter=2025-Q1", headers=ada).status_code == 200
    assert client.get(f"{URL}?quarter=2025-Q9", headers=ada).status_code == 422
