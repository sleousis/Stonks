"""The broker checks compare the account rules' numbers (REQ-EXEC-REC-9) and
say what a difference is worth and why (REQ-EXEC-REC-13). No network."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from stonks.accounts.rules import AccountProfile
from stonks.accounts.rules.profiles import set_profile
from stonks.core.corporate_actions import CorporateActions, Split
from stonks.core.types import Order
from stonks.production.live.checks import get_report
from tests.fakes.ib_gateway import AAPL, FakeIbGateway
from tests.integration.test_live_checks import MON, PF, bought, check, ib_broker

SELL = "t2-s1-AAPL.US-sell"


@pytest.fixture
def gw():
    return FakeIbGateway()


def sold(state, gw, broker, qty=4):
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
        " created_at, updated_at, portfolio_id) VALUES (?, 'AAPL.US', 'sell', ?, 'market',"
        " 'pending', 'submitted', ?, ?, ?)",
        [SELL, qty, MON.isoformat(), MON.isoformat(), PF],
    )
    broker.place_order(
        Order(client_id=SELL, ticker="AAPL.US", side="sell", quantity=qty, decision_price=200.0)
    )
    gw.fill(SELL, qty, 200.0, commission=1.0)


def rules(result):
    return [i for i in result.report.items if i.kind == "rules_mismatch"]


def test_settled_cash_that_differs_is_reported_and_never_halts(state, gw):
    set_profile(state, AccountProfile(PF, "us"), actor="user:u")
    broker = ib_broker(state, gw)
    gw.set_values(TotalCashValue="50000", SettledCash="48000")

    result = check(state, broker, "sod")
    [item] = rules(result)
    assert (item.key, item.ours, item.broker) == ("settled_cash", 50_000.0, 48_000.0)
    assert item.value == pytest.approx(2000) and item.cause == "external_trade"
    assert result.status == "warn" and result.may_submit


def test_our_unsettled_sale_explains_the_brokers_settled_cash(state, gw):
    set_profile(state, AccountProfile(PF, "us"), actor="user:u")
    broker = ib_broker(state, gw)
    bought(state, gw, broker)
    sold(state, gw, broker)
    gw.set_position(AAPL, 6)
    gw.set_values(TotalCashValue="50000", SettledCash=str(50_000 - 800))
    result = check(state, broker, "eod")
    assert rules(result) == [], result.report.items


def test_the_day_trade_count_of_a_small_us_margin_account_is_compared(state, gw):
    set_profile(state, AccountProfile(PF, "us", account_type="margin"), actor="user:u")
    broker = ib_broker(state, gw)
    gw.set_values(NetLiquidation="20000", DayTradesRemaining="1")
    [item] = rules(check(state, broker, "eod"))
    assert (item.key, item.ours, item.broker, item.value) == ("day_trades", 0, 2, None)

    gw.set_values(NetLiquidation="90000")  # over the threshold the rule is off
    assert rules(check(state, broker, "eod")) == []


def test_nothing_is_compared_without_an_account_profile(state, gw):
    broker = ib_broker(state, gw)
    gw.set_values(TotalCashValue="50000", SettledCash="1")
    assert rules(check(state, broker, "sod")) == []


def test_a_missing_share_says_its_value_and_a_trade_outside_stonks(state, gw):
    broker = ib_broker(state, gw)
    bought(state, gw, broker)
    gw.set_position(AAPL, 7)
    result = check(state, broker)
    [item] = result.report.items
    assert (item.difference, item.cause) == (-3, "external_trade")
    assert item.value == pytest.approx(600)  # the last fill, with no quote
    assert get_report(state, result.report.id).items == (item,)


def test_a_split_is_applied_before_the_comparison(state, gw):
    broker = ib_broker(state, gw)
    bought(state, gw, broker)
    gw.set_position(AAPL, 40)
    day = (MON + timedelta(days=1)).date()
    split = CorporateActions.from_events([Split("AAPL.US", day, 4.0)])
    after = check(state, broker, now=MON + timedelta(days=1), actions=split)
    assert after.status == "clean"

    gw.positions_by_account.clear()
    gw.set_position(AAPL, 10)  # the broker is a step behind
    late = check(state, broker, now=MON + timedelta(days=1), actions=split)
    assert [i.cause for i in late.report.items] == ["corporate_action"]


def test_the_submit_gate_reads_the_splits(state, gw, monkeypatch):
    """A split day is no drift when tickets are about to go out."""
    from stonks.production import submit

    seen: list[object] = []

    def gate(*_a, **kw):
        seen.append(kw["actions"])
        raise RuntimeError("stop here")

    monkeypatch.setattr(submit, "submit_gate", gate)
    broker = ib_broker(state, gw)
    bought(state, gw, broker)
    check(state, broker)
    actions = CorporateActions.from_events([Split("AAPL.US", date(2026, 9, 29), 4.0)])
    asked: list[list[str]] = []
    run = submit._Run(
        risk=None, live=submit.LiveSettings(), publish=None,
        actions_for=lambda t: (asked.append(list(t)), actions)[1],
    )  # fmt: skip
    from stonks.core.clock import FakeClock

    out = submit._submit_portfolio(state, PF, [], lambda _p: broker, FakeClock(MON), run)
    assert out.status == "error"
    assert asked == [["AAPL.US"]] and seen == [actions]
