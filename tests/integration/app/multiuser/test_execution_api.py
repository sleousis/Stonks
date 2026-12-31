"""Execution algos and the rebalancing planner over the API (roadmap 23.16):
your own portfolios only, a plan sends nothing, a confirm writes tickets
that still wait for a fresh second factor."""

from __future__ import annotations

import json

import pytest

from stonks.accounts import PortfolioRepository, Scope
from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.store.state import SqliteState


def _portfolio(settings, person: dict) -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=person["id"], role=person["role"])
        return PortfolioRepository(state).create(scope, name="Growth", initial_cash=10_000.0).id


def test_the_algo_catalog_lists_three_algos(client, people):
    r = client.get("/api/execution/algos", headers=people["alice"]["headers"])
    assert r.status_code == 200, r.text
    names = [a["name"] for a in r.json()["items"]]
    assert names == ["adaptive", "twap", "vwap"]


def test_set_list_and_clear_a_portfolio_algo(client, settings, people):
    pf = _portfolio(settings, people["alice"])
    alice = people["alice"]["headers"]
    url = f"/api/portfolios/{pf}/execution-algos"
    assert client.get(url, headers=alice).json() == {"items": []}
    put = client.put(url, json={"algo": "vwap", "params": {"end_minutes": 120}}, headers=alice)
    assert put.status_code == 200, put.text
    assert put.json()["params"]["max_participation"] == 0.1
    bad = client.put(url, json={"algo": "vwap", "params": {"slices": 0}}, headers=alice)
    assert bad.status_code == 422
    assert [s["algo"] for s in client.get(url, headers=alice).json()["items"]] == ["vwap"]
    # another person's portfolio reads as missing
    assert client.get(url, headers=people["bob"]["headers"]).status_code == 404
    assert client.delete(url, headers=alice).status_code == 204
    assert client.get(url, headers=alice).json() == {"items": []}
    parents = client.get(f"/api/portfolios/{pf}/algo-parents", headers=alice)
    assert parents.status_code == 200 and parents.json() == {"items": []}
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT action, details_json FROM audit_log WHERE action LIKE 'execution_algo.%'"
            " ORDER BY id"
        )
    was, cleared = (json.loads(r["details_json"]) for r in rows)
    assert [r["action"] for r in rows] == ["execution_algo.set", "execution_algo.clear"]
    assert was["old"] is None and was["new"]["algo"] == "vwap"
    assert cleared["old"] == was["new"] and cleared["new"] is None


def test_a_plan_shows_trades_and_sends_nothing(client, settings, people):
    pf = _portfolio(settings, people["alice"])
    alice = people["alice"]["headers"]
    body = {
        "portfolio_id": pf,
        "source": "targets",
        "targets": [{"ticker": "UP.US", "weight": 0.5}],
    }
    r = client.post("/api/planner/plan", json=body, headers=alice)
    assert r.status_code == 200, r.text
    plan = r.json()
    [line] = [x for x in plan["lines"] if x["side"]]
    assert line["ticker"] == "UP.US" and line["side"] == "buy"
    # a paper book sizes to [backtest.lots] as its tick does (fractional by default)
    assert line["quantity"] > 0 and line["value"] <= 0.5 * 10_000.0 + 1e-6
    assert plan["turnover"] > 0 and plan["total_cost"] > 0  # realistic costs
    with SqliteState(settings.state.path) as state:
        assert state.sql("SELECT COUNT(*) FROM order_tickets")[0][0] == 0
    assert (
        client.post("/api/planner/plan", json=body, headers=people["bob"]["headers"]).status_code
        == 404
    )


def test_confirm_writes_tickets_that_wait_for_approval(client, settings, people):
    pf = _portfolio(settings, people["alice"])
    alice = people["alice"]["headers"]
    body = {"portfolio_id": pf, "source": "targets", "reason": "quarterly rebalance",
            "targets": [{"ticker": "UP.US", "weight": 0.4}, {"ticker": "DOWN.US", "weight": 0.4}]}  # fmt: skip
    r = client.post("/api/planner/confirm", json=body, headers=alice)
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["written"] == 2 and len(first["ticket_ids"]) == 2
    tickets = client.get(f"/api/tickets?portfolio_id={pf}", headers=alice).json()["items"]
    assert {t["status"] for t in tickets} == {"awaiting_approval"}
    assert {t["hold"] for t in tickets} == {"approve_mode"}
    assert tickets[0]["reason"]["source"] == "planner"
    # the same plan again writes nothing new
    again = client.post("/api/planner/confirm", json=body, headers=alice).json()
    assert again["written"] == 0 and again["ticket_ids"] == first["ticket_ids"]


def test_plan_requests_are_checked(client, settings, people):
    pf = _portfolio(settings, people["alice"])
    alice = people["alice"]["headers"]
    over = {"portfolio_id": pf, "source": "targets",
            "targets": [{"ticker": "UP.US", "weight": 0.7}, {"ticker": "DOWN.US", "weight": 0.7}]}  # fmt: skip
    assert client.post("/api/planner/plan", json=over, headers=alice).status_code == 422
    no_strategy = {"portfolio_id": pf, "source": "strategy"}
    assert client.post("/api/planner/plan", json=no_strategy, headers=alice).status_code == 422
    unknown = {"portfolio_id": pf, "source": "strategy", "strategy_id": "nope"}
    assert client.post("/api/planner/plan", json=unknown, headers=alice).status_code == 404
    empty = {"portfolio_id": pf, "source": "targets", "reason": "nothing", "targets": []}
    assert client.post("/api/planner/confirm", json=empty, headers=alice).status_code == 422


def _services_with_brokers(client, brokers: dict) -> None:
    from stonks.app.planner import ExecutionService

    services = client.app.state.services
    services.execution = ExecutionService(services.context, brokers=lambda p: brokers[p.id])


def test_confirm_runs_the_books_risk_rules(client, settings, people):
    """Planned trades take the same risk road as the tick's and manual
    orders: a 10% cap per ticker shrinks a 50% target (P28)."""
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=people["alice"]["id"], role=people["alice"]["role"])
        pf = (
            PortfolioRepository(state)
            .create(scope, name="Capped", initial_cash=10_000.0,
                    risk_policy={"max_weight_per_ticker": 0.1})
            .id
        )  # fmt: skip
    alice = people["alice"]["headers"]
    body = {"portfolio_id": pf, "source": "targets", "reason": "rebalance",
            "targets": [{"ticker": "UP.US", "weight": 0.5}]}  # fmt: skip
    r = client.post("/api/planner/confirm", json=body, headers=alice)
    assert r.status_code == 200, r.text
    [ticket] = client.get(f"/api/tickets?portfolio_id={pf}", headers=alice).json()["items"]
    # a ticket is worth its size at its limit, and the price band puts the
    # limit 1% over the close (REQ-PORT-PRE-9)
    assert ticket["notional"] <= 0.1 * 10_000.0 * 1.01 + 1e-6
    assert ticket["rules"], "the rule that cut the order is on the ticket"
    assert any("risk" in n for n in r.json()["plan"]["notes"])


def test_a_broker_portfolio_is_sized_from_the_broker_account(client, settings, people):
    """A real-broker portfolio plans from the broker's account (as the tick
    sees it), never from the ledger's seeded cash."""
    from tests.unit.test_manual_orders import WorkingBroker

    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=people["alice"]["id"], role=people["alice"]["role"])
        pf = (
            PortfolioRepository(state)
            .create(scope, name="At broker", kind="broker", initial_cash=10_000.0)
            .id
        )
    _services_with_brokers(client, {pf: WorkingBroker(cash=50_000.0)})
    body = {"portfolio_id": pf, "source": "targets",
            "targets": [{"ticker": "UP.US", "weight": 0.5}]}  # fmt: skip
    r = client.post("/api/planner/plan", json=body, headers=people["alice"]["headers"])
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["equity"] == 50_000.0
    [line] = [x for x in plan["lines"] if x["side"]]
    assert line["value"] > 20_000.0


def _euro_book_holding_dollars(settings, people, rate: float | None) -> str:
    """A EUR portfolio at a broker; UP.US is quoted in USD. ``rate``: USD
    per EUR known in the lake today (the order controls refuse an old rate),
    ``None`` for no rate at all."""
    import pandas as pd

    from stonks.store.lake import DuckDBLake

    lake = DuckDBLake(settings.lake.path)
    lake.con.execute("UPDATE instruments SET currency = 'USD' WHERE id = 'UP.US'")
    if rate is not None:
        lake.upsert_fx_rates(pd.DataFrame([{
            "base_currency": "EUR", "quote_currency": "USD",
            "observation_date": today(SYSTEM_CLOCK), "rate": rate, "source": "fake",
        }]))  # fmt: skip
    lake.close()
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=people["alice"]["id"], role=people["alice"]["role"])
        return (
            PortfolioRepository(state)
            .create(scope, name="Euro", kind="broker", base_currency="EUR", initial_cash=50_000.0)
            .id
        )


def test_a_plan_sizes_a_foreign_ticker_in_the_books_currency(client, settings, people):
    """A EUR book at a broker plans a USD stock at its EUR mark, as the
    tick sizes it (REQ-PORT-CON-19), and the ticket keeps the USD price."""
    from tests.unit.test_manual_orders import WorkingBroker

    pf = _euro_book_holding_dollars(settings, people, rate=2.0)
    _services_with_brokers(client, {pf: WorkingBroker(cash=50_000.0)})
    body = {"portfolio_id": pf, "source": "targets",
            "targets": [{"ticker": "UP.US", "weight": 0.5}]}  # fmt: skip
    alice = people["alice"]["headers"]
    r = client.post("/api/planner/plan", json=body, headers=alice)
    assert r.status_code == 200, r.text
    [line] = [x for x in r.json()["lines"] if x["side"]]
    usd = line["price"] * 2.0
    assert line["currency"] == "EUR"
    assert line["quantity"] == int(25_000.0 / line["price"])  # sized on the EUR mark
    assert line["value"] <= 25_000.0 + 1e-6
    confirmed = client.post(
        "/api/planner/confirm", json={**body, "reason": "rebalance"}, headers=alice
    )
    assert confirmed.status_code == 200, confirmed.text
    [ticket] = client.get(f"/api/tickets?portfolio_id={pf}", headers=alice).json()["items"]
    assert ticket["reference_price"] == pytest.approx(usd)  # the broker reads USD


def test_a_plan_without_a_rate_is_refused(client, settings, people):
    from tests.unit.test_manual_orders import WorkingBroker

    pf = _euro_book_holding_dollars(settings, people, rate=None)
    _services_with_brokers(client, {pf: WorkingBroker(cash=50_000.0)})
    body = {"portfolio_id": pf, "source": "targets",
            "targets": [{"ticker": "UP.US", "weight": 0.5}]}  # fmt: skip
    r = client.post("/api/planner/plan", json=body, headers=people["alice"]["headers"])
    assert r.status_code == 422, r.text
    assert "no FX rate from USD to EUR" in r.text


DRAWDOWN = {"rules": {"drawdown_scaling": {"schedule": [[0.1, 0.5], [0.3, 0.0]]}}}


def _linked_account(settings, people, *, own_value: float, cash: float, broker_cash: float):
    """A portfolio on a linked account that also holds the owner's own FLAT
    shares (nothing in the ledger says the book bought them). Its equity
    curve records the whole account."""
    from stonks.core.types import Portfolio
    from stonks.store.lake import DuckDBLake
    from tests.unit.test_manual_orders import WorkingBroker

    lake = DuckDBLake(settings.lake.path)
    [row] = lake.sql(
        "SELECT arg_max(close, date) AS c FROM prices WHERE ticker = 'FLAT.US'"
    ).to_dict("records")
    lake.close()
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=people["alice"]["id"], role=people["alice"]["role"])
        pf = (
            PortfolioRepository(state)
            .create(scope, name="Linked", kind="broker", initial_cash=cash, risk_policy=DRAWDOWN)
            .id
        )
        state.execute(
            "INSERT INTO portfolio_snapshots (as_of, taken_at, cash, positions_json, total_value,"
            " portfolio_id) VALUES ('2026-03-31', '2026-03-31T21:00:00+00:00', ?, '{}', ?, ?)",
            [cash, cash + own_value, pf],
        )
    broker = WorkingBroker()
    shares = own_value / float(row["c"])
    broker.portfolio = Portfolio(cash=broker_cash, positions={"FLAT.US": shares})
    return pf, broker


def _confirm(client, person, pf: str, weight: float = 0.05):
    body = {"portfolio_id": pf, "source": "targets", "reason": "rebalance",
            "targets": [{"ticker": "UP.US", "weight": weight}]}  # fmt: skip
    return client.post("/api/planner/confirm", json=body, headers=person["headers"])


def test_the_owners_own_shares_are_no_drawdown(client, settings, people):
    """100,000 in the account, 60,000 of it the owner's own shares: nothing
    was lost, so the drawdown rule leaves the planned buy alone."""
    pf, broker = _linked_account(
        settings, people, own_value=60_000.0, cash=40_000.0, broker_cash=40_000.0
    )
    _services_with_brokers(client, {pf: broker})
    r = _confirm(client, people["alice"], pf)
    assert r.status_code == 200, r.text
    assert not [n for n in r.json()["plan"]["notes"] if "drawdown" in n]
    assert r.json()["written"] == 1


def test_a_real_loss_of_a_linked_account_still_stops_the_buys(client, settings, people):
    pf, broker = _linked_account(
        settings, people, own_value=20_000.0, cash=80_000.0, broker_cash=40_000.0
    )  # 100,000 before, 60,000 now
    _services_with_brokers(client, {pf: broker})
    r = _confirm(client, people["alice"], pf)
    assert r.status_code == 409 and "drawdown 40.00%" in r.text


def test_the_rules_read_a_foreign_plan_at_one_conversion(client, settings, people):
    """A 10% cap of a EUR book holds 10% of its value in a USD stock, not
    twice that because the price was converted a second time."""
    from tests.unit.test_manual_orders import WorkingBroker

    pf = _euro_book_holding_dollars(settings, people, rate=2.0)
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=people["alice"]["id"], role=people["alice"]["role"])
        PortfolioRepository(state).set_risk_policy(scope, pf, {"max_weight_per_ticker": 0.1})
    _services_with_brokers(client, {pf: WorkingBroker(cash=50_000.0)})
    r = _confirm(client, people["alice"], pf, weight=0.5)
    assert r.status_code == 200, r.text
    alice = people["alice"]["headers"]
    [ticket] = client.get(f"/api/tickets?portfolio_id={pf}", headers=alice).json()["items"]
    euros = ticket["quantity"] * ticket["reference_price"] / 2.0
    assert 4_500.0 < euros <= 5_000.0 + 1e-6


def test_a_plans_buys_meet_the_rules_at_one_conversion(client, settings, people):
    """REQ-LEAD-PLAN-3: a regular investing plan's buy at a broker is judged
    as a planned trade is, in the share's own currency, and written once."""
    from tests.unit.test_manual_orders import WorkingBroker

    pf = _euro_book_holding_dollars(settings, people, rate=2.0)
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=people["alice"]["id"], role=people["alice"]["role"])
        PortfolioRepository(state).set_risk_policy(scope, pf, {"max_weight_per_ticker": 0.1})
    _services_with_brokers(client, {pf: WorkingBroker(cash=50_000.0)})
    day = today(SYSTEM_CLOCK)
    buy: dict = {"plan_id": "p1", "due": day, "as_of": day, "reason": "monthly", "ask": True}
    execution = client.app.state.services.execution
    first = execution.plan_buys(pf, {"UP.US": ("invest:p1:1", 1_000.0)}, **buy)
    again = execution.plan_buys(pf, {"UP.US": ("invest:p1:1", 1_000.0)}, **buy)
    assert first["UP.US"].ticket_id is not None
    assert again["UP.US"].ticket_id == first["UP.US"].ticket_id
    alice = people["alice"]["headers"]
    [ticket] = client.get(f"/api/tickets?portfolio_id={pf}", headers=alice).json()["items"]
    euros = ticket["quantity"] * ticket["reference_price"] / 2.0
    assert 4_500.0 < euros <= 5_000.0 + 1e-6
    # nobody set a limit on a plan's buy (REQ-EXEC-ORD-16)
    assert (ticket["asked_order_type"], ticket["asked_limit_price"]) == ("market", None)


def test_a_plans_buys_leave_the_owners_own_shares_out_of_the_drawdown(client, settings, people):
    pf, broker = _linked_account(
        settings, people, own_value=60_000.0, cash=40_000.0, broker_cash=40_000.0
    )
    _services_with_brokers(client, {pf: broker})
    made = client.app.state.services.execution.plan_buys(
        pf, {"UP.US": ("invest:p2:1", 5.0)}, plan_id="p2", due=today(SYSTEM_CLOCK),
        as_of=today(SYSTEM_CLOCK), reason="monthly", ask=True)  # fmt: skip
    assert made["UP.US"].shares == 5.0 and made["UP.US"].reason is None
