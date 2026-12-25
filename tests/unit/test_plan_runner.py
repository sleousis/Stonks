"""Working a plan's due dates (REQ-LEAD-PLAN-4 to -7, REQ-LEAD-MSG-1, -2).

The runner is driven over a real state file with fake actions: a fake
portfolio that records deposits and orders once per key, a fake channel
and the real exchange calendars.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.notify.events import Event
from stonks.plans.runner import (
    CATCH_UP_TRADING_DAYS,
    Fill,
    PlanRow,
    PlanWaits,
    carried,
    catch_up,
    holdings,
    load_plan,
    mark_line,
    next_date,
    plan_client_key,
    run_plans,
    versions,
)
from stonks.plans.store import change_plan, create_plan, set_status, skip_next
from stonks.plans.terms import PlanTerms
from stonks.scheduling.calendar import MarketCalendar, calendar_for_ticker, get_calendar
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import add_user


class Stop(BaseException):
    """The process stops here (not an Exception: nothing may catch it)."""


@dataclass
class FakeBook:
    quotes: dict[str, float]
    deposits: dict[tuple[str, date], int] = field(default_factory=dict)
    orders: dict[str, tuple[str, float]] = field(default_factory=dict)
    deposit_calls: int = 0
    events: list[Event] = field(default_factory=list)
    refuse: set[str] = field(default_factory=set)
    wait: set[str] = field(default_factory=set)
    split: dict[str, list[tuple[date, float]]] = field(default_factory=dict)

    # PlanActions
    def prices(
        self, tickers: Sequence[str], day: date, currency: str
    ) -> Mapping[str, tuple[float, date]]:
        return {t: (self.quotes[t], day) for t in tickers if t in self.quotes}

    def splits(self, tickers: Sequence[str]) -> Mapping[str, Sequence[tuple[date, float]]]:
        return {t: self.split.get(t, []) for t in tickers}

    def deposit(self, plan: PlanRow, due: date, amount: float, day: date) -> int:
        self.deposit_calls += 1
        if "deposit" in self.wait:
            raise PlanWaits("a trading run is working")
        key = (plan.id, due)
        if key not in self.deposits:  # the app finds its own earlier deposit
            self.deposits[key] = len(self.deposits) + 1
        return self.deposits[key]

    def buy(self, plan: PlanRow, due: date, ticker: str, shares: float, day: date) -> Fill:
        key = plan_client_key(plan.id, due, ticker)
        if ticker in self.refuse:
            raise RuntimeError("a risk rule refused it")
        if ticker in self.wait:
            raise PlanWaits("a trading run is working")
        self.orders.setdefault(key, (ticker, shares))
        return Fill("filled", key, self.orders[key][1], self.quotes[ticker])

    def publish(self, event: Event) -> None:
        self.events.append(event)

    def calendar(self, ticker: str | None) -> MarketCalendar:
        return get_calendar("XNYS") if ticker is None else calendar_for_ticker(ticker)


@pytest.fixture
def state(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    owner = add_user(path, "pat@example.com", Role.TRADER)
    with SqliteState(path) as s:
        s.owner = owner  # type: ignore[attr-defined]
        yield s


def _terms(**over) -> PlanTerms:
    base = {
        "name": "Monthly",
        "amount": 200.0,
        "currency": "USD",
        "cadence": "monthly",
        "first_date": date(2026, 3, 2),
        "target": {"kind": "mix", "weights": {"AAA.US": 0.5, "BBB.US": 0.5}},
        "runs_as": "remind",
    }
    return PlanTerms.model_validate(base | over)


def _plan(state, today=date(2026, 3, 1), portfolio="pf_x", **over) -> PlanRow:
    return create_plan(
        state,
        owner_id=state.owner,
        portfolio_id=portfolio,
        terms=_terms(**over),
        actor=f"user:{state.owner}",
        today=today,
    )


def _dates(state, plan_id):
    return {
        r["due_date"]: dict(r)
        for r in state.sql("SELECT * FROM invest_plan_dates WHERE plan_id = ?", [plan_id])
    }


def _lines(state, plan_id, due):
    return {
        r["ticker"]: dict(r)
        for r in state.sql(
            "SELECT * FROM invest_plan_lines WHERE plan_id = ? AND due_date = ?", [plan_id, due]
        )
    }


def test_a_reminder_date_writes_a_list_and_one_message(state) -> None:
    plan = _plan(state)
    book = FakeBook({"AAA.US": 40.0, "BBB.US": 25.0})
    out = run_plans(state, book, date(2026, 3, 2))
    assert out.worked == 1
    row = _dates(state, plan.id)["2026-03-02"]
    assert row["state"] == "reminded" and row["amount"] == 200.0
    lines = _lines(state, plan.id, "2026-03-02")
    assert lines["AAA.US"]["shares"] == 2 and lines["BBB.US"]["shares"] == 4
    assert lines["AAA.US"]["price_date"] == "2026-03-02"
    assert all(line["status"] == "open" for line in lines.values())
    [event] = book.events
    assert event.category == "order" and event.deep_link == f"/plans/{plan.id}?date=2026-03-02"
    assert "200" not in event.body  # a message never names an amount
    # a second run that day does nothing more
    again = run_plans(state, book, date(2026, 3, 2))
    assert again.worked == 0 and len(book.events) == 1


def test_a_closed_due_day_waits_for_each_exchange(state) -> None:
    # 2026-07-03: New York closed (Independence Day observed), London open
    plan = _plan(
        state,
        today=date(2026, 6, 1),
        first_date=date(2026, 7, 3),
        target={"kind": "mix", "weights": {"AAA.US": 0.5, "CCC.LSE": 0.5}},
    )
    book = FakeBook({"AAA.US": 10.0, "CCC.LSE": 10.0})
    assert run_plans(state, book, date(2026, 7, 3)).waiting == 1
    assert _dates(state, plan.id) == {}
    run_plans(state, book, date(2026, 7, 6))
    lines = _lines(state, plan.id, "2026-07-03")
    assert lines["AAA.US"]["trade_date"] == "2026-07-06"
    assert lines["CCC.LSE"]["trade_date"] == "2026-07-03"


def test_a_short_month_uses_its_last_day(state) -> None:
    plan = _plan(state, today=date(2026, 1, 1), first_date=date(2026, 1, 31))
    book = FakeBook({"AAA.US": 10.0, "BBB.US": 10.0})
    for day in (date(2026, 2, 2), date(2026, 3, 2)):
        run_plans(state, book, day)
    # 31 Jan is a Saturday: worked on Monday 2 Feb. 28 Feb is a Saturday too.
    assert sorted(_dates(state, plan.id)) == ["2026-01-31", "2026-02-28"]


def test_a_date_within_five_trading_days_runs_once_on_return(state) -> None:
    plan = _plan(state)
    book = FakeBook({"AAA.US": 10.0, "BBB.US": 10.0})
    # Stonks was off from 2 March; back on Monday 9 March, 5 trading days later
    run_plans(state, book, date(2026, 3, 9))
    row = _dates(state, plan.id)["2026-03-02"]
    assert row["state"] == "reminded" and row["late_days"] == CATCH_UP_TRADING_DAYS


def test_a_date_more_than_five_trading_days_late_is_missed_and_told(state) -> None:
    plan = _plan(state)
    book = FakeBook({"AAA.US": 10.0, "BBB.US": 10.0})
    run_plans(state, book, date(2026, 3, 10))
    row = _dates(state, plan.id)["2026-03-02"]
    assert row["state"] == "missed" and "6 trading days" in row["reason"]
    assert _lines(state, plan.id, "2026-03-02") == {}
    [event] = book.events
    assert event.title.startswith("Plan date missed") and event.level == "warning"
    # a tap buys it later, once
    assert catch_up(state, book, plan.id, date(2026, 3, 2), date(2026, 3, 10)) == "reminded"
    with pytest.raises(ValueError):
        catch_up(state, book, plan.id, date(2026, 3, 2), date(2026, 3, 10))


def test_two_open_dates_never_double_the_amount(state) -> None:
    plan = _plan(state, cadence="weekly")
    book = FakeBook({"AAA.US": 10.0, "BBB.US": 10.0})
    # off from 2 March to 10 March: 2 March is 6 days late, 9 March is due
    run_plans(state, book, date(2026, 3, 10))
    dates = _dates(state, plan.id)
    assert dates["2026-03-02"]["state"] == "missed"
    assert dates["2026-03-09"]["state"] == "reminded"
    assert dates["2026-03-09"]["amount"] == 200.0 and dates["2026-03-09"]["carried_in"] == 0


def test_marks_move_holdings_carry_and_the_next_list(state) -> None:
    plan = _plan(state)
    book = FakeBook({"AAA.US": 40.0, "BBB.US": 25.0})
    run_plans(state, book, date(2026, 3, 2))
    mark_line(state, plan.id, date(2026, 3, 2), "AAA.US", "done", price=39.0, fee=1.0)
    mark_line(state, plan.id, date(2026, 3, 2), "BBB.US", "skipped")
    assert holdings(state, plan.id) == {"AAA.US": 2.0}
    # 200 in, 2 x 39 + 1 spent, BBB's 100 not bought: 121 carried
    assert carried(state, plan.id) == pytest.approx(121.0)
    assert _dates(state, plan.id)["2026-03-02"]["carried_out"] == pytest.approx(121.0)
    run_plans(state, book, date(2026, 4, 2))
    row = _dates(state, plan.id)["2026-04-02"]
    assert row["carried_in"] == pytest.approx(121.0)
    lines = _lines(state, plan.id, "2026-04-02")
    # 321 toward 50/50 with AAA held at 80: BBB is furthest below
    assert lines["BBB.US"]["money"] > lines["AAA.US"]["money"]
    with pytest.raises(ValueError):
        mark_line(state, plan.id, date(2026, 4, 2), "AAA.US", "done")  # no price typed
    changed = mark_line(state, plan.id, date(2026, 4, 2), "AAA.US", "changed", shares=1, price=41.0)
    assert changed["status"] == "changed" and changed["entered_shares"] == 1


def test_a_split_scales_what_the_plan_holds(state) -> None:
    """2 shares at 50 become 20 at 5. The plan still holds half of its mix in
    each ticker, so the next date splits its money evenly again."""
    plan = _plan(state, runs_as="simulated")
    book = FakeBook({"AAA.US": 50.0, "BBB.US": 50.0})
    run_plans(state, book, date(2026, 3, 2))
    assert holdings(state, plan.id) == {"AAA.US": 2.0, "BBB.US": 2.0}
    book.split["AAA.US"] = [(date(2025, 6, 2), 3.0), (date(2026, 3, 16), 10.0)]
    book.quotes["AAA.US"] = 5.0
    run_plans(state, book, date(2026, 4, 2))
    lines = _lines(state, plan.id, "2026-04-02")
    assert lines["AAA.US"]["shares"] == 20 and lines["BBB.US"]["shares"] == 2
    now = holdings(state, plan.id, book.split, date(2026, 4, 2))
    assert now == {"AAA.US": 40.0, "BBB.US": 4.0}
    # a split that has not come yet changes nothing
    assert holdings(state, plan.id, {"BBB.US": [(date(2026, 5, 4), 2.0)]}, date(2026, 4, 2)) == {
        "AAA.US": 22.0,
        "BBB.US": 4.0,
    }


def test_an_unanswered_list_carries_nothing(state) -> None:
    plan = _plan(state)
    book = FakeBook({"AAA.US": 40.0, "BBB.US": 25.0})
    run_plans(state, book, date(2026, 3, 2))
    run_plans(state, book, date(2026, 4, 2))
    # the listed buys (2 x 40 and 4 x 25) wait for a mark and carry nothing.
    # Only what whole shares left (200 - 180) is carried
    assert _dates(state, plan.id)["2026-04-02"]["carried_in"] == pytest.approx(20.0)


def test_pause_skip_resume_and_end(state) -> None:
    plan = _plan(state, cadence="weekly")
    actor = f"user:{state.owner}"
    book = FakeBook({"AAA.US": 10.0, "BBB.US": 10.0})
    skip_next(state, plan.id, actor=actor, today=date(2026, 3, 1))
    run_plans(state, book, date(2026, 3, 2))
    assert _dates(state, plan.id)["2026-03-02"]["state"] == "skipped"
    set_status(state, plan.id, "pause", actor=actor, today=date(2026, 3, 3))
    run_plans(state, book, date(2026, 3, 9))
    assert _dates(state, plan.id)["2026-03-09"]["reason"] == "the plan was paused"
    # paused through 16 March while Stonks was off: resuming closes it as skipped
    set_status(state, plan.id, "resume", actor=actor, today=date(2026, 3, 20))
    assert _dates(state, plan.id)["2026-03-16"]["state"] == "skipped"
    run_plans(state, book, date(2026, 3, 23))
    assert _dates(state, plan.id)["2026-03-23"]["state"] == "reminded"
    set_status(state, plan.id, "end", actor=actor, today=date(2026, 3, 24))
    assert run_plans(state, book, date(2026, 3, 30)).plans == 0
    actions = [
        r["action"]
        for r in state.sql(
            "SELECT action FROM audit_log WHERE target_id = ? ORDER BY id", [plan.id]
        )
    ]
    assert actions == ["plan.create", "plan.skip", "plan.pause", "plan.resume", "plan.end"]


def test_a_change_starts_with_the_next_date_and_keeps_the_old_version(state) -> None:
    plan = _plan(state)
    actor = f"user:{state.owner}"
    book = FakeBook({"AAA.US": 10.0, "BBB.US": 10.0})
    run_plans(state, book, date(2026, 3, 2))
    changed = change_plan(state, plan.id, _terms(amount=300.0), actor=actor, today=date(2026, 3, 2))
    assert changed.version == 2
    [v1, v2] = versions(state, plan.id)
    assert v1.terms.amount == 200 and v2.terms.amount == 300
    assert v2.effective_from == date(2026, 3, 3)
    assert next_date(state, changed, [v1, v2], date(2026, 3, 3)) == date(2026, 4, 2)
    run_plans(state, book, date(2026, 4, 2))
    dates = _dates(state, plan.id)
    assert dates["2026-03-02"]["version"] == 1 and dates["2026-04-02"]["amount"] == 300
    with pytest.raises(Exception, match="append-only"):
        state.execute("UPDATE invest_plan_versions SET terms_json = '{}'")


def test_moving_the_day_drops_the_old_day(state) -> None:
    """A plan on the 2nd moved to the 15th buys on the 15th only. The old
    2nd is not worked as well, and the page never hides a date."""
    plan = _plan(state)
    actor = f"user:{state.owner}"
    book = FakeBook({"AAA.US": 10.0, "BBB.US": 10.0})
    run_plans(state, book, date(2026, 3, 2))
    changed = change_plan(
        state, plan.id, _terms(first_date=date(2026, 4, 15)), actor=actor, today=date(2026, 3, 20)
    )
    assert next_date(state, changed, versions(state, plan.id), date(2026, 3, 20)) == date(
        2026, 4, 15
    )
    assert run_plans(state, book, date(2026, 4, 2)).worked == 0
    assert run_plans(state, book, date(2026, 4, 15)).worked == 1
    assert sorted(_dates(state, plan.id)) == ["2026-03-02", "2026-04-15"]


def test_a_first_date_still_ahead_can_be_brought_forward(state) -> None:
    plan = _plan(state, first_date=date(2026, 6, 1))
    actor = f"user:{state.owner}"
    changed = change_plan(
        state, plan.id, _terms(first_date=date(2026, 3, 16)), actor=actor, today=date(2026, 3, 2)
    )
    assert next_date(state, changed, versions(state, plan.id), date(2026, 3, 2)) == date(
        2026, 3, 16
    )
    book = FakeBook({"AAA.US": 10.0, "BBB.US": 10.0})
    assert run_plans(state, book, date(2026, 3, 16)).worked == 1


def test_two_mix_plans_never_share_a_portfolio(state) -> None:
    """Two taps at once both pass the page's check: the write decides."""
    _plan(state)
    with pytest.raises(ValueError, match="another fixed mix plan"):
        _plan(state)
    assert len(state.sql("SELECT id FROM invest_plans")) == 1


def test_a_plan_keeps_its_currency(state) -> None:
    """The money its dates carry is in it: 100 carried in dollars must never
    be spent as 100 euros."""
    plan = _plan(state)
    with pytest.raises(ValueError, match="keeps its currency"):
        change_plan(
            state,
            plan.id,
            _terms(currency="EUR"),
            actor=f"user:{state.owner}",
            today=date(2026, 3, 1),
        )
    assert [v.terms.currency for v in versions(state, plan.id)] == ["USD"]


def test_a_simulated_plan_deposits_and_buys_once(state) -> None:
    plan = _plan(state, runs_as="simulated")
    book = FakeBook({"AAA.US": 40.0, "BBB.US": 25.0})
    run_plans(state, book, date(2026, 3, 2))
    row = _dates(state, plan.id)["2026-03-02"]
    assert row["state"] == "bought" and row["deposit_flow_id"] == 1
    assert sorted(t for t, _ in book.orders.values()) == ["AAA.US", "BBB.US"]
    assert holdings(state, plan.id) == {"AAA.US": 2.0, "BBB.US": 4.0}
    # 200 in, 2 x 40 + 4 x 25 bought: 20 carried, as whole shares leave it
    assert carried(state, plan.id) == pytest.approx(20.0)


def test_a_refused_order_carries_its_money_with_the_reason(state) -> None:
    plan = _plan(state, runs_as="simulated")
    book = FakeBook({"AAA.US": 40.0, "BBB.US": 25.0}, refuse={"BBB.US"})
    run_plans(state, book, date(2026, 3, 2))
    line = _lines(state, plan.id, "2026-03-02")["BBB.US"]
    assert line["status"] == "refused" and "risk rule" in line["note"]
    # the refused 4 x 25 and the 20 whole shares left
    assert carried(state, plan.id) == pytest.approx(120.0)


def test_a_strategy_plan_only_adds_money(state) -> None:
    plan = _plan(state, runs_as="simulated", target={"kind": "strategy", "strategy_id": "strat_1"})
    book = FakeBook({})
    run_plans(state, book, date(2026, 3, 2))
    row = _dates(state, plan.id)["2026-03-02"]
    assert row["state"] == "bought" and row["deposit_flow_id"] == 1
    assert "strat_1" in row["reason"] and book.orders == {}
    assert _lines(state, plan.id, "2026-03-02") == {}


def test_one_failing_plan_does_not_stop_the_others(state) -> None:
    bad = _plan(state)
    good = _plan(state, portfolio="pf_y")
    book = FakeBook({"AAA.US": 10.0, "BBB.US": 10.0})
    state.execute("UPDATE invest_plans SET terms_json = 'not json' WHERE id = ?", [bad.id])
    out = run_plans(state, book, date(2026, 3, 2))
    assert out.failed == 1 and out.worked == 1
    assert "2026-03-02" in _dates(state, good.id)


def test_an_order_that_must_wait_is_bought_at_the_next_run(state) -> None:
    plan = _plan(state, runs_as="simulated")
    book = FakeBook({"AAA.US": 40.0, "BBB.US": 25.0}, wait={"BBB.US"})
    assert run_plans(state, book, date(2026, 3, 2)).failed == 1
    assert _dates(state, plan.id)["2026-03-02"]["state"] == "working"
    assert _lines(state, plan.id, "2026-03-02")["BBB.US"]["status"] == "open"
    book.wait.clear()
    run_plans(state, book, date(2026, 3, 3))
    assert _dates(state, plan.id)["2026-03-02"]["state"] == "bought"
    assert holdings(state, plan.id) == {"AAA.US": 2.0, "BBB.US": 4.0}
    assert len(book.deposits) == 1


def test_a_date_that_never_starts_ends_missed_and_is_told(state) -> None:
    plan = _plan(state, runs_as="simulated")
    book = FakeBook({"AAA.US": 40.0, "BBB.US": 25.0}, wait={"deposit"})
    run_plans(state, book, date(2026, 3, 2))
    assert _dates(state, plan.id)["2026-03-02"]["state"] == "working"
    book.wait.clear()
    out = run_plans(state, book, date(2026, 3, 10))
    row = _dates(state, plan.id)["2026-03-02"]
    assert out.missed == 1 and row["state"] == "missed" and row["amount"] == 0
    assert "6 trading days" in row["reason"]
    assert book.deposits == {} and book.events[-1].title.startswith("Plan date missed")
    assert carried(state, plan.id) == 0
    assert catch_up(state, book, plan.id, date(2026, 3, 2), date(2026, 3, 10)) == "bought"


def test_the_message_says_when_nothing_was_bought(state) -> None:
    _plan(state, runs_as="simulated")
    book = FakeBook({"AAA.US": 40.0, "BBB.US": 25.0}, refuse={"AAA.US", "BBB.US"})
    run_plans(state, book, date(2026, 3, 2))
    [event] = book.events
    assert "nothing was bought" in event.body and "carried" in event.body


def test_a_simulated_list_takes_no_marks(state) -> None:
    """A mark is what the person bought at their broker. A line a simulated
    portfolio could not buy must not turn into holdings it does not have."""
    plan = _plan(state, runs_as="simulated")
    book = FakeBook({"AAA.US": 40.0})
    run_plans(state, book, date(2026, 3, 2))
    assert _lines(state, plan.id, "2026-03-02")["BBB.US"]["status"] == "skipped"
    with pytest.raises(ValueError, match="simulated"):
        mark_line(state, plan.id, date(2026, 3, 2), "BBB.US", "changed", shares=5.0, price=25.0)


def test_a_waiting_weekend_date_is_still_the_next_date(state) -> None:
    """Saturday 7 March waits for Monday: on Sunday the plan still says so,
    and skipping the next date skips that one."""
    plan = _plan(state, first_date=date(2026, 3, 7))
    actor = f"user:{state.owner}"
    book = FakeBook({"AAA.US": 10.0, "BBB.US": 10.0})
    sunday = date(2026, 3, 8)
    assert next_date(state, plan, versions(state, plan.id), sunday) == date(2026, 3, 7)
    skip_next(state, plan.id, actor=actor, today=sunday)
    run_plans(state, book, date(2026, 3, 9))
    assert _dates(state, plan.id)["2026-03-07"]["state"] == "skipped"
    plan = load_plan(state, plan.id)
    assert next_date(state, plan, versions(state, plan.id), date(2026, 3, 9)) == date(2026, 4, 7)


def test_no_date_is_worked_for_an_account_that_is_off(state) -> None:
    plan = _plan(state)
    book = FakeBook({"AAA.US": 10.0, "BBB.US": 10.0})
    state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [state.owner])
    assert run_plans(state, book, date(2026, 3, 2)).plans == 0
    assert _dates(state, plan.id) == {} and book.events == []


@pytest.mark.parametrize("status", ["paused", "archived"])
def test_a_portfolio_that_is_not_active_gets_no_deposit(state, status) -> None:
    alice = Scope.for_user(UserRepository(state).get(state.owner))
    pf = PortfolioRepository(state).create(alice, name="Old")
    PortfolioRepository(state).set_status(alice, pf.id, status)
    plan = create_plan(
        state,
        owner_id=state.owner,
        portfolio_id=pf.id,
        terms=_terms(runs_as="simulated"),
        actor="t",
        today=date(2026, 3, 1),
    )
    book = FakeBook({"AAA.US": 10.0, "BBB.US": 10.0})
    run_plans(state, book, date(2026, 3, 2))
    row = _dates(state, plan.id)["2026-03-02"]
    assert (row["state"], row["reason"]) == ("skipped", f"the portfolio is {status}")
    assert book.deposits == {}


def test_a_missed_date_waits_while_its_portfolio_is_paused(state) -> None:
    """A paused portfolio trades nothing (REQ-ACCT-PF-5), so a tap puts no
    money in, and the date can be tapped again once it is active."""
    alice = Scope.for_user(UserRepository(state).get(state.owner))
    portfolios = PortfolioRepository(state)
    pf = portfolios.create(alice, name="Slow")
    plan = _plan(state, runs_as="simulated", portfolio=pf.id)
    book = FakeBook({"AAA.US": 40.0, "BBB.US": 25.0})
    run_plans(state, book, date(2026, 3, 10))
    portfolios.set_status(alice, plan.portfolio_id, "paused")
    with pytest.raises(ValueError, match="the portfolio is paused"):
        catch_up(state, book, plan.id, date(2026, 3, 2), date(2026, 3, 10))
    assert _dates(state, plan.id)["2026-03-02"]["state"] == "missed" and book.deposits == {}
    portfolios.set_status(alice, plan.portfolio_id, "active")
    assert catch_up(state, book, plan.id, date(2026, 3, 2), date(2026, 3, 10)) == "bought"


def test_a_claimed_date_is_not_worked_once_the_plan_is_paused(state) -> None:
    """The date waited for a trading run. The person paused the plan before
    the next run, and a paused plan buys nothing."""
    plan = _plan(state, runs_as="simulated")
    book = FakeBook({"AAA.US": 40.0, "BBB.US": 25.0}, wait={"deposit"})
    run_plans(state, book, date(2026, 3, 2))
    set_status(state, plan.id, "pause", actor=f"user:{state.owner}", today=date(2026, 3, 2))
    book.wait.clear()
    out = run_plans(state, book, date(2026, 3, 3))
    row = _dates(state, plan.id)["2026-03-02"]
    assert out.skipped == 1 and row["state"] == "skipped"
    assert row["reason"] == "the plan was paused" and row["amount"] == 0
    assert book.deposits == {} and book.orders == {}


def test_a_plan_keeps_how_it_runs(state) -> None:
    """The money and the shares of a reminder plan are at the person's own
    broker. A simulated portfolio never spends or holds them."""
    plan = _plan(state)
    with pytest.raises(ValueError, match="keeps how it runs"):
        change_plan(
            state,
            plan.id,
            _terms(runs_as="simulated"),
            actor=f"user:{state.owner}",
            today=date(2026, 3, 1),
        )
    assert load_plan(state, plan.id).version == 1


def test_a_tap_that_has_to_wait_leaves_the_date_missed(state) -> None:
    """Nothing started, so the date can be tapped again."""
    plan = _plan(state, runs_as="simulated")
    book = FakeBook({"AAA.US": 40.0, "BBB.US": 25.0})
    run_plans(state, book, date(2026, 3, 10))
    before = _dates(state, plan.id)["2026-03-02"]
    assert before["state"] == "missed"
    book.wait.add("deposit")
    with pytest.raises(PlanWaits):
        catch_up(state, book, plan.id, date(2026, 3, 2), date(2026, 3, 10))
    after = _dates(state, plan.id)["2026-03-02"]
    assert (after["state"], after["reason"], after["amount"]) == ("missed", before["reason"], 0)
    book.wait.clear()
    assert catch_up(state, book, plan.id, date(2026, 3, 2), date(2026, 3, 10)) == "bought"


def test_a_fill_with_no_known_price_counts_at_its_listed_price(state) -> None:
    """The order went out and no rate says what it cost in the plan's
    currency. Its money is spent, so it is never carried and spent again."""

    class NoPrice(FakeBook):
        def buy(self, plan, due, ticker, shares, day):
            return replace(super().buy(plan, due, ticker, shares, day), price=None)

    plan = _plan(state, runs_as="simulated")
    run_plans(state, NoPrice({"AAA.US": 40.0, "BBB.US": 25.0}), date(2026, 3, 2))
    assert carried(state, plan.id) == pytest.approx(200 - 2 * 40 - 4 * 25)


STEPS = [
    "claim",
    "deposit",
    "deposit-marked",
    "lines",
    "order:AAA.US",
    "order-marked:AAA.US",
    "order:BBB.US",
    "order-marked:BBB.US",
    "notify",
    "finish",
]


@settings(
    deadline=None, max_examples=40, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(stops=st.lists(st.sampled_from(STEPS), min_size=1, max_size=4))
def test_stopping_at_any_step_never_makes_a_second_deposit_or_order(
    tmp_path_factory, stops
) -> None:
    """REQ-LEAD-PLAN-5: the process stops after any step, any number of
    times, and is started again. Each date still ends with one deposit and
    one order per ticker."""
    path = tmp_path_factory.mktemp("plans") / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    owner = add_user(path, "pat@example.com", Role.TRADER)
    book = FakeBook({"AAA.US": 40.0, "BBB.US": 25.0})
    pending = list(stops)

    def crash(step: str) -> None:
        if pending and pending[0] == step:
            pending.pop(0)
            raise Stop(step)

    with SqliteState(path) as s:
        plan = create_plan(
            s,
            owner_id=owner,
            portfolio_id="pf_x",
            terms=_terms(runs_as="simulated"),
            actor=f"user:{owner}",
            today=date(2026, 3, 1),
        )
    for _ in range(len(stops) + 2):
        with SqliteState(path) as s:  # a new process each time
            try:
                run_plans(s, book, date(2026, 3, 2), crash=crash)
            except Stop:
                continue
    with SqliteState(path) as s:
        row = s.sql("SELECT * FROM invest_plan_dates WHERE plan_id = ?", [plan.id])[0]
        assert row["state"] == "bought"
        lines = s.sql("SELECT * FROM invest_plan_lines WHERE plan_id = ?", [plan.id])
    assert len(book.deposits) == 1
    assert sorted(t for t, _ in book.orders.values()) == ["AAA.US", "BBB.US"]
    assert {r["ticker"]: r["filled_shares"] for r in lines} == {"AAA.US": 2.0, "BBB.US": 4.0}
    # the deposit is made again only when the stop came before its mark
    assert book.deposit_calls <= 1 + stops.count("deposit")
