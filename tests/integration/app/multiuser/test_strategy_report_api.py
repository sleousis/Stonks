"""Anyone signed in can report a shared strategy to the admins
(REQ-STRAT-SEC-10, Owner S9: no listing approval, reporting instead)."""

from __future__ import annotations

import json

from stonks.store.state import SqliteState


def _reports(settings, strategy_id: str) -> list[dict]:
    with SqliteState(settings.state.path) as state:
        return state.sql(
            "SELECT actor, details_json FROM audit_log WHERE action = 'strategy.reported'"
            " AND target_id = ?",
            [strategy_id],
        )


def test_a_viewer_reports_a_strategy_and_the_audit_trail_keeps_it(client, people, seeded, settings):
    vic = people["vic"]
    sid = seeded["active_id"]
    resp = client.post(
        f"/api/strategies/{sid}/report",
        json={"reason": "The name\u202e promises\nsure profits"},
        headers=vic["headers"],
    )
    assert resp.status_code == 202, resp.text
    assert resp.json() == {"reported": True}
    [row] = _reports(settings, sid)
    assert row["actor"] == f"user:{vic['id']}"
    # The reason is untrusted text too: one line, nothing hidden.
    assert json.loads(row["details_json"]) == {"reason": "The name promises sure profits"}
    # Reporting changes nothing about the strategy.
    detail = client.get(f"/api/strategies/{sid}", headers=vic["headers"]).json()
    assert detail["status"] == "active"


def test_a_report_needs_a_reason_and_a_real_strategy(client, people, seeded):
    alice = people["alice"]
    empty = client.post(
        f"/api/strategies/{seeded['active_id']}/report",
        json={"reason": ""},
        headers=alice["headers"],
    )
    assert empty.status_code == 422
    blank = client.post(
        f"/api/strategies/{seeded['active_id']}/report",
        json={"reason": "\u200b "},
        headers=alice["headers"],
    )
    assert blank.status_code == 422
    missing = client.post(
        "/api/strategies/nope/report", json={"reason": "spam"}, headers=alice["headers"]
    )
    assert missing.status_code == 404


def test_a_report_is_refused_without_signing_in(client, seeded):
    resp = client.post(f"/api/strategies/{seeded['active_id']}/report", json={"reason": "spam"})
    assert resp.status_code == 401
