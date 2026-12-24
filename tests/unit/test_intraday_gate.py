"""What an intraday portfolio shows on paper before it trades real money
(REQ-LEAD-INTRA-4)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID as PF
from stonks.config import Settings
from stonks.engine.book_checks import EngineBookError, check_real_money_gate, config_problem
from stonks.engine.settings import EngineBookSettings
from stonks.production.live.intraday_gate import intraday_checks

START = date(2026, 9, 1)


def session(state, n: int, *, filled: int = 2, check: str = "same", **kw) -> date:
    day = START + timedelta(days=n)
    state.execute(
        "INSERT INTO intraday_sessions (portfolio_id, day, paper, finished, decisions, orders,"
        " filled_orders, check_status) VALUES (?, ?, ?, ?, 390, ?, ?, ?)",
        [PF, day.isoformat(), kw.get("paper", 1), kw.get("finished", 1), filled, filled, check],
    )
    return day


def order(state, n: int, day: date, *, price: float, expected: float = 5.0) -> None:
    at = f"{day.isoformat()}T15:00:00+00:00"
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at,"
        " updated_at, portfolio_id, decision_price, decided_at, expected_cost_bps)"
        " VALUES (?, 'A.US', 'buy', 10, 'market', 'filled', ?, ?, ?, 100.0, ?, ?)",
        [f"o{n}", at, at, PF, at, expected],
    )
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, side, quantity, price, fee, filled_at,"
        " arrival_price) VALUES (?, 'A.US', 'buy', 10, ?, 0, ?, 100.0)",
        [f"o{n}", price, at],
    )


def verdicts(state) -> dict[str, bool]:
    return {c.name.removeprefix("intraday_"): bool(c.passed) for c in intraday_checks(state, PF)}


def full_record(state, *, price: float = 100.05) -> None:
    for n in range(20):
        order(state, n, session(state, n), price=price)


def test_nothing_passes_before_the_first_session(state):
    assert verdicts(state) == {
        "sessions": False,
        "orders": False,
        "no_drift": False,
        "fill_cost": False,
    }


def test_twenty_clean_sessions_pass_every_check(state):
    full_record(state)
    assert all(verdicts(state).values())


def test_only_finished_paper_days_that_were_replayed_count(state):
    for n in range(19):
        session(state, n)
    session(state, 19, finished=0)
    session(state, 20, paper=0)
    session(state, 21, check="not_checked")
    session(state, 22, check="waiting")
    assert not verdicts(state)["sessions"]
    session(state, 23)
    assert verdicts(state)["sessions"]


def test_a_difference_blocks_until_twenty_more_sessions(state):
    session(state, 0, check="differs")
    for n in range(1, 20):
        session(state, n)
    assert not verdicts(state)["no_drift"]
    session(state, 20)
    assert verdicts(state)["no_drift"]


def test_a_broker_report_with_an_unexplained_item_blocks(state):
    full_record(state)

    class Drift:
        def unexplained(self, _state, _pid, day):
            return 1 if day == START else 0

    found = {c.name: c for c in intraday_checks(state, PF, drift=Drift())}
    assert found["intraday_no_drift"].passed is False
    assert START.isoformat() in found["intraday_no_drift"].detail


@pytest.mark.parametrize(("price", "passes"), [(100.075, True), (100.08, False)])
def test_fills_may_cost_one_and_a_half_times_the_backtest(state, price, passes):
    full_record(state, price=price)  # expected 5 bps
    assert verdicts(state)["fill_cost"] is passes


def test_the_engine_refuses_a_real_money_book_until_then(state, monkeypatch):
    books = [
        EngineBookSettings(id="day", portfolio_id=PF, strategies=["intraday_orb"], broker="ibkr")
    ]
    check_real_money_gate(state, books)  # still a paper stage
    monkeypatch.setattr("stonks.production.live.stages.get_stage", lambda _s, _p: "live_small")
    with pytest.raises(EngineBookError, match="0 of 20 finished paper sessions"):
        check_real_money_gate(state, books)
    settings = Settings()
    settings.engine.books = books
    assert "cannot trade real money yet" in str(config_problem(settings, state))
    full_record(state)
    check_real_money_gate(state, books)
    # a paper book is never asked
    simulated = [books[0].model_copy(update={"broker": "simulated"})]
    state.execute("DELETE FROM intraday_sessions")
    check_real_money_gate(state, simulated)
