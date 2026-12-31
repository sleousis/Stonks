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
        "acts": "remind",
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
    [day] = client.get(f"/api/plans/{plan['id']}/dates", headers=owner).json()["items"]
    assert day["state"] == "reminded"
    rise = next(line for line in day["lines"] if line["ticker"] == "RISE.US")
    # each money figure names its currency, and an entry in another is refused
    assert day["currency"] == rise["currency"] == "USD"
    other = client.post(
        f"/api/plans/{plan['id']}/dates/{AS_OF.isoformat()}/lines/RISE.US",
        json={"mark": "done", "price": rise["price"], "currency": "EUR"},
        headers=owner,
    )
    assert other.status_code == 422 and "USD" in other.text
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
    plan = _plan(client, owner, acts="auto")
    assert plan["money"] == "paper"

    for _ in range(3):  # the job again and again on the day
        services.plans.run(as_of=AS_OF)
    [day] = client.get(f"/api/plans/{plan['id']}/dates", headers=owner).json()["items"]
    assert day["state"] == "bought", day
    by_plan = "WHERE created_by = ?"
    actor = [f"plan:{plan['id']}"]
    assert _count(settings, "portfolio_cash_flows", by_plan, actor) == 1
    tickers = sorted(line["ticker"] for line in day["lines"] if line["status"] == "ordered")
    assert tickers == ["RISE.US", "WAVE.US"]
    assert _count(settings, "orders", "WHERE client_id LIKE ?", [f"%{plan['id']}%"]) == 2
    assert all(line["entered_by_you"] is False for line in day["lines"])
    assert spy.calls == [] or all(c.endswith(":simulated") for c in spy.calls)
    assert _count(settings, "invest_plan_lines", "WHERE filled_shares > 0") == 2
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


def test_a_tap_while_a_trading_run_works_asks_to_try_again(client, owner, settings, app):
    """Buying a missed date during a trading run is a plain conflict, never a
    server error, and works once the run has finished."""
    services = app.state.services
    services.plans._clock = lambda: FIXED
    services.manual_orders._clock = lambda: FIXED + timedelta(days=1)
    _load_prices(client, owner)
    plan = _plan(client, owner, acts="auto")
    day = AS_OF.isoformat()
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO invest_plan_dates (plan_id, due_date, owner_id, version, state,"
            " created_at, updated_at) SELECT id, ?, owner_id, 1, 'missed', created_at, updated_at"
            " FROM invest_plans WHERE id = ?",
            [day, plan["id"]],
        )
        state.execute(
            "INSERT INTO tick_runs (id, started_at, status) VALUES ('t-run', ?, 'running')",
            [FIXED.isoformat()],
        )
    url = f"/api/plans/{plan['id']}/dates/{day}/catch-up"
    busy = client.post(url, headers=owner)
    assert busy.status_code == 409 and "trading run" in busy.text, busy.text
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE tick_runs SET status = 'ok' WHERE id = 't-run'")
    # nothing started, so the date still offers the tap
    [waiting] = client.get(f"/api/plans/{plan['id']}/dates", headers=owner).json()["items"]
    assert waiting["state"] == "missed"
    done = client.post(url, headers=owner)
    assert done.status_code == 200 and done.json()["state"] == "bought", done.text


def test_a_plan_never_follows_its_portfolio_to_a_broker(client, owner, settings, app):
    """The portfolio moved to a broker after the plan was made. A plan on
    paper stays on paper: it buys on the paper account beside the portfolio,
    and the broker's book sees no deposit and no order."""
    services = app.state.services
    services.plans._clock = lambda: FIXED
    services.manual_orders._clock = lambda: FIXED + timedelta(days=1)
    _load_prices(client, owner)
    plan = _plan(client, owner, acts="auto")
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET kind = 'broker' WHERE id = ?", [DEFAULT_PORTFOLIO_ID])
    services.plans.run(as_of=AS_OF)
    [day] = client.get(f"/api/plans/{plan['id']}/dates", headers=owner).json()["items"]
    assert (day["state"], day["book"]) == ("bought", "paper"), day
    here = "WHERE portfolio_id = ?"
    for table, rows in (("portfolio_cash_flows", 1), ("orders", 2)):
        assert _count(settings, table) == rows
        assert _count(settings, table, here, [DEFAULT_PORTFOLIO_ID]) == 0


def test_a_plan_puts_nothing_in_once_its_portfolio_trades_real_money(
    client, owner, settings, app, monkeypatch
):
    """The installation now trades the default portfolio at a broker: no
    deposit and no order, whatever the plan says."""
    services = app.state.services
    services.plans._clock = lambda: FIXED
    _load_prices(client, owner)
    plan = _plan(client, owner, acts="auto")
    monkeypatch.setattr("stonks.app.plan_actions.trades_at_broker", lambda *_a: True)
    out = services.plans.run(as_of=AS_OF)
    assert out.failed == 1
    assert _count(settings, "portfolio_cash_flows") == 0 and _count(settings, "orders") == 0
    # and a tap on it says so in words, never as a server error
    tap = client.post(f"/api/plans/{plan['id']}/dates/{AS_OF}/catch-up", headers=owner)
    assert tap.status_code == 409 and "no longer simulated" in tap.text, tap.text


def _small_portfolio(client, owner, currency: str = "USD") -> str:
    made = client.post(
        "/api/portfolios",
        json={"name": "Savings", "initial_cash": 1_000.0, "base_currency": currency},
        headers=owner,
    )
    assert made.status_code == 201, made.text
    return made.json()["id"]


def test_a_plan_buys_on_a_portfolio_made_for_it(client, owner, settings, app):
    """The usual case: a small portfolio with nothing else in it. Each buy is
    above a tenth of its value, where an order typed by hand asks for its
    amount again. The person set the plan's amount when they saved it, so
    the buys go out (a limit may still make them smaller)."""
    services = app.state.services
    services.plans._clock = lambda: FIXED
    services.manual_orders._clock = lambda: FIXED + timedelta(days=1)
    _load_prices(client, owner)
    plan = _plan(client, owner, acts="auto", portfolio_id=_small_portfolio(client, owner))
    assert services.plans.run(as_of=AS_OF).worked == 1
    [day] = client.get(f"/api/plans/{plan['id']}/dates", headers=owner).json()["items"]
    lines = {line["ticker"]: line for line in day["lines"]}
    assert day["state"] == "bought", day
    assert {line["status"] for line in lines.values()} == {"ordered"}, day
    assert all(0 < line["filled_shares"] <= line["shares"] for line in lines.values())


def test_a_foreign_fill_counts_in_the_plans_currency(client, owner, settings, app):
    """The order fills in dollars and the plan is in euros: what the date
    spent, carries and shows is in euros, as every money figure says."""
    services = app.state.services
    services.plans._clock = lambda: FIXED
    services.manual_orders._clock = lambda: FIXED + timedelta(days=1)
    _load_prices(client, owner)
    with services.context.lake() as lake:
        lake.con.execute("UPDATE instruments SET currency = 'USD'")
        lake.con.execute("INSERT INTO fx_rates VALUES ('EUR', 'USD', '2026-03-30', 2.0, 'test')")
    plan = _plan(
        client,
        owner,
        acts="auto",
        currency="EUR",
        portfolio_id=_small_portfolio(client, owner, "EUR"),
    )
    services.plans.run(as_of=AS_OF)
    [day] = client.get(f"/api/plans/{plan['id']}/dates", headers=owner).json()["items"]
    bought = [line for line in day["lines"] if line["status"] == "ordered"]
    assert bought, day
    for line in bought:  # listed and filled at the same close, both in euros
        assert abs(line["fill_price"] / line["price"] - 1) < 0.05, line
    spent = sum(line["filled_shares"] * line["fill_price"] for line in bought)
    assert abs(day["carried_out"] - (1_000.0 - spent)) < 0.02


def test_a_first_date_years_ahead_never_breaks_the_plans_page(client, owner, app):
    """An exchange calendar knows its holidays about a year ahead."""
    app.state.services.plans._clock = lambda: FIXED
    plan = _plan(
        client,
        owner,
        first_date="2045-01-02",
        target={"kind": "mix", "weights": {"VOD.LSE": 1.0}},
    )
    assert plan["next"]["due_date"] == "2045-01-02"
    listed = client.get("/api/plans", headers=owner)
    assert listed.status_code == 200, listed.text
    assert listed.json()["items"][0]["next"]["trade_date"] == "2045-01-02"
