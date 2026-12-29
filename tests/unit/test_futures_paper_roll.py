"""A paper future rolls or closes at least 3 sessions before its deadline,
and a failed roll alerts the trader the same day (REQ-LEAD-FUT-4)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.futures.paper import FillFailed, FuturesPaperBook, RollAlert, roll_alert_event
from stonks.futures.roll import is_due, weekday_sessions
from tests.unit.futures_fixtures import contract

H, M = contract("ESH25"), contract("ESM25")  # ESH25: last trade Friday 2025-03-21


def book(**kw: object) -> FuturesPaperBook:
    b = FuturesPaperBook(cash=100_000.0, contracts={"ESH25": H, "ESM25": M}, **kw)  # type: ignore[arg-type]
    b.positions["ESH25"] = 2
    b.last_price["ESH25"] = 5_000.0
    return b


def test_due_from_three_sessions_before_the_deadline() -> None:
    assert weekday_sessions(date(2025, 3, 17), date(2025, 3, 21)) == 4
    assert not is_due(H, date(2025, 3, 17), 3)
    assert is_due(H, date(2025, 3, 18), 3)  # 3 sessions left
    physical = contract("ESH25", settlement="physical", first_notice=date(2025, 3, 14))
    assert is_due(physical, date(2025, 3, 11), 3)  # 3 sessions before notice


def test_a_due_contract_rolls_to_the_next_one_with_the_same_value() -> None:
    b = book()
    out = b.roll_due(date(2025, 3, 18), {"ESH25": 5_000.0, "ESM25": 5_020.0})
    assert [(o.status, o.into) for o in out] == [("rolled", "ESM25")]
    assert b.positions == {"ESM25": 1}  # 50,000 of value at 25,100 a contract
    assert b.alerts == []
    assert b.roll_cost > 0 and b.trade_cost == 0


def test_not_due_yet_means_no_roll() -> None:
    b = book()
    assert b.roll_due(date(2025, 3, 17), {"ESH25": 5_000.0, "ESM25": 5_020.0}) == []
    assert b.positions == {"ESH25": 2}


def test_with_no_next_contract_the_position_is_closed() -> None:
    b = book()
    out = b.roll_due(date(2025, 3, 18), {"ESH25": 5_000.0})
    assert [o.status for o in out] == ["closed"]
    assert b.positions == {}
    assert b.alerts == []


def test_a_failed_fill_alerts_the_trader_the_same_day() -> None:
    seen: list[RollAlert] = []

    def broken(symbol: str, quantity: int, price: float) -> float:
        raise FillFailed("paper broker down")

    b = book(alert=seen.append, fill_hook=broken, portfolio_id="pf_1")
    day = date(2025, 3, 18)
    out = b.roll_due(day, {"ESH25": 5_000.0, "ESM25": 5_020.0})
    assert [o.status for o in out] == ["failed"]
    assert b.positions == {"ESH25": 2}
    assert [a.day for a in seen] == [day]
    event = roll_alert_event(seen[0])
    assert event.level == "error" and event.urgency == "high"
    assert event.portfolio_id == "pf_1"
    assert "ESH25" not in event.body  # no tickers leave the server


def test_an_open_that_fails_after_the_close_alerts_too() -> None:
    seen: list[RollAlert] = []

    def only_closes(symbol: str, quantity: int, price: float) -> float:
        if symbol == "ESM25":
            raise FillFailed("no liquidity")
        return price

    b = book(alert=seen.append, fill_hook=only_closes)
    out = b.roll_due(date(2025, 3, 18), {"ESH25": 5_000.0, "ESM25": 5_020.0})
    assert [o.status for o in out] == ["failed"]
    assert b.positions == {}
    assert len(seen) == 1 and "ESM25" in seen[0].text


def test_no_price_on_a_due_day_alerts() -> None:
    seen: list[RollAlert] = []
    b = book(alert=seen.append)
    b.roll_due(date(2025, 3, 18), {"ESM25": 5_020.0})
    assert b.positions == {"ESH25": 2}
    assert len(seen) == 1


def test_a_failing_alert_does_not_stop_the_book() -> None:
    def boom(alert: RollAlert) -> None:
        raise RuntimeError("notify down")

    b = book(alert=boom, fill_hook=lambda *a: (_ for _ in ()).throw(FillFailed("x")))
    out = b.roll_due(date(2025, 3, 18), {"ESH25": 5_000.0, "ESM25": 5_020.0})
    assert [o.status for o in out] == ["failed"]


def test_mark_settles_the_days_change_into_cash() -> None:
    b = book()
    b.mark({"ESH25": 5_010.0})
    assert b.cash == pytest.approx(100_000.0 + 2 * 10.0 * 5.0)


def test_a_roll_later_than_three_sessions_before_the_deadline_alerts() -> None:
    """The computer was off on the last safe day, so the roll is late."""
    b = book()
    out = b.roll_due(date(2025, 3, 19), {"ESH25": 5_000.0, "ESM25": 5_020.0})
    assert [o.status for o in out] == ["rolled"]
    assert [a.symbol for a in b.alerts] == ["ESH25"]


def test_a_stop_of_new_positions_closes_and_opens_nothing() -> None:
    b = book(may_open=False)
    out = b.roll_due(date(2025, 3, 18), {"ESH25": 5_000.0, "ESM25": 5_020.0})
    assert [o.status for o in out] == ["closed"]
    assert b.positions == {} and "stopped" in out[0].text


def test_an_alert_needs_a_portfolio() -> None:
    with pytest.raises(ValueError):
        roll_alert_event(RollAlert(date(2025, 3, 18), "ESH25", "x"))


def test_the_new_contract_waits_while_the_old_one_cannot_be_closed() -> None:
    """REQ-LEAD-FUT-3: two contracts at full size would pass the book's value."""
    b = book()  # 2 ESH25, 50,000 of a 100,000 book
    day = date(2025, 2, 3)
    b.rebalance(day, {"ESM25": 5_020.0}, M, 1.0)
    assert b.positions == {"ESH25": 2}
    b.rebalance(day, {"ESH25": 5_000.0, "ESM25": 5_020.0}, M, 1.0)
    assert b.positions == {"ESM25": 3}
    # an old contract that comes back does not stop the front from shrinking
    b.positions["ESH25"] = 1
    b.rebalance(day, {"ESM25": 5_020.0}, M, 0.3)
    assert b.positions == {"ESM25": 1, "ESH25": 1}
    b.rebalance(day, {"ESM25": 5_020.0}, M, -1.0)
    assert b.positions == {"ESH25": 1}
