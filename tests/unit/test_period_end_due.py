"""Every strategy with a calendar rhythm makes up a period end its book had
no decision on, once, and only when the caller knows the last decision."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from stonks.core.types import Portfolio
from stonks.features.rhythm import is_decision_day, is_month_end_due, is_week_session_due
from stonks.lab.catalog import strategy_catalog

END = date(2024, 9, 30)  # the last session of the third quarter
DAY = date(2024, 10, 1)
#: 30 September is a Monday, a week session of its own.
STRATEGIES: list[tuple[str, dict[str, Any]]] = [
    ("factor", {"rebalance_months": "3,6,9,12"}),
    ("learning_ranker", {"rebalance_months": "3,6,9,12"}),
    ("ls_momentum", {"rebalance_months": "3,6,9,12"}),
    ("quant_momentum", {"rebalance_months": "3,6,9,12"}),
    ("quant_value", {"rebalance_months": "3,9"}),
    ("dual_momentum", {}),
    ("stocks_on_the_move", {"trade_weekday": 0}),
]


def _sells(name: str, params: dict[str, Any], day: date, last: date | None) -> list[str]:
    strategy: Any = strategy_catalog()[name](params)
    book = Portfolio(0.0, {"OLD.US": 5.0}, last_decided=last)
    return [o.ticker for o in strategy.decide([], book, {"OLD.US": 10.0}, day)]


@pytest.mark.parametrize(("name", "params"), STRATEGIES)
def test_a_missed_period_end_is_made_up(name, params):
    assert _sells(name, params, END, date(2024, 9, 27)) == ["OLD.US"]
    assert _sells(name, params, DAY, date(2024, 9, 27)) == ["OLD.US"]
    assert _sells(name, params, DAY, END) == []  # that day decided
    assert _sells(name, params, DAY, None) == []  # nobody knows: wait for the next one


def test_the_fixed_mix_rebalances_on_a_missed_month_end():
    mix: Any = strategy_catalog()["fixed_mix"](
        {"mix": "AAA.US 50%, BBB.US 50%", "rhythm": "monthly"}
    )
    prices = {"AAA.US": 10.0, "BBB.US": 10.0}

    def trades(last: date | None) -> int:
        book = Portfolio(0.0, {"AAA.US": 90.0, "BBB.US": 10.0}, last_decided=last)
        return len(mix.decide([], book, prices, DAY))

    assert trades(date(2024, 9, 27)) == 2
    assert trades(END) == trades(None) == 0


def test_only_the_newest_period_end_counts():
    long_ago = date(2024, 1, 15)
    assert is_month_end_due(DAY, (9,), long_ago)
    assert not is_month_end_due(DAY, (9,), END)
    assert not is_month_end_due(DAY, ())
    assert is_decision_day(date(2024, 10, 7), "weekly", date(2024, 10, 3))
    assert not is_decision_day(date(2024, 10, 7), "weekly", date(2024, 10, 4))


def test_a_missed_week_session_is_made_up_in_the_same_or_the_next_week():
    wednesday = 2
    assert is_week_session_due(date(2024, 10, 3), wednesday, date(2024, 10, 1))
    assert is_week_session_due(date(2024, 10, 7), wednesday, date(2024, 10, 1))
    assert not is_week_session_due(date(2024, 10, 7), wednesday, date(2024, 10, 2))
    # Good Friday: a Friday strategy has no session that week, so the last one stands
    assert not is_week_session_due(date(2024, 4, 1), 4, date(2024, 3, 28))
