"""Options strategies over the API (REQ-LEAD-OPT-1 to -5): a trader starts
one on paper, sees what is still missing before real money, and only then
starts it on their own broker portfolio with a fresh second factor."""

from __future__ import annotations

import pytest

from stonks.accounts import PortfolioRepository, Scope
from stonks.options.live.approval import set_approval
from stonks.store.state import SqliteState
from tests.fixtures.option_evidence import write_evidence
from tests.integration.app.stepup import allow_step_up

BODY = {"strategy": "vertical_spread", "underlyings": ["aapl.us"], "params": {"dte": 21}}


def broker_portfolio(settings, person: dict, *, level: str | None = "spreads") -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=person["id"], role=person["role"])
        pid = PortfolioRepository(state).create(scope, name="IBKR", kind="broker").id
        if level is not None:
            set_approval(state, pid, level, actor=scope.actor, reason="test")  # type: ignore[arg-type]
    return pid


def give_evidence(settings, person: dict, run: dict, *, leave_out: str = "") -> None:
    with SqliteState(settings.state.path) as state:
        write_evidence(
            state,
            run["id"],
            run["portfolio_id"],
            person["id"],
            run["strategy"],
            run["params"],
            run["underlyings"],
            leave_out=leave_out,
        )


def start(client, person: dict, **body) -> dict:
    got = client.post("/api/options/runs", json={**BODY, **body}, headers=person["headers"])
    assert got.status_code == 201, got.text
    return got.json()


def test_a_trader_starts_and_stops_one_on_paper(client, settings, people):
    alice = people["alice"]
    run = start(client, alice, cash=25_000)
    assert run["paper"] and run["status"] == "running" and run["currency"] == "USD"
    assert run["portfolio_name"] == "Vertical spread on paper"  # words, not the id
    assert run["underlyings"] == ["AAPL.US"] and run["starting_cash"] == 25_000
    assert run["params"]["dte"] == 21 and "lookback" in run["params"]  # the defaults filled in
    codes = {s["id"]: (s["done"], s["code"]) for s in run["evidence"]}
    assert codes == {
        "backtest": (False, "missing"),
        "paper_days": (False, "waiting"),
        "expiry": (False, "missing"),
    }
    assert run["ready_for_real_money"] is False

    # a strategy of its own portfolio: nothing else may trade there
    again = client.post(
        "/api/options/runs",
        json={**BODY, "portfolio_id": run["portfolio_id"]},
        headers=alice["headers"],
    )
    assert again.status_code == 422 and "stop it first" in again.json()["detail"]

    url = f"/api/options/runs/{run['id']}/stop"
    assert client.post(url, json={"reason": ""}, headers=alice["headers"]).status_code == 422
    done = client.post(url, json={"reason": "seen enough"}, headers=alice["headers"])
    assert done.status_code == 200 and done.json()["status"] == "stopped"
    listed = client.get("/api/options/runs", headers=alice["headers"]).json()
    assert [r["stop_reason"] for r in listed["items"]] == ["seen enough"]


@pytest.mark.parametrize(
    ("body", "text"),
    [
        ({"strategy": "nope"}, "unknown options strategy"),
        ({"underlyings": ["SAP.XETRA"]}, "US listings only"),
        ({"params": {"dte": "soon"}}, "bad settings"),
        ({"portfolio_id": "pf_default"}, "portfolio"),
    ],
)
def test_a_bad_start_says_why(client, people, body, text):
    got = client.post(
        "/api/options/runs", json={**BODY, **body}, headers=people["alice"]["headers"]
    )
    assert got.status_code in (404, 409, 422), got.text
    assert text in got.json()["detail"]


def test_a_paper_portfolio_in_another_currency_is_refused(client, settings, people):
    """Options trade in dollars. A paper book in euro would add the two up."""
    alice = people["alice"]
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=alice["id"], role=alice["role"])
        pid = (
            PortfolioRepository(state)
            .create(scope, name="Euro paper", base_currency="EUR", initial_cash=50_000.0)
            .id
        )
    got = client.post(
        "/api/options/runs", json={**BODY, "portfolio_id": pid}, headers=alice["headers"]
    )
    assert got.status_code == 409 and "US dollars" in got.json()["detail"]


def test_another_persons_run_reads_as_missing(client, people):
    run = start(client, people["alice"])
    bob = people["bob"]["headers"]
    assert client.get("/api/options/runs", headers=bob).json()["items"] == []
    assert client.get(f"/api/options/runs/{run['id']}", headers=bob).status_code == 404
    stop = client.post(f"/api/options/runs/{run['id']}/stop", json={"reason": "x"}, headers=bob)
    assert stop.status_code == 404


@pytest.mark.parametrize("missing", ["backtest", "paper_days", "expiry"])
def test_real_money_waits_for_every_piece_of_evidence(app, client, settings, people, missing):
    alice = people["alice"]
    allow_step_up(app)
    run = start(client, alice)
    pid = broker_portfolio(settings, alice)
    give_evidence(settings, alice, run, leave_out=missing)
    url = f"/api/portfolios/{pid}/live/options/strategy"
    body = {"paper_run_id": run["id"], "reason": "a month on paper"}
    refused = client.post(url, json=body, headers=alice["headers"])
    assert refused.status_code == 409, refused.text
    assert "no real position yet" in refused.json()["detail"]


def test_the_trader_alone_starts_it_with_real_money(app, client, settings, people):
    alice, bob, ada = people["alice"], people["bob"], people["ada"]
    run = start(client, alice)
    give_evidence(settings, alice, run)
    shown = client.get(f"/api/options/runs/{run['id']}", headers=alice["headers"]).json()
    assert shown["ready_for_real_money"] and all(s["done"] for s in shown["evidence"])
    assert shown["orders"][0]["max_loss_eur"] == 163.64

    pid = broker_portfolio(settings, alice, level=None)
    url = f"/api/portfolios/{pid}/live/options/strategy"
    body = {"paper_run_id": run["id"], "reason": "a month on paper"}
    step = client.post(url, json=body, headers=alice["headers"])
    assert step.status_code == 403 and step.json()["code"] == "step_up_required"
    allow_step_up(app)
    level = client.post(url, json=body, headers=alice["headers"])
    assert level.status_code == 409 and "options level" in level.json()["detail"]
    approve = client.put(
        f"/api/portfolios/{pid}/live/options/approval",
        json={"level": "spreads", "reason": "I know spreads"},
        headers=alice["headers"],
    )
    assert approve.status_code == 200
    # neither another trader nor an admin starts it for her
    assert client.post(url, json=body, headers=bob["headers"]).status_code == 404
    assert client.post(url, json=body, headers=ada["headers"]).status_code in (404, 409)
    ok = client.post(url, json=body, headers=alice["headers"])
    assert ok.status_code == 201, ok.text
    real = ok.json()
    assert (real["paper"], real["strategy"], real["params"]) == (
        False,
        run["strategy"],
        run["params"],
    )
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT actor FROM audit_log WHERE action = 'options.strategy_started' AND"
            " portfolio_id = ?",
            [pid],
        )
    assert [r["actor"] for r in rows] == [f"user:{alice['id']}"]


def test_no_stock_strategy_joins_a_paper_options_portfolio(client, settings, people):
    from stonks.app.errors import ConflictError
    from stonks.app.option_strategies import refuse_strategy_book

    run = start(client, people["alice"])
    with (
        SqliteState(settings.state.path) as state,
        pytest.raises(ConflictError, match="options strategy runs"),
    ):
        refuse_strategy_book(state, run["portfolio_id"])


def test_documents_are_the_traders_answer(app, client, settings, people):
    alice = people["alice"]
    pid = broker_portfolio(settings, alice)
    url = f"/api/portfolios/{pid}/live/options/documents"
    assert client.get(url, headers=alice["headers"]).json() == {"needed": None, "documents": []}
    body = {"underlying": "aapl.us", "known": True, "note": "IBKR shows the KID in the ticket"}
    assert client.post(url, json=body, headers=alice["headers"]).status_code == 403
    allow_step_up(app)
    got = client.post(url, json=body, headers=alice["headers"])
    assert got.status_code == 200, got.text
    [doc] = got.json()["documents"]
    assert (doc["underlying"], doc["status"], doc["by_broker"]) == ("AAPL.US", "known", False)
    assert client.get(url, headers=people["bob"]["headers"]).status_code == 404


def test_the_daily_pass_is_for_operators_and_skips_with_nothing_to_do(client, people):
    assert (
        client.post("/api/options/runs/evaluate", headers=people["alice"]["headers"]).status_code
        == 403
    )
    got = client.post("/api/options/runs/evaluate", headers=people["ada"]["headers"])
    assert got.status_code == 200, got.text
    assert got.json()["skipped"] is True
