"""A portfolio's live options state and approval level over the API (roadmap
17.8): off until its own trader sets a level, which needs a fresh second
factor and a reason and is audited (REQ-LEAD-OPT-5)."""

from __future__ import annotations

from stonks.accounts import PortfolioRepository, Scope
from stonks.store.state import SqliteState
from tests.integration.app.stepup import allow_step_up


def _portfolio(settings, person: dict, name: str) -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=person["id"], role=person["role"])
        return PortfolioRepository(state).create(scope, name=name, kind="broker").id


def test_options_live_is_off_with_every_reason(client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    got = client.get(f"/api/portfolios/{pid}/live/options", headers=alice)
    assert got.status_code == 200, got.text
    view = got.json()
    assert (view["enabled"], view["allowed"], view["level"], view["stage"]) == (
        True,
        False,
        "none",
        "sim_paper",
    )
    assert len(view["reasons"]) == 2  # the stage and the level, both the trader's own
    assert not any("admin" in r for r in view["reasons"])
    assert [lv["level"] for lv in view["levels"]] == ["none", "covered", "spreads", "naked"]


def test_the_level_needs_a_step_up_and_is_audited(app, client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    url = f"/api/portfolios/{pid}/live/options/approval"
    body = {"level": "covered", "reason": "IBKR granted level 2"}
    refused = client.put(url, json=body, headers=alice)
    assert refused.status_code == 403 and refused.json()["code"] == "step_up_required"
    allow_step_up(app)
    ok = client.put(url, json=body, headers=alice)
    assert ok.status_code == 200, ok.text
    view = ok.json()
    assert view["level"] == "covered" and view["reason"] == "IBKR granted level 2"
    assert view["allowed"] is False  # the stage still says no
    assert (
        client.put(url, json={"level": "level9", "reason": "x"}, headers=alice).status_code == 422
    )
    assert (
        client.put(url, json={"level": "spreads", "reason": ""}, headers=alice).status_code == 422
    )
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT actor FROM audit_log WHERE action = 'options.approval_set'")
    assert [r["actor"] for r in rows] == [f"user:{people['alice']['id']}"]


def test_another_persons_portfolio_reads_as_missing(app, client, settings, people):
    pid = _portfolio(settings, people["alice"], "Live")
    allow_step_up(app)
    bob = people["bob"]["headers"]
    assert client.get(f"/api/portfolios/{pid}/live/options", headers=bob).status_code == 404
    put = client.put(
        f"/api/portfolios/{pid}/live/options/approval",
        json={"level": "naked", "reason": "x"},
        headers=bob,
    )
    assert put.status_code == 404
    viewer = client.put(
        f"/api/portfolios/{pid}/live/options/approval",
        json={"level": "naked", "reason": "x"},
        headers=people["vic"]["headers"],
    )
    assert viewer.status_code == 403


def test_no_option_quotes_is_a_plain_reason_not_an_error(client, settings, people):
    """REQ-ADV-OPTLIVE-12: the Going live card reads the reason, 200."""
    from stonks.execution.brokers.capability_checks import OPTION_QUOTES, record_check

    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    with SqliteState(settings.state.path) as state:
        record_check(state, pid, OPTION_QUOTES, False, "none came back")
    got = client.get(f"/api/portfolios/{pid}/live/options", headers=alice)
    assert got.status_code == 200, got.text
    reasons = got.json()["reasons"]
    # the stage and the level come after it: the admin switch is on by default
    assert len(reasons) == 3 and reasons[0].startswith("no option quotes")


def test_an_eu_account_sees_that_live_options_are_us_only(app, client, settings, people):
    """REQ-ADV-OPTLIVE-14: every card states the US-only limit, and an EU
    or UK account gets it said for its own region."""
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    url = f"/api/portfolios/{pid}/live/options"
    view = client.get(url, headers=alice).json()
    assert "US listed options" in view["markets"]
    assert view["region_note"] is None  # no account profile yet
    allow_step_up(app)
    profile = f"/api/portfolios/{pid}/live/account-profile"
    assert client.put(profile, json={"jurisdiction": "eu"}, headers=alice).status_code == 200
    note = client.get(url, headers=alice).json()["region_note"]
    assert "EU" in note and "US listed options" in note
    assert client.put(profile, json={"jurisdiction": "us"}, headers=alice).status_code == 200
    assert client.get(url, headers=alice).json()["region_note"] is None
