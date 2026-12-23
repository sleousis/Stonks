# ruff: noqa: F811 (pytest fixtures imported from the no-broker path)
"""A regular investing plan with no broker (REQ-LEAD-PLAN-2, REQ-LEAD-PLAN-5,
REQ-LEAD-MSG-1, REQ-LEAD-MSG-2).

The app is the no-broker app of test_no_broker_signal_path: daily prices
from a canned Yahoo-like source, the simulated broker, no broker
connection, and Telegram through a fake bot. A person creates a plan,
gets its first message on Telegram, and marks the list. A plan on the
simulated portfolio records its deposit and buys once, however often the
run repeats.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.store.state import SqliteState
from tests.integration.test_no_broker_signal_path import (  # noqa: F401 (fixtures)
    AS_OF,
    START,
    TICKERS,
    _deliver,
    _job,
    _link_telegram,
    app,
    auth,
    client,
    owner,
    settings,
    spy,
    telegram,
)

FIXED = datetime(2026, 3, 31, 21, 0, tzinfo=UTC)


def _load_prices(client, owner) -> None:
    body = {
        "reason": "first load",
        "kind": "prices",
        "source": "yahoo",
        "tickers": TICKERS,
        "since": START.isoformat(),
    }
    _job(client, owner, "/api/ingest/runs", body)


def _plan(client, owner, **over) -> dict:
    body = {
        "name": "Two funds",
        "amount": 1_000.0,
        "currency": "USD",
        "cadence": "monthly",
        "first_date": AS_OF.isoformat(),
        "target": {"kind": "mix", "weights": {"RISE.US": 0.6, "WAVE.US": 0.4}},
        "runs_as": "remind",
        "portfolio_id": DEFAULT_PORTFOLIO_ID,
    } | over
    resp = client.post("/api/plans", json=body, headers=owner)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _count(settings, table: str, where: str = "", params: list | None = None) -> int:
    with SqliteState(settings.state.path) as state:
        return int(state.sql(f"SELECT COUNT(*) FROM {table} {where}", params or [])[0][0])


def test_a_reminder_plan_sends_its_first_list_to_telegram_with_no_broker(
    client, owner, settings, spy, telegram, app
):
    services = app.state.services
    services.plans._clock = lambda: FIXED
    _load_prices(client, owner)
    _link_telegram(client, owner, app, telegram)

    plan = _plan(client, owner)
    assert plan["money"] == "real" and plan["status"] == "active"
    nxt = plan["next"]
    assert nxt["due_date"] == AS_OF.isoformat() and nxt["amount"] == 1_000.0
    assert {line["ticker"] for line in nxt["lines"]} == {"RISE.US", "WAVE.US"}
    assert all(line["price_date"] for line in nxt["lines"])

    out = services.plans.run(as_of=AS_OF)
    assert (out.worked, out.failed) == (1, 0)
    assert _deliver(settings, datetime.now(UTC) + timedelta(seconds=1)) == 1
    [(_, text)] = telegram.sent
    assert "Plan due: Two funds" in text and "1000" not in text and "1,000" not in text
    assert f"/plans/{plan['id']}" in text

    # nothing traded, no broker was ever asked
    assert _count(settings, "orders") == 0 and _count(settings, "fills") == 0
    assert spy.calls == []
    # the run again that day: nothing new
    services.plans.run(as_of=AS_OF)
    assert _deliver(settings, datetime.now(UTC) + timedelta(seconds=2)) == 0

    # the person marks the list: their own record, never a Stonks fill
    [day] = client.get(f"/api/plans/{plan['id']}/dates", headers=owner).json()
    assert day["state"] == "reminded"
    rise = next(line for line in day["lines"] if line["ticker"] == "RISE.US")
    done = client.post(
        f"/api/plans/{plan['id']}/dates/{AS_OF.isoformat()}/lines/RISE.US",
        json={"mark": "done", "price": rise["price"], "fee": 1.25},
        headers=owner,
    )
    assert done.status_code == 200, done.text
    assert done.json()["entered_by_you"] is True
    assert done.json()["entered_shares"] == rise["shares"]
    skipped = client.post(
        f"/api/plans/{plan['id']}/dates/{AS_OF.isoformat()}/lines/WAVE.US",
        json={"mark": "skipped"},
        headers=owner,
    )
    assert skipped.status_code == 200, skipped.text
    view = client.get(f"/api/plans/{plan['id']}", headers=owner).json()
    assert view["holdings"] == {"RISE.US": rise["shares"]}
    assert view["carried"] > 0  # WAVE's money waits for the next date
    assert _count(settings, "orders") == 0 and _count(settings, "fills") == 0


def test_a_simulated_plan_deposits_and_buys_once(client, owner, settings, spy, app):
    services = app.state.services
    services.plans._clock = lambda: FIXED
    services.manual_orders._clock = lambda: FIXED + timedelta(days=1)
    _load_prices(client, owner)
    plan = _plan(client, owner, runs_as="simulated")
    assert plan["money"] == "paper"

    for _ in range(3):  # the job again and again on the day
        services.plans.run(as_of=AS_OF)
    [day] = client.get(f"/api/plans/{plan['id']}/dates", headers=owner).json()
    assert day["state"] == "bought", day
    by_plan = "WHERE created_by = ?"
    actor = [f"plan:{plan['id']}"]
    assert _count(settings, "portfolio_cash_flows", by_plan, actor) == 1
    tickers = sorted(line["ticker"] for line in day["lines"] if line["status"] == "ordered")
    assert tickers == ["RISE.US", "WAVE.US"]
    assert _count(settings, "orders", "WHERE client_id LIKE ?", [f"%{plan['id']}%"]) == 2
    assert all(line["entered_by_you"] is False for line in day["lines"])
    assert spy.calls == [] or all(c.endswith(":simulated") for c in spy.calls)
    # a deposit lost its mark (a stop between the two writes): still one
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE invest_plan_dates SET state = 'working', deposit_flow_id = NULL"
            " WHERE plan_id = ?",
            [plan["id"]],
        )
    services.plans.run(as_of=AS_OF)
    assert _count(settings, "portfolio_cash_flows", by_plan, actor) == 1
    assert _count(settings, "orders", "WHERE client_id LIKE ?", [f"%{plan['id']}%"]) == 2
    assert date.fromisoformat(day["due_date"]) == AS_OF
