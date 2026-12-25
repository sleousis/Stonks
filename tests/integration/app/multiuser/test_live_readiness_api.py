"""Time off and rehearsals over the API (REQ-EXEC-DOWN-6, REQ-EXEC-STAGE-7,
REQ-EXEC-DOWN-8): your own portfolios only, the owner confirms."""

from __future__ import annotations

from datetime import UTC, datetime

from stonks.accounts import PortfolioRepository, Scope
from stonks.core.clock import FixedClock
from stonks.production.live.stages import change_stage
from stonks.store.state import SqliteState


def _portfolio(settings, person: dict, *stages: str) -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=person["id"], role=person["role"])
        pid = PortfolioRepository(state).create(scope, name="Live", kind="broker").id
        for stage in stages:
            change_stage(
                state, pid, stage, actor="t", reason="setup",
                gate_report={"target": stage, "passed": True},
                clock=FixedClock(datetime(2026, 12, 2, tzinfo=UTC)),  # before any time off
            )  # fmt: skip
    return pid


def _time_off(settings, pid: str) -> None:
    """Off from Friday night to Tuesday morning: Monday was missed whole."""
    with SqliteState(settings.state.path) as state:
        for iid, started, beat in (
            ("before", "2026-12-01T08:00:00+00:00", "2026-12-11T22:00:00+00:00"),
            ("after", "2026-12-15T12:00:00+00:00", "2026-12-15T21:00:00+00:00"),
        ):
            state.execute(
                "INSERT INTO scheduler_instances (id, host, pid, started_at, heartbeat_at)"
                " VALUES (?, 'pc', 1, ?, ?)",
                [iid, started, beat],
            )
        from stonks.production.live.downtime import open_hold

        hold, created = open_hold(state, pid)
        assert hold is not None and created


def test_the_owner_reads_what_changed_and_confirms(client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "gateway_readonly", "broker_paper", "live_small")
    url = f"/api/portfolios/{pid}/live/downtime"
    assert client.get(url, headers=alice).json() == {
        "portfolio_id": pid,
        "holding": False,
        "holds": [],
    }
    _time_off(settings, pid)
    view = client.get(url, headers=alice).json()
    assert view["holding"] is True
    [hold] = view["holds"]
    assert hold["sessions"] == 1 and hold["confirmed_at"] is None and hold["changes"] == []
    assert client.get(url, headers=people["bob"]["headers"]).status_code == 404
    confirm = f"{url}/{hold['id']}/confirm"
    assert client.post(confirm, headers=people["bob"]["headers"]).status_code == 404
    assert client.post(confirm, headers=people["vic"]["headers"]).status_code == 403
    ok = client.post(confirm, headers=alice)
    assert ok.status_code == 200, ok.text
    done = ok.json()
    assert done["holding"] is False
    assert done["holds"][0]["confirmed_by"] == f"user:{people['alice']['id']}"
    assert client.post(confirm, headers=alice).status_code == 409  # once only


def test_a_rehearsal_is_checked_at_the_broker_and_recorded(client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "gateway_readonly", "broker_paper")
    url = f"/api/portfolios/{pid}/live/rehearsals"
    assert client.get(url, headers=alice).json() == {"portfolio_id": pid, "items": []}
    assert client.post(url, json={"kind": "fire_drill"}, headers=alice).status_code == 422
    assert (
        client.post(url, json={"kind": "reauth"}, headers=people["bob"]["headers"]).status_code
        == 404
    )
    got = client.post(url, json={"kind": "gateway_restart", "note": "restarted at 15:10"},
                      headers=alice)  # fmt: skip
    assert got.status_code == 200, got.text
    rec = got.json()
    checks = {c["name"]: c["ok"] for c in rec["checks"]}
    # no broker is linked in this test, so the gateway cannot be reached
    assert checks["stage"] is True and checks["gateway"] is False and rec["passed"] is False
    assert rec["note"] == "restarted at 15:10"
    assert datetime.fromisoformat(rec["ran_at"]).tzinfo is not None
    [listed] = client.get(url, headers=alice).json()["items"]
    assert listed["id"] == rec["id"]
    gate = client.get(f"/api/portfolios/{pid}/live/gate-report", headers=alice).json()
    check = next(c for c in gate["checks"] if c["name"] == "rehearsal_gateway_restart")
    assert check["passed"] is False and "failed" in check["detail"]


def test_a_rehearsal_reads_the_linked_broker_and_closes_it(client, settings, people, monkeypatch):
    """The check opens the portfolio's own broker and closes its session."""
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "gateway_readonly", "broker_paper")
    asked: list[str] = []
    closed: list[bool] = []

    class Linked:
        def close(self) -> None:
            closed.append(True)

    def opened(_context, portfolio):
        asked.append(portfolio.id)
        return Linked()

    monkeypatch.setattr("stonks.app.manual_orders.api_broker", opened)
    url = f"/api/portfolios/{pid}/live/rehearsals"
    got = client.post(url, json={"kind": "gateway_restart"}, headers=alice)
    assert got.status_code == 200, got.text
    assert asked == [pid] and closed == [True]
