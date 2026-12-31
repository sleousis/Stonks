"""The money of a plan at a broker: a lapsed login (REQ-LEAD-PLAN-13), short
cash and its question (REQ-LEAD-CASH-4), planned and real cost
(REQ-LEAD-COST-4) and the broker's own recurring plan (REQ-LEAD-BUY-9)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from stonks.accounts import Role
from stonks.app.plan_costs import cost_view
from stonks.plans.runner import (
    BrokerTrade,
    PlannedCost,
    carried,
    catch_up,
    choose_money,
    run_plans,
    totals,
)
from stonks.plans.sizing import BuyRules
from stonks.portfolio.lots import LotSettings
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import add_user
from tests.unit.plan_helpers import FakeBook, make_plan, plan_dates, plan_lines, plan_terms

DUE = date(2026, 3, 2)
KEY = "2026-03-02"
AT_BROKER = {"acts": "auto", "book": "broker"}


@pytest.fixture
def state(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    owner = add_user(path, "pat@example.com", Role.TRADER)
    with SqliteState(path) as s:
        s.owner = owner  # type: ignore[attr-defined]
        yield s


def _book(**over) -> FakeBook:
    return FakeBook({"AAA.US": 40.0, "BBB.US": 25.0}, **over)


def _run(state, book, *days: int) -> None:
    for day in days:
        run_plans(state, book, date(2026, 3, day))


# ---- a lapsed login (PLAN-13) ------------------------------------------------------------


def test_a_lapsed_login_is_told_every_trading_day_and_then_missed(state) -> None:
    plan = make_plan(state, **AT_BROKER)
    book = _book(login=False)
    _run(state, book, 2, 2, 3, 4, 5, 6, 7, 8)  # Saturday and Sunday change nothing
    assert plan_dates(state, plan.id)[KEY]["state"] == "working"
    assert len({e.dedupe_key for e in book.events}) == 5
    _run(state, book, 9)  # the fifth trading day after the date is the last try
    assert plan_dates(state, plan.id)[KEY]["state"] == "working"
    assert "last try" in book.events[-1].body
    _run(state, book, 10)
    row = plan_dates(state, plan.id)[KEY]
    assert row["state"] == "missed" and "login was not approved" in row["reason"]
    assert row["money_choice"] is None  # the money was never the question
    assert len({e.dedupe_key for e in book.events}) == 7
    assert book.orders == {} and carried(state, plan.id, "broker_paper") == 0
    _run(state, book, 11)
    assert len({e.dedupe_key for e in book.events}) == 7


def test_after_the_login_is_back_it_buys_once_and_only_at_a_fresh_price(state) -> None:
    plan = make_plan(state, **AT_BROKER)
    book = _book(login=False, quote_day=date(2026, 2, 27))
    _run(state, book, 2, 3)
    book.login = True
    _run(state, book, 4)  # prices of Friday: too old for Wednesday
    assert book.orders == {}
    book.quote_day = date(2026, 3, 4)
    _run(state, book, 5, 5)
    assert len(book.orders) == 2
    book.login = False  # a lapse after the orders are out changes nothing
    _run(state, book, 6)
    assert len(book.orders) == 2 and plan_dates(state, plan.id)[KEY]["state"] == "working"


def test_a_login_that_works_changes_nothing(state) -> None:
    make_plan(state, **AT_BROKER)
    book = _book(quote_day=date(2026, 2, 27))
    _run(state, book, 2)
    assert len(book.orders) == 2


# ---- short cash (CASH-4) -----------------------------------------------------------------


def test_missing_money_is_told_three_business_days_ahead_once(state) -> None:
    make_plan(state, first_date=DUE, today=date(2026, 2, 20), **AT_BROKER)
    book = _book(cash=150.0)
    run_plans(state, book, date(2026, 2, 24))
    assert book.events == []
    # Monday 2 March: Wednesday 25 February is three business days before
    for day in (25, 26, 27):
        run_plans(state, book, date(2026, 2, day))
    assert {e.dedupe_key for e in book.events} == {book.events[0].dedupe_key}
    assert book.titles()[0] == "Money for the plan is not there yet"


@pytest.mark.parametrize("over", [{"cash": 200.0}, {"cash": None}, {"cash": 0.0, "login": False}])
def test_money_that_is_there_or_not_known_is_never_called_missing(state, over) -> None:
    make_plan(state, today=date(2026, 2, 20), **AT_BROKER)
    book = _book(**over)
    run_plans(state, book, date(2026, 2, 26))
    assert book.events == []


def test_a_paper_plan_and_a_reminder_say_nothing_about_money(state) -> None:
    for acts in ("auto", "remind"):
        make_plan(state, today=date(2026, 2, 20), portfolio_id=f"pf_{acts}", acts=acts)
    book = _book(cash=0.0)
    run_plans(state, book, date(2026, 2, 26))
    assert book.events == []


def _missed(state, cash: float = 150.0):
    plan = make_plan(state, **AT_BROKER)
    book = _book(cash=cash)
    _run(state, book, 2, 3, 4, 5, 6, 9)
    row = plan_dates(state, plan.id)[KEY]
    assert (row["state"], row["money_choice"]) == ("missed", "asked")
    assert "skip" in book.events[-1].body and "invest what arrived" in book.events[-1].body
    return plan, book


def test_no_answer_is_skip(state) -> None:
    plan, book = _missed(state)
    book.cash = 1_000.0
    _run(state, book, 10, 20)
    assert plan_dates(state, plan.id)[KEY]["state"] == "missed" and book.orders == {}


def test_skip_closes_the_question(state) -> None:
    plan, book = _missed(state)
    assert choose_money(state, book, plan.id, DUE, date(2026, 3, 10), "skip") == "missed"
    assert plan_dates(state, plan.id)[KEY]["money_choice"] == "skip"
    with pytest.raises(ValueError, match="does not ask"):
        choose_money(state, book, plan.id, DUE, date(2026, 3, 10), "wait")


def test_invest_what_arrived_spends_that_and_puts_in_no_more(state) -> None:
    plan, book = _missed(state)
    day = date(2026, 3, 10)
    assert choose_money(state, book, plan.id, DUE, day, "invest_what_arrived") == "working"
    spent = sum(q * book.quotes[t] for t, q in book.orders.values())
    assert 0 < spent <= 150.0
    book.fill_all()
    _run(state, book, 11)
    row = plan_dates(state, plan.id)[KEY]
    assert (row["state"], row["amount"]) == ("bought", 150.0)
    money = totals(state, plan.id, "broker_paper")
    assert money.deposited == 15_000
    assert money.invested + money.fees + money.waiting + money.carried == money.deposited


def test_invest_what_arrived_never_spends_more_than_the_plan(state) -> None:
    plan, book = _missed(state)
    book.cash = 9_000.0
    choose_money(state, book, plan.id, DUE, date(2026, 3, 10), "invest_what_arrived")
    assert plan_dates(state, plan.id)[KEY]["amount"] == 200.0
    assert sum(q * book.quotes[t] for t, q in book.orders.values()) <= 200.0


@pytest.mark.parametrize(("cash", "why"), [(0.0, "no money has arrived"), (None, "did not say")])
def test_nothing_that_arrived_cannot_be_invested(state, cash, why) -> None:
    plan, book = _missed(state)
    book.cash = cash
    with pytest.raises(ValueError, match=why):
        choose_money(state, book, plan.id, DUE, date(2026, 3, 10), "invest_what_arrived")
    row = plan_dates(state, plan.id)[KEY]
    assert (row["state"], row["money_choice"]) == ("missed", "asked")


def test_wait_looks_for_five_more_trading_days(state) -> None:
    plan, book = _missed(state)
    assert choose_money(state, book, plan.id, DUE, date(2026, 3, 10), "wait") == "working"
    _run(state, book, 11, 12, 13, 16)
    assert plan_dates(state, plan.id)[KEY]["state"] == "working"
    book.cash = 200.0
    _run(state, book, 17)
    assert len(book.orders) == 2


def test_waiting_in_vain_asks_again(state) -> None:
    plan, book = _missed(state)
    choose_money(state, book, plan.id, DUE, date(2026, 3, 10), "wait")
    _run(state, book, 11, 12, 13, 16, 17)
    row = plan_dates(state, plan.id)[KEY]
    assert (row["state"], row["money_choice"]) == ("missed", "asked")


def test_a_refusal_while_choosing_leaves_the_question_open(state) -> None:
    plan, book = _missed(state)
    book.blockers = ["the broker connection is broken"]
    with pytest.raises(ValueError, match="connection is broken"):
        choose_money(state, book, plan.id, DUE, date(2026, 3, 10), "wait")
    row = plan_dates(state, plan.id)[KEY]
    assert (row["state"], row["money_choice"]) == ("missed", "asked") and book.orders == {}


# ---- planned and real cost (COST-4) ------------------------------------------------------


def test_the_real_cost_of_a_date_stands_beside_the_planned_one(state) -> None:
    plan = make_plan(state, **AT_BROKER)
    book = _book(cost=PlannedCost(fee=2.0, conversion=2.1))
    _run(state, book, 2)
    book.fill_all(fee=1.25)
    _run(state, book, 3)

    def view():
        dates = list(plan_dates(state, plan.id).values())
        lines = list(plan_lines(state, plan.id, KEY).values())
        return cost_view(plan, "broker_paper", dates, lines)

    [before] = view().dates
    assert (before.planned, before.real, before.conversion_unknown) == (4.1, 2.5, True)
    book.conversions[DUE] = 2.0  # the broker reported it a day later
    _run(state, book, 4)
    now = view()
    assert (now.dates[0].real, now.cost, now.put_in) == (4.5, 4.5, 200.0)
    assert now.share == pytest.approx(0.0225) and now.conversion_unknown is False


def test_a_cost_that_cannot_be_worked_out_never_stops_a_buy(state, monkeypatch) -> None:
    make_plan(state, **AT_BROKER)
    book = _book()

    def broken(*_a):
        raise OSError("the lake is busy")

    monkeypatch.setattr(book, "planned_cost", broken)
    _run(state, book, 2)
    assert len(book.orders) == 2


# ---- the broker's own recurring plan (BUY-9) ---------------------------------------------


def _own_plan(state):
    plan = make_plan(state, broker_plan=True)
    book = _book(buy_rules=BuyRules(lots=LotSettings().rule("fractional")))
    _run(state, book, 2)
    return plan, book


def _trade(i: int, ticker: str, day: int, shares: float, price: float, fee: float = 0.0):
    return BrokerTrade(i, ticker, date(2026, 3, day), shares, price, fee)


def test_only_a_reminder_on_a_mix_can_leave_the_buying_to_the_broker() -> None:
    assert plan_terms(broker_plan=True).broker_plan
    for over in ({"acts": "auto"}, {"target": {"kind": "strategy", "strategy_id": "s"}}):
        with pytest.raises(ValidationError, match="own plan"):
            plan_terms(broker_plan=True, **over)


def test_the_synced_buys_fill_in_the_list_and_nothing_is_ordered(state) -> None:
    plan, book = _own_plan(state)
    assert "Stonks sends no order" in book.events[0].body
    book.trades = [_trade(1, "AAA.US", 3, 2.0, 39.0), _trade(2, "AAA.US", 3, 0.55, 39.0, 0.35),
                   _trade(3, "BBB.US", 4, 3.9, 25.5)]  # fmt: skip
    _run(state, book, 5)
    lines = plan_lines(state, plan.id, KEY)
    assert lines["AAA.US"]["entered_shares"] == pytest.approx(2.55)
    assert lines["AAA.US"]["entered_fee"] == pytest.approx(0.35)
    assert (lines["AAA.US"]["broker_trade_id"], lines["BBB.US"]["broker_trade_id"]) == (1, 3)
    assert book.orders == {}
    _run(state, book, 6)
    assert plan_lines(state, plan.id, KEY)["AAA.US"]["entered_shares"] == pytest.approx(2.55)


@pytest.mark.parametrize(
    "trade",
    [
        _trade(1, "AAA.US", 3, 10.0, 40.0),  # much more than the line: a buy by hand
        _trade(1, "AAA.US", 25, 2.5, 40.0),  # weeks later
        _trade(1, "CCC.US", 3, 2.5, 40.0),
    ],
)
def test_a_buy_that_does_not_fit_the_list_is_left_alone(state, trade) -> None:
    plan, book = _own_plan(state)
    book.trades = [trade]
    run_plans(state, book, date(2026, 3, 26))
    assert all(ln["status"] == "open" for ln in plan_lines(state, plan.id, KEY).values())


def test_one_buy_never_counts_for_two_dates(state) -> None:
    plan = make_plan(state, broker_plan=True, cadence="weekly")
    book = _book(buy_rules=BuyRules(lots=LotSettings().rule("fractional")))
    _run(state, book, 2, 9)
    book.trades = [_trade(1, "AAA.US", 9, 2.5, 40.0)]
    _run(state, book, 10, 11)
    done = [
        due
        for due in (KEY, "2026-03-09")
        if plan_lines(state, plan.id, due)["AAA.US"]["status"] != "open"
    ]
    assert len(done) == 1


def test_a_list_the_broker_buys_is_never_asked_about_again(state) -> None:
    _plan, book = _own_plan(state)
    run_plans(state, book, DUE + timedelta(days=4))
    assert len(book.events) == 1


def test_a_plain_reminder_is_not_filled_in_by_a_sync(state) -> None:
    plan = make_plan(state)
    book = _book(trades=[_trade(1, "AAA.US", 3, 2.5, 40.0)])
    _run(state, book, 2, 3)
    assert plan_lines(state, plan.id, KEY)["AAA.US"]["status"] == "open"


def test_catching_up_a_date_missed_for_another_reason_still_works(state) -> None:
    plan = make_plan(state, **AT_BROKER)
    book = _book(login=False)
    _run(state, book, 2, 3, 4, 5, 6, 9, 10)
    assert plan_dates(state, plan.id)[KEY]["state"] == "missed"
    book.login = True
    assert catch_up(state, book, plan.id, DUE, date(2026, 3, 11)) == "working"
    assert len(book.orders) == 2
