"""The path's dates and owner steps, the buyable gate and the real-money
record over the API (docs/requirements/lead.md, Gap 1): your own
portfolios only."""

from __future__ import annotations

from datetime import date

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.rules import AccountProfile
from stonks.accounts.rules.profiles import set_profile
from stonks.production.live.stages import change_stage
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import session_principal
from tests.paper_seed import seed_paper_days


def _portfolio(settings, person: dict, name: str = "Live") -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=person["id"], role=person["role"])
        return PortfolioRepository(state).create(scope, name=name, kind="broker").id


def _follow(settings, pid: str) -> None:
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, weight,"
            " created_at, updated_at)"
            " SELECT 'sub_live', owner_id, 'bah_active', id, 'paper', 1.0, 'x', 'x'"
            " FROM portfolios WHERE id = ?",
            [pid],
        )
        seed_paper_days(state, "sub_live", 20, pid)


def _move(settings, pid: str, *stages: str) -> None:
    with SqliteState(settings.state.path) as state:
        for stage in stages:
            change_stage(state, pid, stage, actor="t", reason="setup",
                         gate_report={"target": stage, "passed": True})  # fmt: skip


def test_the_path_dates_its_gates_and_lists_the_owner_steps(client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"])
    _follow(settings, pid)
    view = client.get(f"/api/portfolios/{pid}/live/path", headers=alice).json()
    assert view["calendar"] == "XNYS"
    first = date.fromisoformat(view["first_real_order"])
    assert first > date.fromisoformat(view["items"][-1]["due"]) or view["items"][-1]["due"] is None
    assert view["first_real_order_sessions"] >= 1 + 5 + 20
    assert [s["key"] for s in view["owner_steps"]][:2] == ["account_funded", "second_username"]
    assert all(s["done"] is False and s["guide"] for s in view["owner_steps"])


def test_the_owner_ticks_a_step_and_nobody_else_can(client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"])
    url = f"/api/portfolios/{pid}/live/path/steps/market_data"
    ok = client.put(url, json={"done": True}, headers=alice)
    assert ok.status_code == 200, ok.text
    step = next(s for s in ok.json()["owner_steps"] if s["key"] == "market_data")
    assert step["done"] is True and step["at"]
    assert client.put(url, json={"done": True}, headers=people["bob"]["headers"]).status_code == 404
    missing = client.put(f"/api/portfolios/{pid}/live/path/steps/moon", json={"done": True},
                         headers=alice)  # fmt: skip
    assert missing.status_code == 404
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT step, done, actor FROM live_path_steps WHERE portfolio_id = ?",
                         [pid])  # fmt: skip
    assert [(r["step"], r["done"]) for r in rows] == [("market_data", 1)]
    assert rows[0]["actor"] == f"user:{people['alice']['id']}"


def test_the_gate_into_broker_paper_names_an_instrument_the_account_may_not_buy(
    client, settings, people
):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"])
    _follow(settings, pid)
    _move(settings, pid, "gateway_readonly")
    report_url = f"/api/portfolios/{pid}/live/gate-report"

    def buyable():
        checks = client.get(report_url, headers=alice).json()["checks"]
        return next(c for c in checks if c["name"] == "instruments_buyable")

    assert buyable()["passed"] is None  # no account profile yet
    with SqliteState(settings.state.path) as state:
        set_profile(state, AccountProfile(portfolio_id=pid, jurisdiction="eu",
                                          base_currency="EUR"), actor="t")  # fmt: skip
    assert buyable()["passed"] is True
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO account_restricted (portfolio_id, ticker, reason, source, created_at)"
            " VALUES (?, 'UP.US', 'the broker refused it', 'broker', 'x')",
            [pid],
        )
    check = buyable()
    assert check["passed"] is False
    assert "UP.US (bah_active)" in check["detail"] and check["value"] == ["UP.US"]


def test_the_record_is_empty_before_real_money_and_others_cannot_read_it(client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"])
    got = client.get(f"/api/portfolios/{pid}/live/record", headers=alice)
    assert got.status_code == 200, got.text
    view = got.json()
    assert view["first_day"] is None and view["points"] == []
    assert view["phrase_words"] == "Too early to tell"
    assert view["proof"]["words"] == "Not proof yet"
    bob = people["bob"]["headers"]
    assert client.get(f"/api/portfolios/{pid}/live/record", headers=bob).status_code == 404


def test_the_move_to_real_money_freezes_the_expectation(app, client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"])
    _follow(settings, pid)
    _move(settings, pid, "gateway_readonly", "broker_paper", "live_small")
    live = app.state.services.live
    with SqliteState(settings.state.path) as state:
        principal = session_principal(people["alice"]["id"], people["alice"]["role"])
        portfolio = live._portfolio(state, principal, pid)
        live._freeze_expectation(state, portfolio, change_id=1)
    view = client.get(f"/api/portfolios/{pid}/live/record", headers=alice).json()
    exp = view["expectation"]
    assert [s["strategy_id"] for s in exp["strategies"]] == ["bah_active"]
    assert "stages" in exp["settings"] and "limits" in exp["settings"]
    # the seeded strategy has no Monte Carlo test: missing, never zero
    assert exp["yearly_return_low"] is None and "low yearly return" in exp["missing"]
    assert view["first_day"] is not None
    assert any(e["kind"] == "stage" for e in view["events"])
