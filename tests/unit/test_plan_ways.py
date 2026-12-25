"""The three ways a plan acts (REQ-LEAD-PLAN-3), the one repeat of an
unanswered list (REQ-LEAD-MSG-3), tickers a plan stops buying
(REQ-LEAD-PLAN-11) and splits between a list and the purchase
(REQ-LEAD-PLAN-12), over a real state file and fake actions."""

from __future__ import annotations

import itertools
import re
from datetime import date, timedelta

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.core.corporate_actions import Split
from stonks.plans.books import paper_days, plan_book
from stonks.plans.runner import (
    Fill,
    PlanStopped,
    answer_date,
    carried,
    catch_up,
    holdings,
    mark_line,
    reserved,
    run_plans,
    totals,
)
from stonks.plans.splits import SplitQuestion
from stonks.plans.stops import TickerStop, open_stops
from stonks.plans.store import set_status
from stonks.production.live.stages import change_stage
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import add_user
from tests.unit.plan_helpers import FakeBook, Stop, make_plan, plan_dates, plan_lines, plan_terms

DUE = date(2026, 3, 2)
APRIL = date(2026, 4, 2)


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


def _to_stage(state, pid: str, *stages: str) -> None:
    for stage in stages:
        change_stage(
            state,
            pid,
            stage,  # type: ignore[arg-type]
            actor="t",
            reason="r",
            gate_report={"target": stage, "passed": True},
        )


def _broker_portfolio(state) -> str:
    """A portfolio at a broker whose live stage is the broker's paper account."""
    owner = Scope.for_user(UserRepository(state).get(state.owner))
    pid = PortfolioRepository(state).create(owner, name="At a broker").id
    state.execute("UPDATE portfolios SET kind = 'broker' WHERE id = ?", [pid])
    _to_stage(state, pid, "gateway_readonly", "broker_paper")
    return pid


# ---- how a plan starts and what it may be (PLAN-3) -----------------------------------------


def test_a_plan_starts_as_a_reminder_and_names_its_ways() -> None:
    terms = plan_terms()
    assert terms.acts == "remind" and terms.book == "paper"
    with pytest.raises(ValidationError, match="only reminds"):
        plan_terms(book="broker")
    with pytest.raises(ValidationError, match="standing order"):
        plan_terms(acts="auto", book="broker", target={"kind": "strategy", "strategy_id": "s"})


def test_the_book_follows_the_way_it_acts_and_the_stage(state) -> None:
    assert plan_book(state, "pf_x", plan_terms()) == "own"
    assert plan_book(state, "pf_x", plan_terms(acts="ask")) == "paper"
    assert plan_book(state, "pf_x", plan_terms(acts="auto", book="broker")) == "broker_paper"


def test_ask_me_first_buys_nothing_until_a_yes(state) -> None:
    plan = make_plan(state, acts="ask")
    book = _book()
    run_plans(state, book, DUE)
    row = plan_dates(state, plan.id)["2026-03-02"]
    assert row["state"] == "reminded" and row["answer"] == "waiting"
    assert book.deposits == {} and book.orders == {}
    assert carried(state, plan.id, "paper") == 0
    assert "waits for your yes" in book.events[0].body
    run_plans(state, book, DUE + timedelta(days=1))
    assert book.orders == {} and len(book.events) == 1

    assert answer_date(state, book, plan.id, DUE, date(2026, 3, 4), yes=True) == "bought"
    assert len(book.deposits) == 1 and len(book.orders) == 2
    assert holdings(state, plan.id, "paper") == {"AAA.US": 2.0, "BBB.US": 4.0}
    with pytest.raises(ValueError, match="does not wait"):
        answer_date(state, book, plan.id, DUE, date(2026, 3, 4), yes=True)


def test_a_no_or_no_answer_closes_the_date_and_puts_no_money_in(state) -> None:
    plan = make_plan(state, acts="ask")
    book = _book()
    run_plans(state, book, DUE)
    assert answer_date(state, book, plan.id, DUE, DUE, yes=False) == "skipped"
    run_plans(state, book, APRIL)
    run_plans(state, book, date(2026, 5, 4))  # nobody answered April
    dates = plan_dates(state, plan.id)
    assert dates["2026-03-02"]["reason"] == "you said no to this date"
    assert dates["2026-04-02"]["state"] == "skipped"
    assert "did not answer" in dates["2026-04-02"]["reason"]
    assert dates["2026-05-02"]["answer"] == "waiting" and dates["2026-05-02"]["carried_in"] == 0
    assert book.orders == {} and book.deposits == {}
    with pytest.raises(ValueError):
        answer_date(state, book, plan.id, APRIL, date(2026, 5, 4), yes=True)


def test_a_paused_plan_takes_no_yes(state) -> None:
    plan = make_plan(state, acts="ask")
    book = _book()
    run_plans(state, book, DUE)
    set_status(state, plan.id, "pause", actor="user:x", today=DUE)
    with pytest.raises(ValueError, match="paused"):
        answer_date(state, book, plan.id, DUE, DUE, yes=True)
    assert book.orders == {}


# ---- at the broker (PLAN-3) ----------------------------------------------------------------


def test_a_date_at_the_broker_ends_when_its_tickets_do(state) -> None:
    plan = make_plan(state, acts="auto", book="broker")
    book = _book()
    run_plans(state, book, DUE)
    row = plan_dates(state, plan.id)["2026-03-02"]
    assert row["state"] == "working" and row["book"] == "broker_paper"
    assert set(book.asked.values()) == {False}
    assert book.deposits == {}  # Stonks never moves money at a broker
    assert book.events[0].portfolio_id == "pf_x" and book.events[0].live is False
    keys = {t: k for k, (t, _) in book.orders.items()}
    book.outcomes[f"tkt:{keys['AAA.US']}"] = Fill("filled", keys["AAA.US"], 2.0, 41.0, fee=1.0)
    book.outcomes[f"tkt:{keys['BBB.US']}"] = Fill("refused", keys["BBB.US"], reason="it expired")
    run_plans(state, book, date(2026, 3, 3))
    row = plan_dates(state, plan.id)["2026-03-02"]
    assert row["state"] == "bought"
    assert holdings(state, plan.id, "broker_paper") == {"AAA.US": 2.0}
    assert holdings(state, plan.id, "paper") == {}  # books are never mixed
    # 200 put in, 82 bought, 1 in fees, the rest of the money is carried
    assert carried(state, plan.id, "broker_paper") == pytest.approx(117.0)
    assert len(book.events) == 1


def test_ask_me_first_at_the_broker_holds_the_tickets(state) -> None:
    plan = make_plan(state, acts="ask", book="broker")
    book = _book()
    run_plans(state, book, DUE)
    assert set(book.asked.values()) == {True}
    assert "Tickets page" in book.events[0].body
    assert plan_dates(state, plan.id)["2026-03-02"]["state"] == "working"


def test_a_refusal_at_the_broker_is_missed_with_the_reason(state) -> None:
    plan = make_plan(state, acts="auto", book="broker")
    book = _book(blockers=["verify your email address"])
    run_plans(state, book, DUE)
    row = plan_dates(state, plan.id)["2026-03-02"]
    assert row["state"] == "missed" and "verify your email address" in row["reason"]
    assert book.orders == {} and book.titles() == ["Plan date missed"]
    with pytest.raises(ValueError, match="verify your email"):
        catch_up(state, book, plan.id, DUE, DUE)
    book.blockers = []
    assert catch_up(state, book, plan.id, DUE, DUE) == "working"
    assert len(book.orders) == 2


def test_short_money_waits_five_trading_days_and_never_borrows(state) -> None:
    plan = make_plan(state, acts="auto", book="broker")
    book = _book(cash=150.0)
    for day in range(2, 7):  # Monday to Friday
        run_plans(state, book, date(2026, 3, day))
        assert plan_dates(state, plan.id)["2026-03-02"]["state"] == "working"
    assert book.orders == {} and book.titles() == ["Plan waits for its money"]
    run_plans(state, book, date(2026, 3, 9))
    row = plan_dates(state, plan.id)["2026-03-02"]
    assert row["state"] == "missed" and "within 5 trading days" in row["reason"]
    assert book.orders == {} and carried(state, plan.id, "broker_paper") == 0


def test_money_that_arrives_in_time_is_used(state) -> None:
    plan = make_plan(state, acts="auto", book="broker")
    book = _book(cash=None)  # the broker did not answer
    run_plans(state, book, DUE)
    # never told as missing money: Stonks does not know that
    assert plan_dates(state, plan.id)["2026-03-02"]["reason"] == (
        "your broker did not say how much money is free in the plan's currency"
    )
    assert book.titles() == ["Plan waits for your broker"]
    book.cash = 200.0
    run_plans(state, book, date(2026, 3, 4))
    assert len(book.orders) == 2
    book.fill_all()
    run_plans(state, book, date(2026, 3, 5))
    assert plan_dates(state, plan.id)["2026-03-02"]["state"] == "bought"


def test_a_broker_that_never_answers_ends_the_date_with_that_reason(state) -> None:
    plan = make_plan(state, acts="auto", book="broker")
    book = _book(cash=None)
    for day in (2, 3, 4, 5, 6, 9):
        run_plans(state, book, date(2026, 3, day))
    row = plan_dates(state, plan.id)["2026-03-02"]
    assert row["state"] == "missed"
    assert "your broker did not say within 5 trading days how much" in row["reason"]
    assert book.orders == {}
    assert book.titles() == ["Plan waits for your broker", "Plan date missed"]


def test_pausing_while_the_money_is_awaited_buys_nothing(state) -> None:
    plan = make_plan(state, acts="auto", book="broker")
    book = _book(cash=0.0)
    run_plans(state, book, DUE)
    set_status(state, plan.id, "pause", actor="user:x", today=DUE)
    book.cash = 1_000.0
    run_plans(state, book, date(2026, 3, 3))
    row = plan_dates(state, plan.id)["2026-03-02"]
    assert row["state"] == "skipped" and row["reason"] == "the plan was paused"
    assert book.orders == {}


def test_money_that_arrives_after_the_step_to_real_money_buys_for_real(state) -> None:
    """The date waited for its money on the broker's paper account. The
    portfolio moved to real money meanwhile, so what the date buys is real
    and is never counted as paper."""
    pid = _broker_portfolio(state)
    plan = make_plan(state, portfolio_id=pid, acts="auto", book="broker")
    book = _book(cash=0.0)
    run_plans(state, book, DUE)
    assert plan_dates(state, plan.id)["2026-03-02"]["book"] == "broker_paper"
    _to_stage(state, pid, "live_small")
    book.cash = 1_000.0
    run_plans(state, book, date(2026, 3, 3))
    book.fill_all()
    run_plans(state, book, date(2026, 3, 4))
    assert plan_dates(state, plan.id)["2026-03-02"]["book"] == "real"
    assert holdings(state, plan.id, "real") == {"AAA.US": 2.0, "BBB.US": 4.0}
    assert holdings(state, plan.id, "broker_paper") == {}


def test_a_yes_that_meets_a_trading_run_is_kept_and_worked_next(state) -> None:
    plan = make_plan(state, acts="ask")
    book = _book()
    run_plans(state, book, DUE)
    book.wait.add("deposit")
    assert answer_date(state, book, plan.id, DUE, DUE, yes=True) == "working"
    assert book.deposits == {}
    book.wait.clear()
    run_plans(state, book, date(2026, 3, 3))
    row = plan_dates(state, plan.id)["2026-03-02"]
    assert row["state"] == "bought" and row["answer"] == "approved"
    assert len(book.deposits) == 1 and len(book.orders) == 2


def test_a_yes_a_plan_may_not_act_on_is_taken_back(state) -> None:
    """The portfolio left the simulator after the list was sent: the person
    is told why, and the list still waits, with nothing put in."""

    class Moved(FakeBook):
        def deposit(self, plan, due, amount, day):
            raise PlanStopped("the plan's portfolio is no longer simulated")

    plan = make_plan(state, acts="ask")
    book = Moved({"AAA.US": 40.0, "BBB.US": 25.0})
    run_plans(state, book, DUE)
    with pytest.raises(PlanStopped, match="no longer simulated"):
        answer_date(state, book, plan.id, DUE, DUE, yes=True)
    row = plan_dates(state, plan.id)["2026-03-02"]
    assert (row["state"], row["answer"]) == ("reminded", "waiting")
    assert carried(state, plan.id, "paper") == 0


def test_a_kept_yes_counts_its_days_from_the_yes(state) -> None:
    """Asked on the 2nd and answered on the 20th: the yes is young, so the
    date is not late. A yes no run could act on for a week ends missed."""
    plan = make_plan(state, acts="ask")
    book = _book()
    run_plans(state, book, DUE)
    book.wait.add("deposit")
    answer_date(state, book, plan.id, DUE, date(2026, 3, 20), yes=True)
    with state.transaction():
        state.execute(
            "UPDATE invest_plan_dates SET answered_at = '2026-03-20T10:00:00+00:00'"
            " WHERE plan_id = ?",
            [plan.id],
        )
    run_plans(state, book, date(2026, 3, 23))
    assert plan_dates(state, plan.id)["2026-03-02"]["state"] == "working"
    out = run_plans(state, book, date(2026, 3, 31))
    row = plan_dates(state, plan.id)["2026-03-02"]
    assert out.missed == 1 and row["state"] == "missed"
    assert {ln["status"] for ln in plan_lines(state, plan.id, "2026-03-02").values()} == {"skipped"}
    # a tap still buys it, at the day's prices, with a new list
    book.wait.clear()
    book.quotes["AAA.US"] = 50.0
    assert catch_up(state, book, plan.id, DUE, date(2026, 3, 31)) == "reminded"
    assert plan_lines(state, plan.id, "2026-03-02")["AAA.US"]["price"] == 50.0
    assert answer_date(state, book, plan.id, DUE, date(2026, 3, 31), yes=True) == "bought"


def test_ending_a_plan_still_reads_what_its_orders_did(state) -> None:
    plan = make_plan(state, acts="auto", book="broker")
    book = _book()
    run_plans(state, book, DUE)
    set_status(state, plan.id, "end", actor="user:x", today=DUE)
    book.fill_all()
    run_plans(state, book, date(2026, 3, 3))
    assert plan_dates(state, plan.id)["2026-03-02"]["state"] == "bought"
    run_plans(state, book, APRIL)
    assert list(plan_dates(state, plan.id)) == ["2026-03-02"]


STEPS = ["claim", "lines", "tickets", "notify", "finish"]


@settings(
    deadline=None, max_examples=25, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(stops=st.lists(st.sampled_from(STEPS), min_size=1, max_size=4))
def test_stopping_at_any_step_never_orders_twice_at_the_broker(tmp_path_factory, stops) -> None:
    path = tmp_path_factory.mktemp("plans") / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    owner = add_user(path, "pat@example.com", Role.TRADER)
    book = _book()
    pending = list(stops)

    def crash(step: str) -> None:
        if pending and pending[0] == step:
            pending.pop(0)
            raise Stop(step)

    with SqliteState(path) as s:
        s.owner = owner  # type: ignore[attr-defined]
        plan = make_plan(s, acts="auto", book="broker")
    for _ in range(len(stops) + 2):
        with SqliteState(path) as s:
            book.fill_all()
            try:
                run_plans(s, book, DUE, crash=crash)
            except Stop:
                continue
    with SqliteState(path) as s:
        assert plan_dates(s, plan.id)["2026-03-02"]["state"] == "bought"
        assert holdings(s, plan.id, "broker_paper") == {"AAA.US": 2.0, "BBB.US": 4.0}
    assert len(book.orders) == 2


# ---- paper days (PLAN-3) -------------------------------------------------------------------


def test_paper_days_count_sessions_with_a_held_mix_and_no_halt(state) -> None:
    plan = make_plan(state, acts="auto")
    book = _book()
    run_plans(state, book, date(2026, 3, 1))  # a Sunday, before the first buy
    assert paper_days(state, plan.id) == 0
    run_plans(state, book, DUE)
    run_plans(state, book, DUE)  # the same day twice counts once
    run_plans(state, book, date(2026, 3, 3))
    book.halt = True
    run_plans(state, book, date(2026, 3, 4))
    book.halt = False
    run_plans(state, book, date(2026, 3, 7))  # a Saturday
    assert paper_days(state, plan.id) == 2


def test_a_reminder_plan_earns_no_paper_days(state) -> None:
    plan = make_plan(state)
    book = _book()
    run_plans(state, book, DUE)
    mark_line(state, plan.id, DUE, "AAA.US", "done", price=40.0)
    run_plans(state, book, date(2026, 3, 3))
    assert paper_days(state, plan.id) == 0


# ---- one repeat, then silence (MSG-3) ------------------------------------------------------


@pytest.mark.parametrize("acts", ["remind", "ask"])
def test_an_unanswered_list_is_repeated_once_after_two_days(state, acts) -> None:
    plan = make_plan(state, acts=acts)
    book = _book()
    for day in range(2, 20):
        run_plans(state, book, date(2026, 3, day))
        assert len(book.events) == (1 if day < 4 else 2)
    assert book.titles()[1] == "Plan list still open"
    assert plan_dates(state, plan.id)["2026-03-02"]["state"] == "reminded"  # it stays open


def test_an_answered_list_is_not_repeated(state) -> None:
    plan = make_plan(state)
    book = _book()
    run_plans(state, book, DUE)
    mark_line(state, plan.id, DUE, "AAA.US", "done", price=40.0)
    run_plans(state, book, date(2026, 3, 5))
    assert len(book.events) == 1


@pytest.mark.parametrize(
    ("over", "said", "never"),
    [
        ({"acts": "auto"}, "nothing was bought", "the buys of"),
        ({"acts": "auto", "book": "broker"}, "No order was made", "go to your broker"),
        ({"acts": "ask", "book": "broker"}, "No order was made", "wait for your yes"),
    ],
)
def test_a_date_that_bought_nothing_never_says_it_did(state, over, said, never) -> None:
    make_plan(state, **over)
    book = _book(refuse={"AAA.US", "BBB.US"})
    run_plans(state, book, DUE)
    [event] = book.events
    assert said in event.body and never not in event.body


def test_a_date_that_bought_a_part_of_the_mix_says_so(state) -> None:
    make_plan(state, acts="auto")
    book = _book(refuse={"BBB.US"})
    run_plans(state, book, DUE)
    [event] = book.events
    assert "some of" in event.body.lower() and "the buys of" not in event.body


def test_an_empty_reminder_list_is_not_called_ready(state) -> None:
    make_plan(state, amount=10.0)  # less than one share of either ticker
    book = _book()
    run_plans(state, book, DUE)
    [event] = book.events
    assert "nothing to buy" in event.body and "mark each line" not in event.body


@pytest.mark.parametrize("acts", ["ask", "auto"])
def test_a_plan_on_a_strategy_speaks_of_its_deposit_only(state, acts) -> None:
    make_plan(state, acts=acts, target={"kind": "strategy", "strategy_id": "strat_x"})
    book = _book()
    run_plans(state, book, DUE)
    [event] = book.events
    assert "deposit" in event.body and "strat_x" in event.body
    assert "buys" not in event.body and "list" not in event.body


URGING = re.compile(
    r"\b(hurry|now or|last chance|don't miss|act now|urgent|quick|asap|only today|must)\b", re.I
)


def test_no_plan_message_urges_or_names_an_amount(state) -> None:
    """Every message the plan can send: reminders, asks, repeats, worked and
    missed dates, short money, a stopped and a cleared ticker."""
    numbers = itertools.count()

    def pf() -> str:  # a portfolio has one fixed mix plan
        return f"pf_{next(numbers)}"

    book = _book(cash=0.0)
    for over in (
        {},
        {"acts": "ask"},
        {"acts": "auto"},
        {"acts": "auto", "book": "broker"},
        {"target": {"kind": "strategy", "strategy_id": "strat_x"}},
    ):
        make_plan(state, amount=1234.0, portfolio_id=pf(), **over)
    feb = {"first_date": date(2026, 2, 2), "today": date(2026, 2, 1)}
    make_plan(state, amount=1234.0, portfolio_id=pf(), **feb)
    book.stopped = {"BBB.US": TickerStop("BBB.US", "delisted", "it left its exchange")}
    run_plans(state, book, DUE)
    book.stopped = {}
    for day in range(3, 11):
        run_plans(state, book, date(2026, 3, day))
    weekly = {"book": "broker", "cadence": "weekly"}
    make_plan(state, acts="auto", amount=1234.0, portfolio_id=pf(), **weekly)
    book.cash = None
    run_plans(state, book, date(2026, 3, 16))
    for day, refused in ((17, {"AAA.US", "BBB.US"}), (18, {"BBB.US"})):
        first = date(2026, 3, day)
        make_plan(state, acts="auto", amount=1234.0, first_date=first, portfolio_id=pf())
        book.refuse = refused
        run_plans(state, book, first)
    titles = set(book.titles())
    assert titles == {
        "Plan due",
        "Plan asks first",
        "Plan worked",
        "Plan date missed",
        "Plan list still open",
        "Plan waits for its money",
        "Plan waits for your broker",
        "Plan stopped buying a ticker",
        "Plan buys a ticker again",
    }
    for event in book.events:
        text = f"{event.title} {event.body}"
        without_dates = re.sub(r"\d{4}-\d{2}-\d{2}", "", text).replace("5 trading days", "")
        assert not re.search(r"\d", without_dates), text
        assert not URGING.search(text), text
        assert "!" not in text and "USD" not in text


# ---- a ticker the plan stops buying (PLAN-11) ----------------------------------------------


def test_a_stopped_ticker_keeps_its_share_and_is_never_replaced(state) -> None:
    plan = make_plan(state, acts="auto")
    book = _book()
    run_plans(state, book, DUE)
    first = dict(book.orders)
    stop = TickerStop("BBB.US", "delisted", "it was delisted on 2026-03-16")
    book.stopped = {"BBB.US": stop}
    run_plans(state, book, date(2026, 3, 16))
    assert book.titles()[-1] == "Plan stopped buying a ticker"
    assert "it was delisted on 2026-03-16" in book.events[-1].body
    run_plans(state, book, date(2026, 3, 17))
    assert book.titles().count("Plan stopped buying a ticker") == 1  # told once
    assert open_stops(state, plan.id)["BBB.US"].since == date(2026, 3, 16)

    run_plans(state, book, APRIL)
    lines = plan_lines(state, plan.id, "2026-04-02")
    assert set(lines) == {"AAA.US", "BBB.US"}  # no replacement
    assert lines["BBB.US"]["reason"] == "stopped" and lines["BBB.US"]["held_back"] == 100.0
    # AAA gets its own half and the 20 that whole shares left, never BBB's 100
    assert lines["AAA.US"]["money"] <= 120.0
    assert reserved(state, plan.id, "paper") == {"BBB.US": 100.0}
    run_plans(state, book, date(2026, 5, 4))
    assert reserved(state, plan.id, "paper") == {"BBB.US": 200.0}
    assert carried(state, plan.id, "paper") >= 200.0
    assert {t for k, (t, _) in book.orders.items() if k not in first} == {"AAA.US"}

    # it can be bought again: the money kept for it is spent on it
    book.stopped = {}
    run_plans(state, book, date(2026, 6, 2))
    assert "Plan buys a ticker again" in book.titles()
    june = plan_lines(state, plan.id, "2026-06-02")
    assert june["BBB.US"]["money"] >= 200.0
    assert reserved(state, plan.id, "paper") == {}


def test_a_failed_status_check_changes_nothing(state) -> None:
    plan = make_plan(state, acts="auto")
    book = _book(stopped={"BBB.US": TickerStop("BBB.US", "merged", "it merged")})
    run_plans(state, book, date(2026, 3, 1))

    def broken(plan, day):
        raise OSError("the lake is busy")

    book.statuses = broken  # type: ignore[method-assign]
    out = run_plans(state, book, DUE)
    assert out.failed == 0 and list(open_stops(state, plan.id)) == ["BBB.US"]
    assert {t for t, _ in book.orders.values()} == {"AAA.US"}


# ---- a split between the list and the purchase (PLAN-12) -----------------------------------


def test_an_open_list_is_worked_out_again_in_new_shares(state) -> None:
    plan = make_plan(state, target={"kind": "mix", "weights": {"AAA.US": 1.0}})
    book = _book()
    run_plans(state, book, DUE)
    assert plan_lines(state, plan.id, "2026-03-02")["AAA.US"]["shares"] == 5
    book.split_events = [Split("AAA.US", date(2026, 3, 4), 4.0)]
    book.quotes["AAA.US"] = 10.5
    run_plans(state, book, date(2026, 3, 3))
    assert plan_lines(state, plan.id, "2026-03-02")["AAA.US"]["shares"] == 5  # not yet
    for _ in range(2):  # once, however often it runs
        run_plans(state, book, date(2026, 3, 4))
    line = plan_lines(state, plan.id, "2026-03-02")["AAA.US"]
    assert line["shares"] == 20 and line["price"] == 10.5 and line["money"] == 210.0
    assert line["listed_shares"] == 5 and line["listed_price"] == 40.0


def test_a_fill_in_old_shares_is_asked_about_before_it_is_stored(state) -> None:
    plan = make_plan(state, target={"kind": "mix", "weights": {"AAA.US": 1.0}})
    book = _book()
    run_plans(state, book, DUE)
    book.split_events = [Split("AAA.US", date(2026, 3, 4), 4.0)]
    book.quotes["AAA.US"] = 10.5
    run_plans(state, book, date(2026, 3, 4))

    with pytest.raises(SplitQuestion) as asked:
        mark_line(state, plan.id, DUE, "AAA.US", "done", price=40.2)
    assert asked.value.factor == 4.0 and asked.value.before.shares == 5
    assert plan_lines(state, plan.id, "2026-03-02")["AAA.US"]["status"] == "open"
    with pytest.raises(SplitQuestion):
        mark_line(state, plan.id, DUE, "AAA.US", "changed", shares=5, price=40.2)

    line = mark_line(
        state, plan.id, DUE, "AAA.US", "done", price=40.0, counted="old", today=date(2026, 3, 5)
    )
    assert line["entered_shares"] == 20 and line["entered_price"] == 10.0
    assert holdings(state, plan.id, "own") == {"AAA.US": 20.0}
    # numbers in new shares need no question
    line = mark_line(
        state, plan.id, DUE, "AAA.US", "changed", shares=19, price=10.4, today=date(2026, 3, 5)
    )
    assert line["entered_shares"] == 19
    # the split counted already is not applied to what was typed after it
    run_plans(state, book, date(2026, 3, 6))
    assert holdings(state, plan.id, "own") == {"AAA.US": 19.0}


def test_what_the_plan_holds_follows_a_later_split(state) -> None:
    plan = make_plan(state, acts="auto")
    book = _book()
    run_plans(state, book, DUE)
    before = totals(state, plan.id, "paper")
    book.split_events = [Split("AAA.US", date(2026, 3, 10), 3.0)]
    run_plans(state, book, date(2026, 3, 10))
    run_plans(state, book, date(2026, 3, 11))
    assert holdings(state, plan.id, "paper") == {"AAA.US": 6.0, "BBB.US": 4.0}
    assert totals(state, plan.id, "paper") == before  # money is as it was


def test_a_reverse_split_below_one_share_carries_the_money(state) -> None:
    plan = make_plan(state, target={"kind": "mix", "weights": {"AAA.US": 1.0}})
    book = _book()
    run_plans(state, book, DUE)
    book.split_events = [Split("AAA.US", date(2026, 3, 4), 0.1)]
    book.quotes["AAA.US"] = 400.0
    run_plans(state, book, date(2026, 3, 4))
    line = plan_lines(state, plan.id, "2026-03-02")["AAA.US"]
    assert line["status"] == "skipped" and line["reason"] == "below_one_share"
    assert carried(state, plan.id, "own") == pytest.approx(200.0)
