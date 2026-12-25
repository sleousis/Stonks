"""BE-46: an active strategy's go-live evidence is its sleeve of the default book.
Only that book's owner and admins see the figures; anyone else sees the
verdicts without the numbers."""

from __future__ import annotations

from tests.integration.app.test_api import AUTH

PNL_CHECKS = {"max_drawdown", "max_drift", "within_mc_band", "quit_rule"}


def _report(client, headers, strategy_id):
    response = client.get(f"/api/strategies/{strategy_id}/golive", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_be46_a_viewer_sees_no_default_book_figures(client, seeded, people):
    report = _report(client, people["vic"]["headers"], seeded["active_id"])
    assert report["source"] == "sleeve"
    hidden = [c for c in report["checks"] if c["name"] in PNL_CHECKS]
    assert hidden and all(c["value"] is None for c in hidden)
    assert all("hidden" in c["detail"] for c in hidden)
    assert report["costs"] is None


def test_be46_the_owner_sees_the_figures(client, seeded, people):
    report = _report(client, AUTH, seeded["active_id"])
    drawdown = next(c for c in report["checks"] if c["name"] == "max_drawdown")
    assert "hidden" not in drawdown["detail"]


def test_xa4_the_approval_shows_open_halts_and_leaves_them_open(
    app, client, seeded, people, settings
):
    """REQ-STRAT-XA-4: a global halt and a halt on a following portfolio
    show in the go-live report. Approving does not lift either. Someone
    else's portfolio is never named."""
    from stonks.production.halts import list_halts, trip_halt
    from stonks.store.state import SqliteState
    from tests.integration.app.stepup import allow_step_up

    sid = seeded["shadow_id"]
    with SqliteState(settings.state.path) as state:
        trip_halt(state, "kill", reason="market chaos", actor="user:ada", scope="global")
        trip_halt(
            state,
            "drawdown",
            reason="too deep",
            actor="system",
            scope="portfolio",
            portfolio_id="pf_default",
            halt="all",
        )
        before = {h.id for h in list_halts(state)}
    owner = _report(client, AUTH, sid)["open_halts"]
    assert [(h["scope"], h["kind"], h["halt"]) for h in owner] == [
        ("global", "kill", "buys"),
        ("portfolio", "drawdown", "all"),
    ]
    assert owner[0]["portfolio_name"] is None
    assert owner[1]["portfolio_name"]
    other = _report(client, people["alice"]["headers"], sid)["open_halts"]
    assert [h["portfolio_name"] for h in other] == [None, None]
    # a stranger's stop is only counted: its kind and time tell how their
    # trading goes
    assert [(h["scope"], h["kind"]) for h in other] == [("global", "kill"), ("portfolio", None)]
    assert other[0]["tripped_at"] and other[1]["tripped_at"] is None

    allow_step_up(app)
    done = client.post(
        f"/api/strategies/{sid}/promote",
        json={"override": True, "reason": "I read the report and accept the risk"},
        headers=people["alice"]["headers"],
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "active"
    with SqliteState(settings.state.path) as state:
        assert {h.id for h in list_halts(state)} == before
